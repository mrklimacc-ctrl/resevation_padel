"""Pydantic-схемы auth-сервиса."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.models import AuthEventType, UserRole


class RegisterRequest(BaseModel):
    """Регистрация пользователя."""

    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    telegram_username: str | None = Field(default=None, max_length=100)


class TelegramRegistrationStartOut(BaseModel):
    """Данные для открытия одноразовой ссылки подтверждения в Telegram."""

    verification_token: str
    telegram_url: str
    expires_at: datetime


class TelegramRegistrationStartRequest(BaseModel):
    """Данные пользователя, ожидающие подтверждения через Telegram."""

    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)


class TelegramRegistrationStatusRequest(BaseModel):
    """Одноразовый токен для проверки состояния регистрации."""

    verification_token: str = Field(min_length=20, max_length=64)


class TelegramRegistrationStatusOut(BaseModel):
    """Состояние подтверждения Telegram-регистрации."""

    status: Literal["pending", "confirmed", "expired", "invalid"]


class LoginRequest(BaseModel):
    """Вход по email и паролю."""

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    """Ротация пары токенов."""

    refresh_token: str = Field(min_length=10)


class LogoutRequest(BaseModel):
    """Логаут текущей или всех сессий."""

    refresh_token: str | None = None
    all_sessions: bool = False


class UserOut(BaseModel):
    """Профиль пользователя."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    first_name: str
    last_name: str
    telegram_username: str | None
    telegram_chat_id: str | None = None
    role: UserRole
    is_active: bool
    created_at: datetime


class TokenPairOut(BaseModel):
    """Ответ с парой токенов и профилем."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut


class ProfileUpdate(BaseModel):
    """Изменение собственного профиля."""

    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    last_name: str | None = Field(default=None, min_length=1, max_length=100)
    telegram_username: str | None = Field(default=None, max_length=100)


class AdminUserUpdate(BaseModel):
    """Изменение пользователя администратором."""

    role: UserRole | None = None
    is_active: bool | None = None
    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    last_name: str | None = Field(default=None, min_length=1, max_length=100)
    telegram_username: str | None = Field(default=None, max_length=100)


class PasswordResetRequest(BaseModel):
    """Сброс пароля администратором."""

    new_password: str = Field(min_length=8, max_length=128)


class UsersPageOut(BaseModel):
    """Страница пользователей."""

    items: list[UserOut]
    total: int
    limit: int
    offset: int


class AuthEventOut(BaseModel):
    """Запись истории авторизаций."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID | None
    email_attempted: str | None
    event_type: AuthEventType
    success: bool
    ip_address: str | None
    user_agent: str | None
    details: str | None
    created_at: datetime
