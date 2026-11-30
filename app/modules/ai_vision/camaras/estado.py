"""Estado de una cámara para el navegador (activa, apagada, desconectada), tipo de fuente y acceso
según el laboratorio del usuario."""

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.modules.ai_vision import models
from app.modules.ai_vision.services import video_processor


def get_camera_for_user(camera_id: int, db: Session, current_user):
    camera = db.query(models.Camera).filter(models.Camera.id == camera_id, models.Camera.is_active.is_(True)).first()
    if not camera:
        raise HTTPException(status_code=404, detail='Cámara no encontrada')
    from app.core.permisos import ensure_camera_access
    ensure_camera_access(db, current_user, camera.id)  # encargado: solo cámaras de su laboratorio
    return camera


def camera_encendida(camera_id: int, db: Session, current_user):
    """Como get_camera_for_user, pero una cámara apagada no se abre (409): no consume recursos."""
    camera = get_camera_for_user(camera_id, db, current_user)
    if not camera.enabled:
        raise HTTPException(status_code=409, detail='La cámara está apagada')
    return camera


def tipo_fuente(camera) -> str:
    from app.modules.ai_vision.browser_ingest import is_browser_source
    if is_browser_source(camera.stream_url):
        return 'navegador'
    url = camera.stream_url
    return 'camara' if url.isdigit() or '://' in url else 'video'


def estado_camara(camera) -> str:
    """activa | apagada (la apagó un usuario) | desconectada (la fuente no responde; se reintenta sola)."""
    if not camera.enabled:
        return 'apagada'
    tipo = tipo_fuente(camera)
    if tipo == 'navegador':
        from app.modules.ai_vision.browser_ingest import station_busy
        return 'activa' if station_busy(camera.stream_url) else 'desconectada'
    if tipo == 'video':
        from pathlib import Path
        from app.modules.ai_vision.services import resolve_source
        if not Path(resolve_source(camera.stream_url)).is_file():
            return 'desconectada'
    stream = video_processor.streams.get(camera.id)
    return 'desconectada' if stream is not None and stream.error else 'activa'


def describir_camara(camera):
    """Completa los datos calculados de la respuesta (estado, tipo de fuente...)."""
    from app.modules.ai_vision.browser_ingest import is_browser_source, station_busy
    camera.station_connected = is_browser_source(camera.stream_url) and station_busy(camera.stream_url)
    camera.estado = estado_camara(camera)
    camera.tipo_fuente = tipo_fuente(camera)
    camera.tiene_original = bool(camera.original_path)
    camera.has_credentials = bool(camera.username or camera.password)
    if camera.tipo_fuente == 'video':
        from app.modules.ai_vision.video_files import lado_automatico_si_se_sabe
        camera.lado_auto = lado_automatico_si_se_sabe()
    return camera
