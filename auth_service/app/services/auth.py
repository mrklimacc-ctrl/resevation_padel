"""Бизнес-логика auth-сервиса: регистрация, вход, логаут, профиль, админка."""

from __future__ import annotations

import logging
import hashlib
import secrets
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuthEvent, AuthEventType, PendingTelegramRegistration, User, UserRole
from app.repositories.auth_events import AuthEventsRepository
from app.repositories.users import UsersRepository
from app.security.passwords import (
    hash_password,
    needs_rehash,
    validate_password,
    verify_password,
)
from app.security.sessions import SessionStore
from app.security.tokens import TokenPair, create_token_pair, decode_token, user_id_from_claims
from app.services.exceptions import ConflictError, ForbiddenError, NotFoundError, UnauthorizedError, ValidationError
from app.services.registration_outbox import enqueue_registration

logger = logging.getLogger(__name__)


def _validated_person_name(value: Any, field_name: str) -> str:
    """Очищает имя и требует хотя бы одну букву латиницы или кириллицы."""
    if not isinstance(value, str):
        raise ValidationError(f"Поле «{field_name}» должно быть строкой")
    name = value.strip()
    if not name:
        raise ValidationError(f"Поле «{field_name}» не может быть пустым")
    has_supported_letter = any(
        "LATIN" in unicodedata.name(character, "")
        or "CYRILLIC" in unicodedata.name(character, "")
        for character in name
    )
    if not has_supported_letter:
        raise ValidationError(
            f"Поле «{field_name}» должно содержать буквы латиницы или кириллицы"
        )
    return name


class AuthService:
    """Все сценарии аутентификации и управления пользователями."""

    def __init__(
        self,
        session: AsyncSession,
        users_repo: UsersRepository,
        events_repo: AuthEventsRepository,
        session_store: SessionStore,
    ) -> None:
        """Принимает сессию, репозитории и Redis-хранилище сессий."""
        self.session = session
        self.users_repo = users_repo
        self.events_repo = events_repo
        self.session_store = session_store

    # ------------------------------------------------------------------
    # Служебное
    # ------------------------------------------------------------------
    @staticmethod
    def normalize_email(email: str) -> str:
        """Приводит email к нижнему регистру и убирает пробелы."""
        return email.strip().lower()

    async def _issue_tokens(self, user: User) -> TokenPair:
        """Выпускает пару токенов и кладёт её в Redis-whitelist."""
        pair = create_token_pair(user)
        await self.session_store.save_pair(user.id, pair)
        return pair

    def _log_event(
        self,
        *,
        event_type: AuthEventType,
        success: bool,
        user_id: uuid.UUID | None,
        email: str | None,
        ip_address: str | None,
        user_agent: str | None,
        details: str | None = None,
    ) -> AuthEvent:
        """Создаёт запись истории авторизаций (в текущей транзакции)."""
        return AuthEvent(
            user_id=user_id,
            email_attempted=email,
            event_type=event_type,
            success=success,
            ip_address=ip_address,
            user_agent=(user_agent or "")[:500] or None,
            details=details,
        )

    # ------------------------------------------------------------------
    # Регистрация и вход
    # ------------------------------------------------------------------
    async def register(
        self,
        *,
        email: str,
        password: str,
        first_name: str,
        last_name: str,
        telegram_username: str | None,
        ip_address: str | None,
        user_agent: str | None,
    ) -> tuple[User, TokenPair]:
        """Регистрирует пользователя и сразу выдаёт токены (автологин)."""
        validate_password(password)
        normalized_first_name = _validated_person_name(first_name, "first_name")
        normalized_last_name = _validated_person_name(last_name, "last_name")
        normalized_email = self.normalize_email(email)
        if await self.users_repo.get_by_email(normalized_email):
            raise ConflictError("Пользователь с таким email уже зарегистрирован")

        user = User(
            email=normalized_email,
            first_name=normalized_first_name,
            last_name=normalized_last_name,
            password_hash=hash_password(password),
            telegram_username=(telegram_username or "").strip().lstrip("@") or None,
            role=UserRole.USER,
            is_active=True,
        )
        self.users_repo.session.add(user)
        try:
            await self.users_repo.session.flush()
            # ИЗМЕНЕНО: событие регистрации пишется в той же транзакции.
            await enqueue_registration(self.session, user)
            pair = await self._issue_tokens(user)
            self.session.add(
                self._log_event(
                    event_type=AuthEventType.REGISTER,
                    success=True,
                    user_id=user.id,
                    email=user.email,
                    ip_address=ip_address,
                    user_agent=user_agent,
                )
            )
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise ConflictError("Пользователь с таким email уже зарегистрирован") from exc
        logger.info("Зарегистрирован пользователь %s (%s)", user.email, user.id)
        return user, pair

    async def start_telegram_registration(
        self,
        *,
        email: str,
        password: str,
        first_name: str,
        last_name: str,
        ip_address: str | None,
        user_agent: str | None,
    ) -> tuple[str, datetime]:
        """Создаёт краткоживущую заявку, не создавая аккаунт до /start в боте."""
        validate_password(password)
        normalized_first_name = _validated_person_name(first_name, "first_name")
        normalized_last_name = _validated_person_name(last_name, "last_name")
        normalized_email = self.normalize_email(email)
        if await self.users_repo.get_by_email(normalized_email):
            raise ConflictError("Пользователь с таким email уже зарегистрирован")

        now = datetime.now(timezone.utc)
        await self.session.execute(
            delete(PendingTelegramRegistration).where(
                PendingTelegramRegistration.created_at < now - timedelta(days=1)
            )
        )
        pending_result = await self.session.execute(
            select(PendingTelegramRegistration)
            .where(PendingTelegramRegistration.email == normalized_email)
            .with_for_update()
        )
        pending = pending_result.scalar_one_or_none()
        if pending is not None and pending.expires_at > now:
            raise ConflictError("Для этого email уже ожидается подтверждение Telegram")

        token = secrets.token_urlsafe(24)
        expires_at = now + timedelta(minutes=15)
        values = {
            "email": normalized_email,
            "first_name": normalized_first_name,
            "last_name": normalized_last_name,
            "password_hash": hash_password(password),
            "token_hash": hashlib.sha256(token.encode("utf-8")).hexdigest(),
            "ip_address": ip_address,
            "user_agent": (user_agent or "")[:500] or None,
            "expires_at": expires_at,
            "confirmed_at": None,
        }
        if pending is None:
            self.session.add(PendingTelegramRegistration(**values))
        else:
            for key, value in values.items():
                setattr(pending, key, value)
        await self.session.commit()
        logger.info("Создана заявка подтверждения регистрации через Telegram")
        return token, expires_at

    async def telegram_registration_status(self, token: str) -> str:
        """Возвращает безопасный статус заявки, не выдавая сессию по ссылке."""
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        result = await self.session.execute(
            select(PendingTelegramRegistration).where(
                PendingTelegramRegistration.token_hash == token_hash
            )
        )
        pending = result.scalar_one_or_none()
        if pending is None:
            return "invalid"
        if pending.confirmed_at is not None:
            return "confirmed"
        if pending.expires_at <= datetime.now(timezone.utc):
            return "expired"
        return "pending"

    async def login(
        self,
        *,
        email: str,
        password: str,
        ip_address: str | None,
        user_agent: str | None,
    ) -> tuple[User, TokenPair]:
        """Проверяет пароль и выдаёт токены; все попытки пишутся в историю."""
        normalized_email = self.normalize_email(email)
        user = await self.users_repo.get_by_email(normalized_email)

        if user is None or not verify_password(password, user.password_hash):
            # Одинаковый текст ошибки не раскрывает, существует ли пользователь.
            self.session.add(
                self._log_event(
                    event_type=AuthEventType.LOGIN,
                    success=False,
                    user_id=user.id if user else None,
                    email=normalized_email,
                    ip_address=ip_address,
                    user_agent=user_agent,
                    details="invalid credentials",
                )
            )
            await self.session.commit()
            raise UnauthorizedError("Неверный email или пароль")

        if not user.is_active:
            self.session.add(
                self._log_event(
                    event_type=AuthEventType.LOGIN,
                    success=False,
                    user_id=user.id,
                    email=user.email,
                    ip_address=ip_address,
                    user_agent=user_agent,
                    details="user inactive",
                )
            )
            await self.session.commit()
            raise ForbiddenError("Аккаунт заблокирован")

        if needs_rehash(user.password_hash):
            user.password_hash = hash_password(password)

        pair = await self._issue_tokens(user)
        self.session.add(
            self._log_event(
                event_type=AuthEventType.LOGIN,
                success=True,
                user_id=user.id,
                email=user.email,
                ip_address=ip_address,
                user_agent=user_agent,
            )
        )
        await self.session.commit()
        logger.info("Успешный вход %s", user.email)
        return user, pair

    async def refresh(
        self,
        *,
        refresh_token: str,
        ip_address: str | None,
        user_agent: str | None,
    ) -> tuple[User, TokenPair]:
        """Ротирует refresh-токен и выдаёт новую пару токенов."""
        claims = decode_token(refresh_token, "refresh")
        user_id = user_id_from_claims(claims)
        jti = str(claims["jti"])

        # Атомарное изъятие старого refresh-токена исключает двойную ротацию.
        consumed = await self.session_store.consume_refresh(jti)
        if consumed is None or consumed != str(user_id):
            raise UnauthorizedError("Сессия завершена — войдите заново")

        user = await self.users_repo.get(user_id)
        if user is None or not user.is_active:
            raise UnauthorizedError("Сессия завершена — войдите заново")

        pair = await self._issue_tokens(user)
        self.session.add(
            self._log_event(
                event_type=AuthEventType.REFRESH,
                success=True,
                user_id=user.id,
                email=user.email,
                ip_address=ip_address,
                user_agent=user_agent,
            )
        )
        await self.session.commit()
        return user, pair

    async def logout(
        self,
        *,
        user: User,
        access_jti: str,
        refresh_token: str | None,
        all_sessions: bool,
        ip_address: str | None,
        user_agent: str | None,
    ) -> None:
        """Отзывает текущую (или все) сессии; токены удаляются из Redis."""
        if all_sessions:
            await self.session_store.revoke_all(user.id)
        else:
            await self.session_store.revoke_access(user.id, access_jti)
            if refresh_token:
                try:
                    claims = decode_token(refresh_token, "refresh")
                    if user_id_from_claims(claims) == user.id:
                        await self.session_store.revoke_refresh(user.id, str(claims["jti"]))
                except Exception:  # noqa: BLE001 — неверный refresh не мешает логауту
                    logger.warning("При логауте передан некорректный refresh-токен")
        self.session.add(
            self._log_event(
                event_type=AuthEventType.LOGOUT,
                success=True,
                user_id=user.id,
                email=user.email,
                ip_address=ip_address,
                user_agent=user_agent,
                details="all sessions" if all_sessions else "current session",
            )
        )
        await self.session.commit()
        logger.info("Выход пользователя %s (all=%s)", user.email, all_sessions)

    # ------------------------------------------------------------------
    # Профиль
    # ------------------------------------------------------------------
    async def update_profile(self, user: User, values: dict[str, Any]) -> User:
        """Обновляет имя, фамилию и telegram-аккаунт пользователя."""
        allowed = {"first_name", "last_name", "telegram_username"}
        unknown = set(values) - allowed
        if unknown:
            raise ValidationError("Недопустимые поля", details={"fields": sorted(unknown)})
        if "first_name" in values:
            user.first_name = _validated_person_name(values["first_name"], "first_name")
        if "last_name" in values:
            user.last_name = _validated_person_name(values["last_name"], "last_name")
        if "telegram_username" in values:
            handle = (values["telegram_username"] or "").strip().lstrip("@")
            user.telegram_username = handle or None
        await self.session.flush()
        await self.session.commit()
        logger.info("Обновлён профиль %s", user.id)
        return user

    # ------------------------------------------------------------------
    # Админка
    # ------------------------------------------------------------------
    async def list_users(
        self, *, query: str | None = None, limit: int = 100, offset: int = 0
    ) -> tuple[list[User], int]:
        """Список пользователей с поиском (админ)."""
        return await self.users_repo.list(query=query, limit=limit, offset=offset)

    async def get_user(self, user_id: uuid.UUID) -> User:
        """Пользователь по id или 404."""
        user = await self.users_repo.get(user_id)
        if user is None:
            raise NotFoundError("Пользователь не найден")
        return user

    async def admin_update_user(
        self,
        *,
        actor: User,
        user_id: uuid.UUID,
        values: dict[str, Any],
    ) -> User:
        """Меняет роль/активность/профиль пользователя (только админ)."""
        allowed = {"role", "is_active", "first_name", "last_name", "telegram_username"}
        unknown = set(values) - allowed
        if unknown:
            raise ValidationError("Недопустимые поля", details={"fields": sorted(unknown)})
        user = await self.get_user(user_id)

        # Защита от «выстрела в ногу»: админ не блокирует и не разжалует себя.
        if user.id == actor.id:
            if values.get("is_active") is False:
                raise ConflictError("Нельзя заблокировать собственный аккаунт")
            if values.get("role") == UserRole.USER:
                raise ConflictError("Нельзя снять с себя права администратора")

        if "first_name" in values:
            user.first_name = _validated_person_name(values["first_name"], "first_name")
        if "last_name" in values:
            user.last_name = _validated_person_name(values["last_name"], "last_name")
        if "telegram_username" in values:
            handle = (values["telegram_username"] or "").strip().lstrip("@")
            user.telegram_username = handle or None
        if "role" in values:
            user.role = values["role"]
        if "is_active" in values:
            user.is_active = bool(values["is_active"])
            if not user.is_active:
                # Блокировка сразу завершает все сессии пользователя.
                await self.session_store.revoke_all(user.id)
        await self.session.flush()
        await self.session.commit()
        logger.info("Админ %s обновил пользователя %s", actor.email, user.id)
        return user

    async def reset_password(
        self,
        *,
        actor: User,
        user_id: uuid.UUID,
        new_password: str,
    ) -> None:
        """Сбрасывает пароль и отзывает все сессии пользователя."""
        validate_password(new_password)
        user = await self.get_user(user_id)
        user.password_hash = hash_password(new_password)
        await self.session_store.revoke_all(user.id)
        await self.session.flush()
        await self.session.commit()
        logger.info("Админ %s сбросил пароль пользователя %s", actor.email, user.id)

    async def list_user_events(self, user_id: uuid.UUID, *, limit: int = 100) -> list[AuthEvent]:
        """История авторизаций пользователя (админ)."""
        await self.get_user(user_id)
        return await self.events_repo.list_for_user(user_id, limit=limit)
