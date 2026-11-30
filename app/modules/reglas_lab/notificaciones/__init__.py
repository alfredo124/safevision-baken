"""Notificaciones por Telegram: las alertas de EPP llegan al celular de los encargados.

- Alerta nueva: al grupo del laboratorio (lab_workshops.telegram_chat_id), agrupadas (alertas_nuevas.py).
- Alerta sin validar pasado el plazo: en privado al administrador y al encargado (sin_validar.py).
- Inicio y fin de práctica: al grupo del laboratorio (practicas.py).

Sin TELEGRAM_ACTIVO o sin token no se envía nada y SafeVision funciona igual. Cada envío queda en
lab_notificaciones (Bitácora > Notificaciones).

Archivos del paquete:
    telegram.py        ClienteTelegram: la llamada a la API, con timeout y reintento
    envios.py          ColaDeEnvios: envío en segundo plano y registro de cada envío
    textos.py          texto de cada mensaje
    alertas_nuevas.py  AgrupadorDeAlertas: alertas nuevas al grupo del laboratorio
    sin_validar.py     VigilanteSinValidar: aviso en privado de las alertas sin validar
    practicas.py       aviso de inicio y fin de práctica
    router.py          pantalla Bitácora > Notificaciones (solo el administrador)
"""
from .alertas_nuevas import alerta_nueva, cancelar_pendientes, vaciar_laboratorio
from .envios import enviar_ahora, enviar_telegram, esperar_envios
from .practicas import aviso_practica
from .sin_validar import destinatarios_personales, iniciar_vigilante, revisar_sin_validar, ventana_antigua
from .textos import texto_alerta, texto_alertas

__all__ = [
    'alerta_nueva', 'aviso_practica', 'cancelar_pendientes', 'destinatarios_personales', 'enviar_ahora',
    'enviar_telegram', 'esperar_envios', 'iniciar_vigilante', 'revisar_sin_validar', 'texto_alerta',
    'texto_alertas', 'vaciar_laboratorio', 'ventana_antigua',
]
