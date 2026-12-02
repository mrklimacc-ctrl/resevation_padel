"""HTTP-маршруты auth-сервиса."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.api.deps import (
    CurrentSession,
    client_info,
    current_admin,
    get_auth_service,
    get_current_session,
)
from app.config import settings
from app.models import User
from app.schemas.auth import (
    AdminUserUpdate,
    AuthEventOut,
    LoginRequest,
    LogoutRequest,
    PasswordResetRequest,
    ProfileUpdate,
    RefreshRequest,
    RegisterRequest,
    TokenPairOut,
    TelegramRegistrationStartOut,
    TelegramRegistrationStartRequest,
    TelegramRegistrationStatusOut,
    TelegramRegistrationStatusRequest,
    UserOut,
    UsersPageOut,
)
from app.security.tokens import TokenPair
from app.services.auth import AuthService

router = APIRouter(prefix="/auth/v1", tags=["auth"])

AuthSvc = Annotated[AuthService, Depends(get_auth_service)]
Current = Annotated[CurrentSession, Depends(get_current_session)]
Admin = Annotated[User, Depends(current_admin)]


def _token_response(user, pair: TokenPair) -> TokenPairOut:
    """Собирает ответ с токенами и профилем."""
    return TokenPairOut(
        access_token=pair.access_token,
        refresh_token=pair.refresh_token,
        expires_in=pair.expires_in,
        user=UserOut.model_validate(user),
    )


@router.post("/register", response_model=TokenPairOut, status_code=201, summary="Регистрация")
async def register(
    payload: RegisterRequest,
    request: Request,
    service: AuthSvc,
) -> TokenPairOut:
    """Создаёт пользователя и сразу выдаёт токены (без подтверждения почты)."""
    ip, user_agent = client_info(request)
    user, pair = await service.register(
        email=payload.email,
        password=payload.password,
        first_name=payload.first_name,
        last_name=payload.last_name,
        telegram_username=payload.telegram_username,
        ip_address=ip,
        user_agent=user_agent,
    )
    return _token_response(user, pair)


@router.post(
    "/register/telegram/start",
    response_model=TelegramRegistrationStartOut,
    status_code=202,
    summary="Начать регистрацию с подтверждением Telegram",
)
async def start_telegram_registration(
    payload: TelegramRegistrationStartRequest,
    request: Request,
    service: AuthSvc,
) -> TelegramRegistrationStartOut:
    """Сохраняет заявку и отдаёт ссылку на одноразовое подтверждение в боте."""
    if not settings.telegram_bot_notification_api_key:
        raise HTTPException(status_code=503, detail="Подтверждение Telegram сейчас недоступно")
    ip, user_agent = client_info(request)
    token, expires_at = await service.start_telegram_registration(
        email=payload.email,
        password=payload.password,
        first_name=payload.first_name,
        last_name=payload.last_name,
        ip_address=ip,
        user_agent=user_agent,
    )
    bot_username = settings.telegram_bot_username.strip().lstrip("@")
    return TelegramRegistrationStartOut(
        verification_token=token,
        telegram_url=f"https://t.me/{bot_username}?start={token}",
        expires_at=expires_at,
    )


@router.post(
    "/register/telegram/status",
    response_model=TelegramRegistrationStatusOut,
    summary="Проверить подтверждение регистрации в Telegram",
)
async def telegram_registration_status(
    payload: TelegramRegistrationStatusRequest,
    service: AuthSvc,
) -> TelegramRegistrationStatusOut:
    """Проверяет состояние заявки по секретному токену в теле запроса."""
    return TelegramRegistrationStatusOut(
        status=await service.telegram_registration_status(payload.verification_token)
    )


@router.post("/login", response_model=TokenPairOut, summary="Вход")
async def login(
    payload: LoginRequest,
    request: Request,
    service: AuthSvc,
) -> TokenPairOut:
    """Проверяет email/пароль и выдаёт пару токенов."""
    ip, user_agent = client_info(request)
    user, pair = await service.login(
        email=payload.email,
        password=payload.password,
        ip_address=ip,
        user_agent=user_agent,
    )
    return _token_response(user, pair)


@router.post("/refresh", response_model=TokenPairOut, summary="Обновить токены")
async def refresh(
    payload: RefreshRequest,
    request: Request,
    service: AuthSvc,
) -> TokenPairOut:
    """Ротирует refresh-токен и возвращает новую пару."""
    ip, user_agent = client_info(request)
    user, pair = await service.refresh(
        refresh_token=payload.refresh_token,
        ip_address=ip,
        user_agent=user_agent,
    )
    return _token_response(user, pair)


@router.post("/logout", summary="Выход")
async def logout(
    request: Request,
    current: Current,
    service: AuthSvc,
    payload: LogoutRequest | None = None,
) -> dict:
    """Отзывает текущую или все сессии пользователя."""
    ip, user_agent = client_info(request)
    await service.logout(
        user=current.user,
        access_jti=current.access_jti,
        refresh_token=payload.refresh_token if payload else None,
        all_sessions=payload.all_sessions if payload else False,
        ip_address=ip,
        user_agent=user_agent,
    )
    return {"ok": True}


@router.get("/users/me", response_model=UserOut, summary="Мой профиль")
async def me(current: Current) -> UserOut:
    """Профиль текущего пользователя."""
    return UserOut.model_validate(current.user)


@router.patch("/users/me", response_model=UserOut, summary="Изменить профиль")
async def update_me(
    payload: ProfileUpdate,
    current: Current,
    service: AuthSvc,
) -> UserOut:
    """Обновляет имя, фамилию и telegram-аккаунт."""
    user = await service.update_profile(current.user, payload.model_dump(exclude_unset=True))
    return UserOut.model_validate(user)


@router.get("/users/me/events", response_model=list[AuthEventOut], summary="История входов")
async def my_events(
    current: Current,
    service: AuthSvc,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[AuthEventOut]:
    """История авторизаций текущего пользователя (дата/время, результат)."""
    events = await service.list_user_events(current.user.id, limit=limit)
    return [AuthEventOut.model_validate(event) for event in events]


# ----------------------------------------------------------------------
# Админка пользователей
# ----------------------------------------------------------------------
@router.get("/admin/users", response_model=UsersPageOut, summary="Пользователи (админ)")
async def admin_users(
    _: Admin,
    service: AuthSvc,
    query: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> UsersPageOut:
    """Список пользователей с поиском по email/имени."""
    items, total = await service.list_users(query=query, limit=limit, offset=offset)
    return UsersPageOut(
        items=[UserOut.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.patch("/admin/users/{user_id}", response_model=UserOut, summary="Изменить пользователя")
async def admin_update_user(
    user_id: uuid.UUID,
    payload: AdminUserUpdate,
    admin: Admin,
    service: AuthSvc,
) -> UserOut:
    """Меняет роль, активность и профиль пользователя."""
    user = await service.admin_update_user(
        actor=admin, user_id=user_id, values=payload.model_dump(exclude_unset=True)
    )
    return UserOut.model_validate(user)


@router.post("/admin/users/{user_id}/reset-password", summary="Сбросить пароль")
async def admin_reset_password(
    user_id: uuid.UUID,
    payload: PasswordResetRequest,
    admin: Admin,
    service: AuthSvc,
) -> dict:
    """Сбрасывает пароль и завершает все сессии пользователя."""
    await service.reset_password(actor=admin, user_id=user_id, new_password=payload.new_password)
    return {"ok": True}


@router.get(
    "/admin/users/{user_id}/events",
    response_model=list[AuthEventOut],
    summary="История авторизаций пользователя",
)
async def admin_user_events(
    user_id: uuid.UUID,
    _: Admin,
    service: AuthSvc,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[AuthEventOut]:
    """История входов конкретного пользователя."""
    events = await service.list_user_events(user_id, limit=limit)
    return [AuthEventOut.model_validate(event) for event in events]
