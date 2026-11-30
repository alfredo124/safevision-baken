"""Sesiones de práctica: lo ocurrido en cada laboratorio queda guardado por práctica.

- "Iniciar práctica" abre una sesión (si ya hay una abierta en ese laboratorio, se sigue usando).
- Cada incidencia guarda la sesión abierta de su laboratorio (incidencias/servicio.py, record_system_fault).
- "Finalizar práctica" la cierra con la hora y el usuario.
- Cada sesión guarda una copia de las reglas de EPP exigidas (rules_snapshot), y una versión nueva si se
  cambian con la práctica en curso. Así el reporte de un periodo pasado muestra lo que se exigía entonces.
  Cada versión cita también el protocolo en PDF vigente (id, archivo, versión y SHA-256), que se conserva.
- Al arrancar el servidor, una sesión que quedó abierta se RETOMA si el servidor estuvo apagado poco tiempo
  (un reinicio: solo el botón de la práctica la inicia y la finaliza). Si estuvo apagado más de
  config.practica_reanudar_minutos(), se cierra como INTERRUMPIDA: su fin es la última actividad conocida.
  El tiempo apagado se sabe por el latido del servidor (app/core/latido.py)."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.modules.reglas_lab import models
from app.modules.reglas_lab.comun import en_utc

from .reglas_practica import record_rules, session_protocols


FINALIZADA = 'FINALIZADA'
INTERRUMPIDA = 'INTERRUMPIDA'


def open_session_for(db: Session, workshop_id: int) -> models.PracticeSession | None:
    return (db.query(models.PracticeSession)
            .filter(models.PracticeSession.workshop_id == workshop_id, models.PracticeSession.ended_at.is_(None))
            .order_by(models.PracticeSession.id.desc()).first())


def start_session(db: Session, workshop: models.Workshop, user_id: int | None) -> models.PracticeSession:
    """Abre la sesión del laboratorio o devuelve la que ya está abierta."""
    session = open_session_for(db, workshop.id)
    if session is not None:
        return session
    now = datetime.now(timezone.utc)
    campus = db.get(models.Campus, workshop.campus_id) if workshop.campus_id else None
    session = models.PracticeSession(
        code=f'SES-{now.astimezone():%Y%m%d}-{uuid4().hex[:6].upper()}',  # fecha local, no UTC
        workshop_id=workshop.id,
        workshop_name=workshop.name,
        campus_name=campus.name if campus else None,
        laboratory_type=workshop.laboratory_type,
        started_at=now,
        started_by=user_id,
    )
    db.add(session)
    db.flush()  # con id: las reglas de la práctica se guardan en filas que apuntan a ella
    record_rules(db, session, now)
    db.commit()
    db.refresh(session)
    return session


def end_session(db: Session, workshop_id: int, user_id: int | None) -> models.PracticeSession | None:
    session = open_session_for(db, workshop_id)
    if session is None:
        return None
    session.ended_at = datetime.now(timezone.utc)
    session.ended_by = user_id
    session.end_reason = FINALIZADA
    db.commit()
    db.refresh(session)
    return session


def session_stats(db: Session, session_ids: list[int]) -> dict[int, dict]:
    """Alertas de cada sesión por estado."""
    from app.modules.reglas_lab.reportes.reporte import CONFIRMED, DISCARDED, PENDING
    stats = {sid: {'alerts': 0, 'confirmed': 0, 'discarded': 0, 'pending': 0, 'participantes': 0} for sid in session_ids}
    if not session_ids:
        return stats
    for session_id, count in (db.query(models.PracticeParticipant.session_id, func.count())
                              .filter(models.PracticeParticipant.session_id.in_(session_ids))
                              .group_by(models.PracticeParticipant.session_id)):
        stats[session_id]['participantes'] = count
    rows = (db.query(models.Incident.session_id, models.Incident.status, func.count())
            .filter(models.Incident.session_id.in_(session_ids))
            .group_by(models.Incident.session_id, models.Incident.status).all())
    for session_id, status, count in rows:
        item = stats[session_id]
        item['alerts'] += count
        if status in CONFIRMED:
            item['confirmed'] += count
        elif status in DISCARDED:
            item['discarded'] += count
        elif status in PENDING:
            item['pending'] += count
    return stats


def session_response(session: models.PracticeSession, stats: dict | None = None,
                     user_names: dict[int, str] | None = None) -> dict:
    names = user_names or {}
    started, ended = en_utc(session.started_at), en_utc(session.ended_at)
    end_for_duration = ended or datetime.now(timezone.utc)
    return {
        'id': session.id,
        'code': session.code,
        'workshop_id': session.workshop_id,
        'workshop_name': session.workshop_name or f'Laboratorio {session.workshop_id}',
        'campus_name': session.campus_name,
        'laboratory_type': session.laboratory_type,
        'started_at': started,
        'ended_at': ended,
        'active': ended is None,
        'end_reason': session.end_reason,
        'duration_seconds': max(0, round((end_for_duration - started).total_seconds())),
        'started_by_name': names.get(session.started_by),
        'ended_by_name': names.get(session.ended_by),
        'protocolos': session_protocols(session),
        **(stats or {'alerts': 0, 'confirmed': 0, 'discarded': 0, 'pending': 0}),
    }


def user_names(db: Session, sessions: list[models.PracticeSession]) -> dict[int, str]:
    from app.modules.auth_db.models import User
    ids = {s.started_by for s in sessions if s.started_by} | {s.ended_by for s in sessions if s.ended_by}
    if not ids:
        return {}
    return {row.id: row.full_name or row.username for row in db.query(User).filter(User.id.in_(ids)).all()}
