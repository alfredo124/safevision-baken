"""Aviso al grupo de Telegram del laboratorio al iniciar o finalizar una práctica."""
from __future__ import annotations

import logging

from app.core import config

from .envios import enviar_telegram
from .textos import texto_practica

logger = logging.getLogger(__name__)


def aviso_practica(workshop_id: int, iniciada: bool, codigo: str, usuario: str | None) -> None:
    """No lanza excepciones: un problema con Telegram nunca impide iniciar o finalizar la práctica."""
    try:
        if not config.telegram_activo():
            return
        from app.core.database import SessionLocal
        from app.modules.reglas_lab import models
        with SessionLocal() as db:
            workshop = db.get(models.Workshop, workshop_id)
            if workshop is None or not workshop.telegram_chat_id:
                return
            enviar_telegram(workshop.telegram_chat_id, texto_practica(workshop.name, iniciada, codigo, usuario),
                            tipo='PRACTICA', destino='LABORATORIO', workshop_id=workshop_id)
    except Exception:  # noqa: BLE001
        logger.exception('Telegram: no se pudo avisar la práctica del laboratorio %s.', workshop_id)
