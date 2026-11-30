"""Rutas de las capturas de evidencia de cada incidencia y de cada falta (con permisos del laboratorio)."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.auth_db.dependencies import get_current_user
from app.modules.reglas_lab import models
from app.modules.reglas_lab.comun import ensure_workshop_access


router = APIRouter()


def serve_capture(db: Session, incident_id: int, current_user, fault_id: int | None = None):
    """Devuelve la captura enmascarada tras comprobar el acceso al taller de la incidencia.

    La ruta del archivo sale siempre de la base de datos, nunca de la petición.
    """
    from fastapi.responses import FileResponse
    from app.modules.ai_vision.capture import CAPTURE_DIR, PROJECT_ROOT

    incident = db.query(models.Incident).filter_by(id=incident_id).first()
    if not incident:
        raise HTTPException(status_code=404, detail='Incidencia no encontrada')
    workshop = db.query(models.Workshop).filter_by(id=incident.workshop_id).first()
    ensure_workshop_access(workshop, current_user)
    if fault_id is None:
        capture_path = incident.capture_path
    else:
        fault = db.query(models.IncidentFault).filter_by(id=fault_id, incident_id=incident.id).first()
        if not fault:
            raise HTTPException(status_code=404, detail='Falta no encontrada')
        capture_path = fault.capture_path
    if not capture_path:
        raise HTTPException(status_code=404, detail='La incidencia no tiene captura')
    path = (PROJECT_ROOT / capture_path).resolve()
    try:
        path.relative_to(CAPTURE_DIR.resolve())  # nunca servir archivos fuera de capturas/
    except ValueError as error:
        raise HTTPException(status_code=404, detail='Captura no disponible') from error
    if not path.is_file():
        raise HTTPException(status_code=404, detail='Captura no disponible')
    return FileResponse(path, media_type='image/jpeg', headers={'Cache-Control': 'private, no-store'})


@router.get('/incidents/{incident_id}/faults/{fault_id}/capture')
def fault_capture(incident_id: int, fault_id: int, db: Session = Depends(get_db),
                  current_user=Depends(get_current_user)):
    """Evidencia de una falta concreta de la alerta."""
    return serve_capture(db, incident_id, current_user, fault_id)


@router.get('/incidents/{incident_id}/capture')
def incident_capture(incident_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Primera captura de la incidencia, solo para quien puede ver ese taller."""
    return serve_capture(db, incident_id, current_user)
