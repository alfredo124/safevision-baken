"""Permisos y respuestas de cámaras: quién puede registrar o editar una cámara, a qué laboratorio
se asocia, bitácora y resincronizar la práctica en curso al cambiar una cámara."""

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.bitacora import registrar
from app.modules.ai_vision import models


def authorize_camera_creation(db: Session, current_user, laboratory_type: str):
    """El administrador registra cámaras de cualquier área. Un encargado, solo para su laboratorio:
    devuelve ese laboratorio para asociarle la cámara nueva (None para el administrador)."""
    from app.core.permisos import assigned_workshop, is_admin
    if is_admin(current_user):
        return None
    workshop = assigned_workshop(db, current_user)
    if laboratory_type != workshop.laboratory_type:
        raise HTTPException(status_code=403, detail='No puedes registrar cámaras para otra área')
    return workshop


def log_camera_created(db: Session, current_user, camera: models.Camera, origin: str) -> None:
    """Bitácora: cámara registrada (sin la URL completa: puede llevar usuario y clave)."""
    registrar(db, current_user, 'CREAR_CAMARA', 'camaras', f'{camera.name} ({camera.laboratory_type}, {origin})')


def link_to_workshop(db: Session, camera: models.Camera, workshop) -> None:
    """Asocia la cámara recién creada al laboratorio del encargado; si la práctica está en curso,
    empieza a analizarse sin reiniciarla."""
    if workshop is None:
        return
    from app.modules.reglas_lab.models import WorkshopCamera
    db.add(WorkshopCamera(workshop_id=workshop.id, camera_id=camera.id))
    db.commit()
    from app.modules.reglas_lab.practicas import monitoreo
    if monitoreo.is_active(workshop.id):
        previous = {row.camera_id for row in db.query(WorkshopCamera.camera_id).filter_by(workshop_id=workshop.id)} - {camera.id}
        monitoreo.sync_workshop(db, workshop.id, previous)


def camara_editable(camera_id: int, db: Session, current_user) -> models.Camera:
    from app.modules.ai_vision.camaras.estado import get_camera_for_user
    return get_camera_for_user(camera_id, db, current_user)


def talleres_de(db: Session, camera_id: int) -> dict[int, set[int]]:
    """{taller con práctica en curso que usa la cámara: sus cámaras encendidas ahora}."""
    from app.modules.reglas_lab.models import WorkshopCamera
    from app.modules.reglas_lab.practicas import monitoreo
    talleres = {row.workshop_id for row in db.query(WorkshopCamera.workshop_id).filter_by(camera_id=camera_id)}
    return {taller: {camera.id for camera in monitoreo.workshop_cameras(db, taller)}
            for taller in talleres if monitoreo.is_active(taller)}


def resincronizar(db: Session, antes: dict[int, set[int]]) -> None:
    """Con la práctica en curso: la cámara encendida entra al análisis y la apagada sale, sin reiniciarla."""
    from app.modules.reglas_lab.practicas import monitoreo
    for taller, previas in antes.items():
        monitoreo.sync_workshop(db, taller, previas)


def camera_response(camera: models.Camera):
    from app.modules.ai_vision.camaras.estado import describir_camara
    return describir_camara(camera)
