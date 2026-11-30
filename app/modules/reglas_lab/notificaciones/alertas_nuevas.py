"""Alertas nuevas al grupo de Telegram del laboratorio, agrupadas.

Las alertas seguidas del mismo laboratorio van en un solo mensaje: como máximo uno cada
TELEGRAM_AGRUPAR_SEG (30 s). El mensaje se arma al enviarse, así incluye las faltas que se sumaron a la
alerta mientras tanto, y omite las que ya se validaron.
"""
from __future__ import annotations

import logging
import threading
import time

from app.core import config

from .envios import enviar_telegram
from .textos import texto_alertas

logger = logging.getLogger(__name__)


class _Grupo:
    """Alertas de un laboratorio a la espera de enviarse."""

    def __init__(self):
        self.pendientes: list[int] = []
        self.ultimo_envio = 0.0
        self.timer: threading.Timer | None = None


class AgrupadorDeAlertas:
    """Junta las alertas nuevas de cada laboratorio y las envía juntas al grupo."""

    ESPERA_MINIMA_S = 5.0  # la primera alerta espera un poco: así incluye las faltas que se suman enseguida

    def __init__(self):
        self._grupos: dict[int, _Grupo] = {}
        self._lock = threading.Lock()

    def alerta_nueva(self, workshop_id: int, incident_id: int) -> None:
        """Llamar al crear una alerta del sistema. Agenda el envío. No lanza excepciones."""
        try:
            if not config.telegram_activo():
                return
            with self._lock:
                grupo = self._grupos.setdefault(workshop_id, _Grupo())
                if incident_id not in grupo.pendientes:
                    grupo.pendientes.append(incident_id)
                if grupo.timer is None:
                    transcurrido = time.time() - grupo.ultimo_envio
                    espera = max(self.ESPERA_MINIMA_S, config.telegram_agrupar_segundos() - transcurrido)
                    grupo.timer = threading.Timer(espera, self.vaciar_laboratorio, args=(workshop_id,))
                    grupo.timer.daemon = True
                    grupo.timer.start()
        except Exception:  # noqa: BLE001
            logger.exception('Telegram: no se pudo agendar el aviso de la alerta %s.', incident_id)

    def vaciar_laboratorio(self, workshop_id: int) -> bool:
        """Envía en un solo mensaje las alertas pendientes del laboratorio (las que siguen sin validar)."""
        with self._lock:
            grupo = self._grupos.get(workshop_id)
            if grupo is None:
                return False
            ids, grupo.pendientes = grupo.pendientes, []
            if grupo.timer is not None:
                grupo.timer.cancel()
            grupo.timer = None
            grupo.ultimo_envio = time.time()
        if not ids:
            return False
        try:
            from app.core.database import SessionLocal
            from app.modules.reglas_lab import models
            with SessionLocal() as db:
                workshop = db.get(models.Workshop, workshop_id)
                chat = workshop.telegram_chat_id if workshop else None
                if not chat:
                    return False
                incidents = [i for i in db.query(models.Incident).filter(models.Incident.id.in_(ids))
                             .order_by(models.Incident.occurred_at, models.Incident.id)
                             if i.status == 'PENDIENTE']  # ya validada en estos segundos: no hace falta avisar
                if not incidents:
                    return False
                texto = texto_alertas(db, incidents)
                codigos = [i.code for i in incidents]
            return enviar_telegram(chat, texto, tipo='ALERTA', destino='LABORATORIO', workshop_id=workshop_id,
                                   codigos=codigos)
        except Exception:  # noqa: BLE001
            logger.exception('Telegram: no se pudo preparar el aviso del laboratorio %s.', workshop_id)
            return False

    def cancelar_pendientes(self) -> None:
        """Descarta los envíos agendados (pruebas)."""
        with self._lock:
            for grupo in self._grupos.values():
                if grupo.timer is not None:
                    grupo.timer.cancel()
            self._grupos.clear()


agrupador = AgrupadorDeAlertas()
alerta_nueva = agrupador.alerta_nueva
vaciar_laboratorio = agrupador.vaciar_laboratorio
cancelar_pendientes = agrupador.cancelar_pendientes
