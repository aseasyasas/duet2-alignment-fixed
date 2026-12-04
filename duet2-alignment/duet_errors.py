"""Исключения клиента Duet."""
from __future__ import annotations


class DuetError(Exception):
    """Ошибка общения с платой Duet."""


class DuetAuthError(DuetError):
    """Ошибка авторизации (HTTP 401) — потеряна сессия или неверный пароль."""


class DuetBusyError(DuetError):
    """Плата занята (HTTP 503)."""
