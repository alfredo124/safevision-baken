"""Rutas para iniciar y finalizar la práctica de un laboratorio (análisis de sus cámaras y sesión
guardada) y ver su estado en curso."""

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.bitacora import registrar
from app.core.database import get_db
from app.modules.auth_db.dependencies import get_current_user
from app.modules.reglas_lab import models
from app.modules.reglas_lab.comun import ensure_workshop_access

from .respuestas import nombre_de, session_payload, workshop_for_monitoring
from .schemas import Participantes

router = APIRouter()


@router.post('/workshops/{workshop_id}/monitoring/start')
def start_monitoring(workshop_id: int, payload: Participantes | None = Body(default=None),
                     db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Inicia la práctica: analiza todas las cámaras del taller aunque nadie mire el video.
    `persona_ids`: las personas que participan (el reconocimiento facial busca solo entre ellas).
    Las incidencias anteriores se conservan siempre: lo ocurrido en el laboratorio no se borra."""
    from app.modules.reglas_lab.practicas import monitoreo, participantes, sesiones
    workshop = workshop_for_monitoring(db, workshop_id, current_user)
    already_open = sesiones.open_session_for(db, workshop_id) is not None
    session = sesiones.start_session(db, workshop, current_user.id)  # antes del análisis: las alertas ya la usan
    if payload and payload.persona_ids:
        nuevos = participantes.agregar_participantes(db, session, payload.persona_ids, nombre_de(current_user),
                                                     al_iniciar=not already_open)
        db.commit()
        if nuevos:
            registrar(db, current_user, 'PARTICIPANTES_PRACTICA', 'practicas',
                      f'{session.code}: {len(nuevos)} participante(s): ' + ', '.join(p.persona_nombre for p in nuevos))
    cameras = monitoreo.start_workshop(db, workshop_id)
    if not already_open:
        registrar(db, current_user, 'INICIAR_PRACTICA', 'practicas', f'{session.code} en {workshop.name}')
        from app.modules.reglas_lab import notificaciones
        notificaciones.aviso_practica(workshop_id, True, session.code, nombre_de(current_user))
    return {'workshop_id': workshop_id, 'cameras': cameras,
            'session': session_payload(db, session)}


@router.post('/workshops/{workshop_id}/monitoring/stop')
def stop_monitoring(workshop_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    from app.modules.reglas_lab.practicas import monitoreo, sesiones
    workshop = workshop_for_monitoring(db, workshop_id, current_user)
    cameras = monitoreo.stop_workshop(db, workshop_id)
    session = sesiones.end_session(db, workshop_id, current_user.id)
    if session is not None:
        registrar(db, current_user, 'FINALIZAR_PRACTICA', 'practicas', f'{session.code} en {workshop.name}')
        from app.modules.reglas_lab import notificaciones
        notificaciones.aviso_practica(workshop_id, False, session.code, nombre_de(current_user))
    return {'workshop_id': workshop_id, 'cameras': cameras,
            'session': session_payload(db, session) if session else None}


@router.get('/workshops/{workshop_id}/monitoring')
def monitoring_status(workshop_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    from app.modules.reglas_lab.practicas import monitoreo
    workshop = db.query(models.Workshop).filter_by(id=workshop_id, is_active=True).first()
    if not workshop:
        raise HTTPException(status_code=404, detail='Taller no encontrado')
    ensure_workshop_access(workshop, current_user)
    from app.modules.reglas_lab.practicas.sesiones import open_session_for
    session = open_session_for(db, workshop_id)
    return {'workshop_id': workshop_id, 'active': monitoreo.is_active(workshop_id),
            'cameras': monitoreo.workshop_status(db, workshop_id),
            'session': session_payload(db, session) if session else None}
