"""Rutas para registrar cámaras: por URL, desde el navegador (celular), detectadas en el equipo o
subiendo un video."""

from pathlib import Path
from uuid import uuid4

import cv2
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.ai_vision import models, schemas
from app.modules.auth_db.dependencies import get_current_user

from .servicio import authorize_camera_creation, camera_response, link_to_workshop, log_camera_created
from .videos import guardar_video

router = APIRouter(prefix='/modules/ai_vision', tags=['ai_vision'])
MAX_LOCAL_CAMERA_INDEX = 5


@router.post('/cameras', response_model=schemas.CameraResponse)
def create_camera(camera: schemas.CameraCreate, db: Session = Depends(get_db), current_user = Depends(get_current_user)):
    workshop = authorize_camera_creation(db, current_user, camera.laboratory_type)
    db_camera = models.Camera(**camera.model_dump(), status='offline')
    db.add(db_camera)
    db.commit()
    db.refresh(db_camera)
    link_to_workshop(db, db_camera, workshop)
    log_camera_created(db, current_user, db_camera, 'fuente de video')
    return camera_response(db_camera)


@router.post('/cameras/browser', response_model=schemas.CameraResponse, status_code=201)
def create_browser_camera(
    payload: schemas.BrowserCameraCreate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Cámara alimentada por una "estación de cámara" del navegador (celular o laptop)."""
    from app.modules.ai_vision.browser_ingest import BROWSER_PREFIX
    workshop = authorize_camera_creation(db, current_user, payload.laboratory_type)
    camera = models.Camera(
        name=payload.name.strip(),
        laboratory_type=payload.laboratory_type,
        stream_url=f'{BROWSER_PREFIX}{uuid4().hex}',
        source_type='BROWSER',
        status='offline',
    )
    db.add(camera)
    db.commit()
    db.refresh(camera)
    link_to_workshop(db, camera, workshop)
    log_camera_created(db, current_user, camera, 'estación del navegador')
    return camera_response(camera)


@router.get('/cameras/available', response_model=list[schemas.AvailableCameraResponse])
def get_available_cameras(db: Session = Depends(get_db), current_user = Depends(get_current_user)):
    registered_sources = {
        camera.stream_url
        for camera in db.query(models.Camera.stream_url).filter(models.Camera.is_active.is_(True)).all()
    }
    available = []
    for device_index in range(MAX_LOCAL_CAMERA_INDEX + 1):
        source_url = str(device_index)
        if source_url in registered_sources:
            continue

        capture = cv2.VideoCapture(device_index)
        try:
            if not capture.isOpened():
                continue
            success, _ = capture.read()
            if not success:
                continue
            available.append({
                'device_index': device_index,
                'name': f'Cámara conectada {device_index}',
                'stream_url': source_url,
                'width': int(capture.get(cv2.CAP_PROP_FRAME_WIDTH)),
                'height': int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT)),
            })
        finally:
            capture.release()
    return available


@router.post('/cameras/upload', response_model=schemas.CameraResponse, status_code=201)
async def create_camera_with_video(
    name: str = Form(..., min_length=1, max_length=120),
    laboratory_type: str = Form(..., pattern='^(QUIMICA|FISICA)$'),
    stream_url: str | None = Form(None),
    video: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user),
):
    workshop = authorize_camera_creation(db, current_user, laboratory_type)
    if bool(stream_url and stream_url.strip()) == bool(video):
        raise HTTPException(status_code=400, detail='Indica una URL de cámara o carga un video, no ambos')

    original_path = None
    if video:
        original_path, camera_stream_url = await guardar_video(video, None)
    else:
        camera_stream_url = stream_url.strip()

    db_camera = models.Camera(
        name=name.strip(),
        laboratory_type=laboratory_type,
        stream_url=camera_stream_url,
        original_path=original_path.resolve().as_posix() if original_path else None,
        status='offline',
    )
    try:
        db.add(db_camera)
        db.commit()
        db.refresh(db_camera)
    except Exception:
        db.rollback()
        if original_path:  # no dejar en disco el video de una cámara que no se guardó
            for ruta in {original_path, Path(camera_stream_url)}:
                ruta.unlink(missing_ok=True)
        raise
    link_to_workshop(db, db_camera, workshop)
    log_camera_created(db, current_user, db_camera, 'video subido' if video else 'fuente de video')
    return camera_response(db_camera)
