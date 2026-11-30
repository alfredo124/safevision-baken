"""Rutas del historial de incidencias (con filtros) y del registro manual de una incidencia."""

from datetime import date, datetime, time, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.bitacora import registrar
from app.core.database import get_db
from app.core.permisos import allowed_workshop_ids
from app.modules.ai_vision.models import Camera
from app.modules.auth_db.dependencies import get_current_user
from app.modules.auth_db.models import User
from app.modules.reglas_lab import models
from app.modules.reglas_lab.comun import as_utc, ensure_workshop_access, naive_utc
from app.modules.reglas_lab.incidencias import schemas
from app.modules.reglas_lab.incidencias.servicio import asignar_codigo, new_incident_code

from .respuestas import codigos_de_sesion, faltas_por_incidencia, incident_response


router = APIRouter()


@router.get('/incidents', response_model=list[schemas.IncidentResponse])
def list_incidents(
    workshop_id: int | None = None,
    camera_id: int | None = None,
    session_id: int | None = None,
    active_session: bool = False,
    date_from: date | None = None,
    date_to: date | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    incident_status: schemas.IncidentStatus | None = Query(None, alias='status'),
    persona_id: int | None = None,
    sin_identificar: bool = False,
    limit: int = Query(500, ge=1, le=2000),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Incidencias visibles para el usuario, las más recientes primero (como máximo `limit`).

    Periodo: `start`/`end` con zona horaria (la web envía el inicio y el fin del día en su hora local);
    `date_from`/`date_to` son días en UTC y se mantienen por compatibilidad.
    `persona_id`: solo las faltas de esa persona; `sin_identificar`: solo las que no tienen persona.
    """
    query = (
        db.query(models.Incident, models.Workshop.name, Camera.name, models.SafetyEquipment.name, User.full_name)
        .outerjoin(models.Workshop, models.Workshop.id == models.Incident.workshop_id)
        .outerjoin(Camera, Camera.id == models.Incident.camera_id)  # la cámara puede haberse eliminado
        .outerjoin(models.SafetyEquipment, models.SafetyEquipment.id == models.Incident.equipment_id)
        .outerjoin(User, User.id == models.Incident.reviewed_by)
    )
    allowed = allowed_workshop_ids(current_user)
    if allowed is not None:  # encargado: incidencias de su laboratorio
        query = query.filter(models.Incident.workshop_id.in_(allowed))
    if workshop_id is not None:
        query = query.filter(models.Incident.workshop_id == workshop_id)
    if camera_id is not None:
        query = query.filter(models.Incident.camera_id == camera_id)
    if session_id is not None:
        query = query.filter(models.Incident.session_id == session_id)
    if active_session:
        # Panel de alertas: solo las de prácticas en curso. Las de prácticas terminadas siguen en el
        # historial con su sesión, pero ya no son alertas que atender en la sala.
        open_sessions = db.query(models.PracticeSession.id).filter(models.PracticeSession.ended_at.is_(None))
        query = query.filter(models.Incident.session_id.in_(open_sessions))
    if date_from:
        query = query.filter(models.Incident.occurred_at >= datetime.combine(date_from, time.min, timezone.utc))
    if date_to:
        query = query.filter(models.Incident.occurred_at < datetime.combine(date_to, time.max, timezone.utc))
    if start is not None:
        query = query.filter(models.Incident.occurred_at >= naive_utc(start))
    if end is not None:
        query = query.filter(models.Incident.occurred_at < naive_utc(end))
    if incident_status:
        query = query.filter(models.Incident.status == incident_status)
    if persona_id is not None:
        query = query.filter(models.Incident.persona_id == persona_id)
    elif sin_identificar:
        query = query.filter(models.Incident.persona_id.is_(None))

    rows = query.order_by(models.Incident.occurred_at.desc()).limit(limit).all()
    faults = faltas_por_incidencia(db, [row[0] for row in rows])
    codes = codigos_de_sesion(db, [row[0] for row in rows])
    return [
        incident_response(incident, workshop_name, camera_name, equipment_name, reviewer_name, faults[incident.id],
                           codes.get(incident.session_id))
        for incident, workshop_name, camera_name, equipment_name, reviewer_name in rows
    ]


@router.post('/incidents', response_model=schemas.IncidentResponse, status_code=status.HTTP_201_CREATED)
def create_incident(
    payload: schemas.IncidentCreate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    workshop = db.query(models.Workshop).filter_by(id=payload.workshop_id, is_active=True).first()
    if not workshop:
        raise HTTPException(status_code=404, detail='Taller no encontrado')
    ensure_workshop_access(workshop, current_user)
    camera_assignment = db.query(models.WorkshopCamera).filter_by(
        workshop_id=workshop.id,
        camera_id=payload.camera_id,
    ).first()
    if not camera_assignment:
        raise HTTPException(status_code=400, detail='La cámara no está asignada al taller indicado')
    if payload.equipment_id and not db.query(models.SafetyEquipment).filter_by(id=payload.equipment_id, is_active=True).first():
        raise HTTPException(status_code=400, detail='Equipo de seguridad desconocido')

    from app.modules.reglas_lab.practicas.sesiones import open_session_for
    incident = models.Incident(
        code=new_incident_code(),  # provisional: el definitivo (INC-00123) al tener el id
        workshop_id=workshop.id,
        camera_id=payload.camera_id,
        camera_name=db.query(Camera.name).filter_by(id=payload.camera_id).scalar(),
        workshop_name=workshop.name,
        laboratory_type=workshop.laboratory_type,
        equipment_id=payload.equipment_id,
        title=payload.title.strip(),
        description=payload.description.strip(),
        severity=payload.severity,
        detected_class=payload.detected_class,
        confidence=payload.confidence,
        bounding_box=payload.bounding_box,
        frame_width=payload.frame_width,
        frame_height=payload.frame_height,
        occurred_at=payload.occurred_at or datetime.now(timezone.utc),
        created_by=current_user.id,
        session_id=getattr(open_session_for(db, workshop.id), 'id', None),  # práctica en curso, si hay
    )
    from app.modules.reglas_lab.practicas.reglas_practica import regla_de_practica
    incident.practice_rule_id = regla_de_practica(db, incident.session_id, incident.equipment_id)
    db.add(incident)
    asignar_codigo(db, incident)
    db.commit()
    db.refresh(incident)
    registrar(db, current_user, 'CREAR_INCIDENCIA_MANUAL', 'incidencias',
              f'{incident.code} en {workshop.name}: {incident.title}')
    equipment = db.query(models.SafetyEquipment).filter_by(id=incident.equipment_id).first() if incident.equipment_id else None
    return {
        'id': incident.id,
        'code': incident.code,
        'workshop_id': workshop.id,
        'workshop_name': workshop.name,
        'camera_id': payload.camera_id,
        'camera_name': incident.camera_name,
        'equipment_id': incident.equipment_id,
        'equipment_name': equipment.name if equipment else None,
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
        'session_id': incident.session_id,
        'session_code': codigos_de_sesion(db, [incident]).get(incident.session_id),
    }
