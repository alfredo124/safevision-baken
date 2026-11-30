"""Alertas sin validar pasado el plazo (SAFEVISION_ESCALAR_MIN, 1 min): aviso en privado.

Reciben el aviso el chat de TELEGRAM_CHAT_ADMIN y cada usuario con ID de Telegram (el administrador, de
todos los laboratorios; el encargado, del suyo). Cada alerta se avisa una sola vez
(lab_incidents.telegram_escalado_en); una alerta de más de TELEGRAM_ANTIGUA_MIN (5 min) se considera antigua
y ya no se avisa. Un hilo vigilante revisa cada REVISAR_CADA_S segundos.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta, timezone

from app.core import config

from .envios import enviar_telegram
from .textos import texto_sin_validar

logger = logging.getLogger(__name__)


def destinatarios_personales(db) -> list[tuple[str, str | None, int | None]]:
    """Quién recibe en privado las alertas sin validar: (chat_id, nombre, laboratorio o None = todos)."""
    from sqlalchemy import or_
    from app.modules.auth_db.models import User, UserRole
    lista: list[tuple[str, str | None, int | None]] = []
    if config.telegram_chat_admin():
        lista.append((config.telegram_chat_admin(), None, None))
    usuarios = (db.query(User).filter(User.telegram_chat_id.isnot(None), User.telegram_chat_id != '',
                                      or_(User.is_active.is_(True), User.is_active.is_(None)))
                .order_by(User.id).all())
    for usuario in usuarios:
        if usuario.role == UserRole.ADMINISTRADOR:
            lista.append((usuario.telegram_chat_id, usuario.full_name, None))
        elif usuario.workshop_id:
            lista.append((usuario.telegram_chat_id, usuario.full_name, usuario.workshop_id))
    return lista


def ventana_antigua() -> timedelta:
    """Antigüedad a partir de la cual una alerta sin aviso ya no se avisa (TELEGRAM_ANTIGUA_MIN, 5 min). Siempre
    deja al menos un minuto tras el plazo de aviso, para que el vigilante alcance a verla."""
    from app.modules.reglas_lab.incidencias.servicio import escalation_seconds
    return timedelta(seconds=max(config.telegram_antigua_minutos() * 60, escalation_seconds() + 60))


def revisar_sin_validar(db, ahora: datetime | None = None) -> list[str]:
    """Avisa de las alertas pendientes que superaron el plazo y aún no se avisaron. Un mensaje por persona con
    sus alertas; cada alerta se avisa una vez, aunque a nadie le corresponda (así no se acumula). Devuelve los
    códigos avisados."""
    from app.modules.reglas_lab import models
    from app.modules.reglas_lab.incidencias.servicio import escalation_seconds
    if not config.telegram_activo():
        return []
    destinatarios = destinatarios_personales(db)
    if not destinatarios:
        return []
    ahora = ahora or datetime.now(timezone.utc)
    limite = (ahora - timedelta(seconds=escalation_seconds())).replace(tzinfo=None)
    desde = (ahora - ventana_antigua()).replace(tzinfo=None)
    vencidas = (db.query(models.Incident)
                .filter(models.Incident.status == 'PENDIENTE', models.Incident.telegram_escalado_en.is_(None),
                        models.Incident.occurred_at <= limite, models.Incident.occurred_at >= desde)
                .order_by(models.Incident.occurred_at).all())
    if not vencidas:
        return []
    for incident in vencidas:
        incident.telegram_escalado_en = ahora
    db.commit()
    enviados: set[str] = set()  # un mismo chat (p. ej. el .env y el usuario administrador) recibe un solo mensaje
    for chat, nombre, workshop_id in destinatarios:
        if chat in enviados:
            continue
        suyas = [i for i in vencidas if workshop_id is None or i.workshop_id == workshop_id]
        if not suyas:
            continue
        enviados.add(chat)
        enviar_telegram(chat, texto_sin_validar(suyas), tipo='SIN_VALIDAR',
                        destino='ADMINISTRADOR' if nombre is None else 'PERSONA',
                        workshop_id=workshop_id, codigos=[i.code for i in suyas])
    return [i.code for i in vencidas]


class VigilanteSinValidar:
    """Hilo que cada REVISAR_CADA_S busca alertas sin validar. Si Telegram está apagado no hace nada."""

    REVISAR_CADA_S = 15

    def __init__(self):
        self._hilo: threading.Thread | None = None

    def iniciar(self) -> None:
        if self._hilo is not None and self._hilo.is_alive():
            return
        self._hilo = threading.Thread(target=self._bucle, daemon=True, name='telegram-sin-validar')
        self._hilo.start()

    def _bucle(self) -> None:
        from app.core.database import SessionLocal
        while True:
            time.sleep(self.REVISAR_CADA_S)
            if not config.telegram_activo():
                continue
            try:
                with SessionLocal() as db:
                    revisar_sin_validar(db)
            except Exception:  # noqa: BLE001  el vigilante nunca se detiene por un error
                logger.exception('Telegram: no se pudo revisar las alertas sin validar.')


vigilante = VigilanteSinValidar()
iniciar_vigilante = vigilante.iniciar
