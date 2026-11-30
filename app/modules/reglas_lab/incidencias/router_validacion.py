"""Rutas de validación por el encargado: confirmar con la acción tomada o descartar, y asignar la
persona de la alerta."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.bitacora import registrar
from app.core.database import get_db
from app.core.permisos import allowed_workshop_ids
from app.modules.auth_db.dependencies import get_current_user
from app.modules.reglas_lab import models
from app.modules.reglas_lab.comun import ensure_workshop_access
from app.modules.reglas_lab.incidencias import schemas

from .respuestas import single_incident_response


router = APIRouter()


# Una alerta solo cambia de estado al validarla (POST /incidents/{id}/review), que guarda quién, cuándo y
# la acción tomada. Ya no existe una ruta para cambiar el estado sin esos datos.
REVIEWED_STATUSES = {'CONFIRMADA', 'DESCARTADA'}


@router.post('/incidents/{incident_id}/review', response_model=schemas.IncidentResponse)
def review_incident(
    incident_id: int,
    payload: schemas.IncidentReview,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Confirma o descarta una alerta. Solo el encargado del área o el administrador."""
    from app.modules.ai_vision.capture import delete_capture

    incident = db.query(models.Incident).filter_by(id=incident_id).first()
    if not incident:
        raise HTTPException(status_code=404, detail='Incidencia no encontrada')
    workshop = db.query(models.Workshop).filter_by(id=incident.workshop_id).first()
    ensure_workshop_access(workshop, current_user)
    if incident.status in REVIEWED_STATUSES:
        raise HTTPException(status_code=409, detail='La incidencia ya fue validada')
    if payload.decision == 'CONFIRMADA' and not payload.action:
        raise HTTPException(status_code=422, detail='Indica la acción tomada: CORREGIDO o RETIRADO_DE_PRACTICA')

    incident.status = payload.decision
    incident.reviewed_by = current_user.id
    incident.reviewed_at = datetime.now(timezone.utc)
    incident.review_reason = (payload.reason or '').strip() or None
    incident.action_taken = payload.action if payload.decision == 'CONFIRMADA' else None
    if payload.decision == 'DESCARTADA':
        # Una falsa alarma no conserva imágenes; quedan solo los datos mínimos para medirla.
        for fault in db.query(models.IncidentFault).filter_by(incident_id=incident.id).all():
            if fault.capture_path:
                delete_capture(fault.capture_path)
                fault.capture_path = None
        if incident.capture_path:
            delete_capture(incident.capture_path)
            incident.capture_path = None
    db.commit()
    if payload.decision == 'CONFIRMADA':
        registrar(db, current_user, 'CONFIRMAR_ALERTA', 'incidencias',
                  f'{incident.code} ({incident.title}): {payload.action}')
    else:
        registrar(db, current_user, 'DESCARTAR_ALERTA', 'incidencias',
                  f'{incident.code} ({incident.title})' + (f': {incident.review_reason}' if incident.review_reason else ''))
    return single_incident_response(db, incident, workshop)
METODOS_IDENTIDAD = {'rostro': 'rostro', 'posicion': 'posición', 'probable': 'probable', 'manual': 'a mano'}


@router.put('/incidents/{incident_id}/persona', response_model=schemas.IncidentResponse)
def assign_persona(
    incident_id: int,
    payload: schemas.IncidentPersona,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Asigna o corrige a mano quién cometió la falta (también en alertas ya validadas: el reconocimiento
    puede haberse equivocado o no haber visto el rostro). Queda como método 'manual' y en la bitácora, con
    el nombre anterior y cómo se había identificado."""
    incident = db.query(models.Incident).filter_by(id=incident_id).first()
    if not incident:
        raise HTTPException(status_code=404, detail='Incidencia no encontrada')
    workshop = db.query(models.Workshop).filter_by(id=incident.workshop_id).first()
    ensure_workshop_access(workshop, current_user)
    persona = None
    if payload.persona_id is not None:
        persona = db.query(models.Persona).filter_by(id=payload.persona_id, is_active=True).first()
        allowed = allowed_workshop_ids(current_user)
        if persona is None or (allowed is not None and not (
            {persona.workshop_id} | {m.workshop_id for m in db.query(models.PersonaLaboratorio).filter_by(persona_id=persona.id)})
            & set(allowed)):
            raise HTTPException(status_code=404, detail='Persona no encontrada')
    if incident.persona_id == payload.persona_id and (persona is None or incident.identidad_metodo == 'manual'):
        return single_incident_response(db, incident, workshop)  # nada que cambiar

    antes = incident.persona_nombre or 'Sin identificar'
    metodo_antes = METODOS_IDENTIDAD.get(incident.identidad_metodo or '', incident.identidad_metodo)
    incident.persona_id = persona.id if persona else None
    incident.persona_nombre = persona.nombres if persona else None
    incident.identidad_metodo = 'manual' if persona else None
    incident.similitud = None
    db.commit()
    ahora = persona.nombres if persona else 'Sin identificar'
    registrar(db, current_user, 'ASIGNAR_PERSONA', 'incidencias',
              f'{incident.code} ({incident.title}): {antes}' + (f' (por {metodo_antes})' if metodo_antes else '')
              + f' -> {ahora}')
    return single_incident_response(db, incident, workshop)
