"""Rutas de los participantes de una práctica (el reconocimiento facial busca solo entre ellos)."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.bitacora import registrar
from app.core.database import get_db
from app.modules.auth_db.dependencies import get_current_user
from app.modules.reglas_lab import models

from .respuestas import nombre_de, sesion_visible
from .schemas import Participantes

router = APIRouter()


@router.get('/sessions/{session_id}/participantes')
def listar_participantes(session_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Personas que participan (o participaron) en la práctica, con sus alertas en ella."""
    from sqlalchemy import func
    from app.modules.reglas_lab.practicas import participantes
    sesion_visible(db, session_id, current_user)
    alertas = dict(db.query(models.Incident.persona_id, func.count())
                   .filter(models.Incident.session_id == session_id, models.Incident.persona_id.isnot(None))
                   .group_by(models.Incident.persona_id).all())
    return [{**participantes.salida_participante(p), 'alertas': alertas.get(p.persona_id, 0)}
            for p in participantes.participantes(db, session_id)]


@router.post('/sessions/{session_id}/participantes')
def agregar_participantes(session_id: int, payload: Participantes, db: Session = Depends(get_db),
                          current_user=Depends(get_current_user)):
    """Agrega participantes con la práctica en curso (p. ej. alguien que llegó tarde)."""
    from app.modules.reglas_lab.practicas import monitoreo, participantes
    session = sesion_visible(db, session_id, current_user, abierta=True)
    nuevos = participantes.agregar_participantes(db, session, payload.persona_ids, nombre_de(current_user), al_iniciar=False)
    db.commit()
    if nuevos:
        monitoreo.refresh_identity(db, session.workshop_id)
        registrar(db, current_user, 'PARTICIPANTES_PRACTICA', 'practicas',
                  f'{session.code}: agregó ' + ', '.join(p.persona_nombre for p in nuevos))
    return [participantes.salida_participante(p) for p in participantes.participantes(db, session_id)]


@router.delete('/sessions/{session_id}/participantes/{persona_id}')
def quitar_participante(session_id: int, persona_id: int, db: Session = Depends(get_db),
                        current_user=Depends(get_current_user)):
    """Quita a alguien listado por error. No se puede si ya tiene alertas en la práctica."""
    from app.modules.reglas_lab.practicas import monitoreo
    session = sesion_visible(db, session_id, current_user, abierta=True)
    fila = db.query(models.PracticeParticipant).filter_by(session_id=session_id, persona_id=persona_id).first()
    if fila is None:
        raise HTTPException(status_code=404, detail='No participa en esta práctica')
    if db.query(models.Incident).filter_by(session_id=session_id, persona_id=persona_id).first():
        raise HTTPException(status_code=409, detail='Tiene alertas en esta práctica: su participación se conserva')
    nombre = fila.persona_nombre
    db.delete(fila)
    db.commit()
    monitoreo.refresh_identity(db, session.workshop_id)
    registrar(db, current_user, 'PARTICIPANTES_PRACTICA', 'practicas', f'{session.code}: quitó a {nombre}')
    return {'ok': True}
