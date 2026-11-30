"""Rutas del listado de prácticas registradas y de las reglas que se aplicaron en cada una."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.permisos import allowed_workshop_ids
from app.modules.auth_db.dependencies import get_current_user
from app.modules.reglas_lab import models


router = APIRouter()


@router.get('/sessions')
def list_sessions(
    workshop_id: int | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Prácticas registradas (las más recientes primero), con sus alertas por estado.
    Con start/end: las que se solapan con ese periodo. El encargado ve solo su laboratorio."""
    from app.modules.reglas_lab.practicas import sesiones
    query = db.query(models.PracticeSession)
    allowed = allowed_workshop_ids(current_user)
    if allowed is not None:
        query = query.filter(models.PracticeSession.workshop_id.in_(allowed or {-1}))
    if workshop_id is not None:
        query = query.filter(models.PracticeSession.workshop_id == workshop_id)
    if start is not None:
        start_utc = start.astimezone(timezone.utc).replace(tzinfo=None) if start.tzinfo else start
        query = query.filter((models.PracticeSession.ended_at.is_(None)) | (models.PracticeSession.ended_at > start_utc))
    if end is not None:
        end_utc = end.astimezone(timezone.utc).replace(tzinfo=None) if end.tzinfo else end
        query = query.filter(models.PracticeSession.started_at < end_utc)
    rows = query.order_by(models.PracticeSession.started_at.desc()).limit(500).all()
    stats = sesiones.session_stats(db, [row.id for row in rows])
    names = sesiones.user_names(db, rows)
    return [sesiones.session_response(row, stats[row.id], names) for row in rows]


@router.get('/sessions/{session_id}/rules')
def session_rules(session_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Reglas que se aplicaron en la práctica (lab_practice_rules), cada una con las faltas e incidencias que
    la incumplieron. Si las reglas cambiaron durante la práctica, aparece cada versión con su vigencia."""
    from sqlalchemy import func
    from app.modules.reglas_lab.comun import as_utc
    from app.modules.reglas_lab.reportes.reporte import CONFIRMED, DISCARDED
    session = db.get(models.PracticeSession, session_id)
    allowed = allowed_workshop_ids(current_user)
    if session is None or (allowed is not None and session.workshop_id not in allowed):
        raise HTTPException(status_code=404, detail='Práctica no encontrada')
    rows = (db.query(models.PracticeRule).filter_by(session_id=session_id)
            .order_by(models.PracticeRule.version, models.PracticeRule.equipment_id).all())
    faltas = dict(db.query(models.IncidentFault.practice_rule_id, func.count())
                  .filter(models.IncidentFault.practice_rule_id.in_([r.id for r in rows] or [-1]))
                  .group_by(models.IncidentFault.practice_rule_id).all())
    alertas: dict[int, dict] = {}
    for rule_id, status, count in (
            db.query(models.IncidentFault.practice_rule_id, models.Incident.status, func.count(func.distinct(models.Incident.id)))
            .join(models.Incident, models.Incident.id == models.IncidentFault.incident_id)
            .filter(models.IncidentFault.practice_rule_id.in_([r.id for r in rows] or [-1]))
            .group_by(models.IncidentFault.practice_rule_id, models.Incident.status).all()):
        item = alertas.setdefault(rule_id, {'alerts': 0, 'confirmed': 0, 'discarded': 0})
        item['alerts'] += count
        item['confirmed'] += count if status in CONFIRMED else 0
        item['discarded'] += count if status in DISCARDED else 0
    return [{
        'id': r.id, 'version': r.version, 'since': as_utc(r.since), 'until': as_utc(r.until),
        'equipment_id': r.equipment_id, 'equipment_name': r.equipment_name, 'rule_code': r.rule_code,
        'severity': r.severity, 'manual_verification': r.manual_verification,
        'protocolo': ({'id': r.protocol_id, 'archivo': r.protocol_file, 'sha256': r.protocol_sha256}
                      if r.protocol_id else None),
        'pagina': r.source_page, 'texto': r.source_text,
        'faults': faltas.get(r.id, 0), **alertas.get(r.id, {'alerts': 0, 'confirmed': 0, 'discarded': 0}),
    } for r in rows]
