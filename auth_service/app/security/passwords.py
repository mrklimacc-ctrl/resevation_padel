"""Хэширование паролей и политика паролей.

Политика (п. 2 ТЗ): только латиница и цифры, минимум 8 символов,
минимум одна буква и минимум одна цифра. Пароли храним только в виде
argon2-хэша (п. 3 ТЗ).
"""

from __future__ import annotations

import re

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.services.exceptions import ValidationError

# Один общий экземпляр хэшера (настройки argon2 по умолчанию, безопасные).
_hasher = PasswordHasher()

_PASSWORD_ALLOWED = re.compile(r"^[A-Za-z0-9]+$")
_HAS_LETTER = re.compile(r"[A-Za-z]")
_HAS_DIGIT = re.compile(r"\d")
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128


def validate_password(password: str) -> None:
    """Проверяет пароль по политике и бросает ValidationError с причиной."""
    if len(password) < PASSWORD_MIN_LENGTH:
        raise ValidationError(f"Пароль должен быть не короче {PASSWORD_MIN_LENGTH} символов")
    if len(password) > PASSWORD_MAX_LENGTH:
        raise ValidationError(f"Пароль должен быть не длиннее {PASSWORD_MAX_LENGTH} символов")
    if not _PASSWORD_ALLOWED.match(password):
        raise ValidationError("Пароль может содержать только латинские буквы и цифры")
    if not _HAS_LETTER.search(password):
        raise ValidationError("Пароль должен содержать хотя бы одну букву")
    if not _HAS_DIGIT.search(password):
        raise ValidationError("Пароль должен содержать хотя бы одну цифру")


def hash_password(password: str) -> str:
    """Возвращает argon2-хэш пароля."""
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Проверяет пароль по хэшу; любая ошибка формата считается неверным паролем."""
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    """Показывает, нужно ли перехэшировать пароль под новые параметры argon2."""
    try:
        return _hasher.check_needs_rehash(password_hash)
    except InvalidHashError:
        return True
