"""Ruta del listado de cámaras que ve cada usuario (el encargado, solo las de su laboratorio)."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.ai_vision import models, schemas
from app.modules.auth_db.dependencies import get_current_user

from .estado import describir_camara

router = APIRouter(prefix='/modules/ai_vision', tags=['ai_vision'])


@router.get('/cameras', response_model=list[schemas.CameraResponse])
def get_cameras(db: Session = Depends(get_db), current_user = Depends(get_current_user)):
    from app.core.permisos import allowed_camera_ids
    query = db.query(models.Camera).filter(models.Camera.is_active == True)
    allowed = allowed_camera_ids(db, current_user)  # encargado: solo las de su laboratorio
    if allowed is not None:
        query = query.filter(models.Camera.id.in_(allowed))

    # station_connected: para que la estación no ofrezca una cámara que ya transmite otro equipo.
    return [describir_camara(camera) for camera in query.all()]
