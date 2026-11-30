"""Notificaciones por Telegram (TELEGRAM_*): token, chats y tiempos. El token solo vive en el .env."""

import os

from .entorno import env_bool, env_float


def telegram_token() -> str:
    """Token del bot (de @BotFather). Nunca se escribe en el código ni se devuelve por la API."""
    return os.environ.get('TELEGRAM_BOT_TOKEN', '').strip()


def telegram_activo() -> bool:
    """TELEGRAM_ACTIVO=true y con token: se envían avisos. Si no, el sistema funciona igual sin enviar nada."""
    return env_bool('TELEGRAM_ACTIVO', False) and bool(telegram_token())


def telegram_chat_admin() -> str:
    """Chat del administrador: recibe las alertas sin validar pasado el plazo (SAFEVISION_ESCALAR_MIN)."""
    return os.environ.get('TELEGRAM_CHAT_ADMIN', '').strip()


def telegram_incluir_nombre() -> bool:
    """Incluir el nombre de la persona identificada en los mensajes (false por defecto: privacidad)."""
    return env_bool('TELEGRAM_INCLUIR_NOMBRE', False)


def telegram_antigua_minutos() -> float:
    """Una alerta sin validar se avisa al administrador solo si tiene menos de estos minutos: más antigua ya
    no se avisa (p. ej. tras un apagón o al activar Telegram, no llega una avalancha de avisos viejos).
    TELEGRAM_ANTIGUA_MIN, 5 por defecto (el aviso sale al minuto y se revisa cada 15 s)."""
    return max(0.5, env_float('TELEGRAM_ANTIGUA_MIN', 5.0))


def telegram_agrupar_segundos() -> float:
    """Mínimo entre dos mensajes de alertas al mismo laboratorio: las alertas seguidas se agrupan en un
    solo mensaje (Telegram limita los mensajes por minuto en un grupo). TELEGRAM_AGRUPAR_SEG, 30."""
    return max(1.0, env_float('TELEGRAM_AGRUPAR_SEG', 30.0))
