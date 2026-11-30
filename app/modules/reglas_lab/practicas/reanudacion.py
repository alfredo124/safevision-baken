"""Prácticas abiertas al reiniciar el servidor: si el apagón fue corto se retoman; si no, se cierran
como interrumpidas en la hora de la última actividad (ver app/core/latido.py)."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.modules.reglas_lab import models
from app.modules.reglas_lab.comun import en_utc

from .sesiones import INTERRUMPIDA


def _last_activity(db: Session, session: models.PracticeSession) -> datetime:
    last_incident = (db.query(func.max(models.Incident.occurred_at))
                     .filter(models.Incident.session_id == session.id).scalar())
    last_fault = (db.query(func.max(models.IncidentFault.detected_at))
                  .join(models.Incident, models.Incident.id == models.IncidentFault.incident_id)
                  .filter(models.Incident.session_id == session.id).scalar())
    candidates = [en_utc(value) for value in (session.started_at, last_incident, last_fault) if value is not None]
    return max(candidates)


def preparar_reanudacion(db: Session, ultimo_latido: float | None, ahora: float | None = None,
                         max_minutos: float | None = None) -> list[models.PracticeSession]:
    """Al arrancar: devuelve las sesiones abiertas que se retoman (reinicio corto) y cierra como
    INTERRUMPIDA las demás (servidor apagado mucho tiempo, sin latido o laboratorio desactivado)."""
    import time
    from app.core import config
    ahora = time.time() if ahora is None else ahora
    max_minutos = config.practica_reanudar_minutos() if max_minutos is None else max_minutos
    corto = ultimo_latido is not None and 0 <= ahora - ultimo_latido <= max_minutos * 60
    pendientes = db.query(models.PracticeSession).filter(models.PracticeSession.ended_at.is_(None)).all()
    retomar, cerrar = [], []
    for session in pendientes:
        workshop = db.get(models.Workshop, session.workshop_id)
        (retomar if corto and workshop is not None and workshop.is_active else cerrar).append(session)
    for session in cerrar:
        fin = _last_activity(db, session)
        if ultimo_latido is not None:
            # El servidor seguía funcionando hasta su último latido: la práctica corrió hasta entonces.
            fin = max(fin, datetime.fromtimestamp(ultimo_latido, timezone.utc))
        session.ended_at = fin
        session.end_reason = INTERRUMPIDA
    if cerrar:
        db.commit()
    return retomar


def close_interrupted_sessions(db: Session) -> int:
    """Cierra las sesiones abiertas al arrancar el servidor (ninguna práctica sigue corriendo)."""
    pending = db.query(models.PracticeSession).filter(models.PracticeSession.ended_at.is_(None)).all()
    for session in pending:
        session.ended_at = _last_activity(db, session)
        session.end_reason = INTERRUMPIDA
    if pending:
        db.commit()
    return len(pending)
