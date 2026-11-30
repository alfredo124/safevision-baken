"""Permisos y respuestas compartidas por las rutas de prácticas."""

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.permisos import allowed_workshop_ids
from app.modules.reglas_lab import models
from app.modules.reglas_lab.comun import ensure_can_manage, ensure_workshop_access


def nombre_de(user) -> str | None:
    return getattr(user, 'full_name', None) or getattr(user, 'username', None)


# --------------------------------------------------------------------- monitoreo
def workshop_for_monitoring(db: Session, workshop_id: int, current_user) -> models.Workshop:
    ensure_can_manage(current_user)
    workshop = db.query(models.Workshop).filter_by(id=workshop_id, is_active=True).first()
    if not workshop:
        raise HTTPException(status_code=404, detail='Taller no encontrado')
    ensure_workshop_access(workshop, current_user)
    return workshop


def session_payload(db: Session, session: models.PracticeSession) -> dict:
    from app.modules.reglas_lab.practicas import sesiones
    stats = sesiones.session_stats(db, [session.id])[session.id]
    return sesiones.session_response(session, stats, sesiones.user_names(db, [session]))


def sesion_visible(db: Session, session_id: int, current_user, abierta: bool = False) -> models.PracticeSession:
    session = db.get(models.PracticeSession, session_id)
    allowed = allowed_workshop_ids(current_user)
    if session is None or (allowed is not None and session.workshop_id not in allowed):
        raise HTTPException(status_code=404, detail='Práctica no encontrada')
    if abierta:
        ensure_can_manage(current_user)
        if session.ended_at is not None:
            raise HTTPException(status_code=409, detail='La práctica ya terminó')
    return session
