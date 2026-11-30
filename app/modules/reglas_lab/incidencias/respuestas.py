"""Cómo se devuelve una incidencia (alerta) al navegador: sus faltas, la práctica, la persona y el
plazo para validarla."""

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.modules.ai_vision.models import Camera
from app.modules.auth_db.models import User
from app.modules.reglas_lab import models
from app.modules.reglas_lab.comun import as_utc


def faltas_por_incidencia(db: Session, incidents: list) -> dict[int, list[dict]]:
    """Faltas (evidencias) de cada alerta. Las incidencias antiguas sin faltas se
    muestran como una sola falta con los datos de la incidencia."""
    ids = [incident.id for incident in incidents]
    rows = (db.query(models.IncidentFault).filter(models.IncidentFault.incident_id.in_(ids))
            .order_by(models.IncidentFault.detected_at, models.IncidentFault.id).all()) if ids else []
    equipment_ids = {row.equipment_id for row in rows} | {i.equipment_id for i in incidents}
    names = dict(db.query(models.SafetyEquipment.id, models.SafetyEquipment.name)
                 .filter(models.SafetyEquipment.id.in_([e for e in equipment_ids if e])).all())
    result: dict[int, list[dict]] = {incident.id: [] for incident in incidents}
    for row in rows:
        result[row.incident_id].append({
            'id': row.id, 'equipment_id': row.equipment_id, 'equipment_name': names.get(row.equipment_id),
            'rule_code': row.rule_code, 'severity': row.severity, 'has_capture': bool(row.capture_path),
            'detected_at': as_utc(row.detected_at), 'detail': row.detail,
        })
    for incident in incidents:
        if not result[incident.id]:
            result[incident.id].append({
                'id': None, 'equipment_id': incident.equipment_id, 'equipment_name': names.get(incident.equipment_id),
                'rule_code': incident.rule_code, 'severity': incident.severity,
                'has_capture': bool(incident.capture_path), 'detected_at': as_utc(incident.occurred_at),
            })
    return result


def codigos_de_sesion(db: Session, incidents: list) -> dict[int, str]:
    ids = {incident.session_id for incident in incidents if incident.session_id}
    if not ids:
        return {}
    return dict(db.query(models.PracticeSession.id, models.PracticeSession.code)
                .filter(models.PracticeSession.id.in_(ids)).all())


def incident_response(incident, workshop_name: str, camera_name: str, equipment_name: str | None,
                       reviewer_name: str | None = None, faults: list[dict] | None = None,
                       session_code: str | None = None) -> dict:
    return {
        'session_id': incident.session_id,
        'session_code': session_code,
        'id': incident.id,
        'code': incident.code,
        'workshop_id': incident.workshop_id,
        'workshop_name': incident.workshop_name or workshop_name or f'Taller {incident.workshop_id}',
        'camera_id': incident.camera_id,
        'camera_name': incident.camera_name or camera_name or f'Cámara {incident.camera_id}',
        'equipment_id': incident.equipment_id,
        'equipment_name': equipment_name,
        'title': incident.title,
        'description': incident.description,
        'severity': incident.severity,
        'status': incident.status,
        'detected_class': incident.detected_class,
        'confidence': incident.confidence,
        'bounding_box': incident.bounding_box,
        'frame_width': incident.frame_width,
        'frame_height': incident.frame_height,
        'occurred_at': as_utc(incident.occurred_at),
        'rule_code': incident.rule_code,
        'has_capture': bool(incident.capture_path),
        'created_by_system': incident.created_by is None,
        'reviewed_by_name': reviewer_name,
        'reviewed_at': as_utc(incident.reviewed_at),
        'review_reason': incident.review_reason,
        'action_taken': incident.action_taken,
        'persona_id': incident.persona_id,
        'persona_nombre': incident.persona_nombre,
        'identidad_metodo': incident.identidad_metodo,
        'similitud': incident.similitud,
        'faults': faults or [],
        **escalation_info(incident),
    }


def escalation_info(incident) -> dict:
    from app.modules.reglas_lab.incidencias.servicio import escalation_seconds
    if incident.status not in ('PENDIENTE', 'EN_REVISION') or incident.occurred_at is None:
        return {'pending_seconds': None, 'escalated': False}
    waited = (datetime.now(timezone.utc) - as_utc(incident.occurred_at)).total_seconds()
    return {'pending_seconds': int(waited), 'escalated': waited >= escalation_seconds()}


def single_incident_response(db: Session, incident, workshop) -> dict:
    camera_name = db.query(Camera.name).filter_by(id=incident.camera_id).scalar()
    equipment_name = db.query(models.SafetyEquipment.name).filter_by(id=incident.equipment_id).scalar()
    reviewer_name = db.query(User.full_name).filter_by(id=incident.reviewed_by).scalar() if incident.reviewed_by else None
    faults = faltas_por_incidencia(db, [incident])[incident.id]
    return incident_response(incident, workshop.name, camera_name, equipment_name, reviewer_name, faults,
                              codigos_de_sesion(db, [incident]).get(incident.session_id))
