from pathlib import Path
from uuid import uuid4

import cv2
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session
from app.core.bitacora import registrar
from app.core.database import SessionLocal
from app.modules.ai_vision import models, schemas
from app.modules.auth_db.dependencies import get_current_user
from app.modules.ai_vision.services import video_processor

router = APIRouter(prefix='/modules/ai_vision', tags=['ai_vision'])
PROJECT_ROOT = Path(__file__).resolve().parents[3]
VIDEO_UPLOAD_DIR = PROJECT_ROOT / 'videos' / 'cameras'
MAX_VIDEO_SIZE = 500 * 1024 * 1024
ALLOWED_VIDEO_EXTENSIONS = {'.mp4', '.avi', '.mov', '.mkv', '.webm'}
MAX_LOCAL_CAMERA_INDEX = 5

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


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


@router.post('/cameras', response_model=schemas.CameraResponse)
def create_camera(camera: schemas.CameraCreate, db: Session = Depends(get_db), current_user = Depends(get_current_user)):
    workshop = authorize_camera_creation(db, current_user, camera.laboratory_type)
    db_camera = models.Camera(**camera.model_dump(), status='offline')
    db.add(db_camera)
    db.commit()
    db.refresh(db_camera)
    link_to_workshop(db, db_camera, workshop)
    log_camera_created(db, current_user, db_camera, 'fuente de video')
    return _respuesta(db_camera)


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
    return _respuesta(camera)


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


async def _guardar_video(video: UploadFile, analysis_side: int | None) -> tuple[Path, str]:
    """Guarda el original intacto y prepara la copia que se analiza (15 fps, tamaño según el equipo o el
    elegido). Devuelve (ruta del original, ruta que se analiza)."""
    extension = Path(video.filename or '').suffix.lower()
    if extension not in ALLOWED_VIDEO_EXTENSIONS:
        raise HTTPException(status_code=400, detail='Formato no permitido. Usa MP4, AVI, MOV, MKV o WEBM')
    from fastapi.concurrency import run_in_threadpool
    from app.modules.ai_vision.video_files import CARPETA_ORIGINALES, lado_para, preparar_copia, video_info
    CARPETA_ORIGINALES.mkdir(parents=True, exist_ok=True)
    original_path = CARPETA_ORIGINALES / f'{uuid4().hex}{extension}'
    total_size = 0
    try:
        with original_path.open('wb') as destination:
            while chunk := await video.read(1024 * 1024):
                total_size += len(chunk)
                if total_size > MAX_VIDEO_SIZE:
                    raise HTTPException(status_code=413, detail='El video supera el límite de 500 MB')
                destination.write(chunk)
        if total_size == 0:
            raise HTTPException(status_code=400, detail='El archivo de video está vacío')
        if await run_in_threadpool(video_info, original_path) is None:
            raise HTTPException(status_code=400, detail='No se pudo leer el video. Prueba con otro archivo o formato')
        # Copia a 15 fps y al tamaño de este equipo: con el original (hasta 60 fps y 1080p) leerlo ocupa la
        # CPU que necesita el análisis (ver video_files.py).
        copia = await run_in_threadpool(preparar_copia, original_path, lado_para(analysis_side))
        return original_path, (copia or original_path).resolve().as_posix()
    except Exception:
        original_path.unlink(missing_ok=True)
        raise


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
        original_path, camera_stream_url = await _guardar_video(video, None)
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
        if stored_video_path:
            stored_video_path.unlink(missing_ok=True)
        raise
    link_to_workshop(db, db_camera, workshop)
    log_camera_created(db, current_user, db_camera, 'video subido' if video else 'fuente de video')
    return _respuesta(db_camera)


def remove_video_file(path: Path, db: Session) -> None:
    """Borra el video subido de una cámara eliminada. Si otra cámara activa usa el mismo archivo, se deja.
    En Windows el archivo puede seguir abierto unos segundos por la captura que se está cerrando: se
    reintenta en segundo plano en vez de responder con error (la cámara ya quedó eliminada)."""
    import logging
    import threading
    import time

    if db.query(models.Camera.id).filter(models.Camera.stream_url == str(path), models.Camera.is_active.is_(True)).first():
        return

    def attempt():
        for _ in range(20):
            try:
                path.unlink(missing_ok=True)
                return
            except PermissionError:
                time.sleep(0.5)
        logging.getLogger(__name__).warning('No se pudo borrar el video %s (sigue en uso)', path)

    try:
        path.unlink(missing_ok=True)
    except PermissionError:
        threading.Thread(target=attempt, daemon=True).start()


def _camara_editable(camera_id: int, db: Session, current_user) -> models.Camera:
    from app.modules.ai_vision.router import get_camera_for_user
    return get_camera_for_user(camera_id, db, current_user)


def _talleres_de(db: Session, camera_id: int) -> dict[int, set[int]]:
    """{taller con práctica en curso que usa la cámara: sus cámaras encendidas ahora}."""
    from app.modules.reglas_lab.models import WorkshopCamera
    from app.modules.reglas_lab.practicas import monitoreo
    talleres = {row.workshop_id for row in db.query(WorkshopCamera.workshop_id).filter_by(camera_id=camera_id)}
    return {taller: {camera.id for camera in monitoreo.workshop_cameras(db, taller)}
            for taller in talleres if monitoreo.is_active(taller)}


def _resincronizar(db: Session, antes: dict[int, set[int]]) -> None:
    """Con la práctica en curso: la cámara encendida entra al análisis y la apagada sale, sin reiniciarla."""
    from app.modules.reglas_lab.practicas import monitoreo
    for taller, previas in antes.items():
        monitoreo.sync_workshop(db, taller, previas)


def _respuesta(camera: models.Camera):
    from app.modules.ai_vision.router import describir_camara
    return describir_camara(camera)


@router.post('/cameras/{camera_id}/apagar', response_model=schemas.CameraResponse)
def apagar_camara(camera_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Apaga la cámara: deja de leerse y de analizarse, pero conserva configuración, taller e historial."""
    camera = _camara_editable(camera_id, db, current_user)
    if camera.enabled:
        antes = _talleres_de(db, camera.id)
        camera.enabled = False
        camera.status = 'offline'
        db.commit()
        _resincronizar(db, antes)
        video_processor.release_camera(camera.id)
        registrar(db, current_user, 'APAGAR_CAMARA', 'camaras', f'{camera.name} (id {camera.id})')
    return _respuesta(camera)


@router.post('/cameras/{camera_id}/encender', response_model=schemas.CameraResponse)
def encender_camara(camera_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Vuelve a encender la cámara. Si su taller tiene la práctica en curso, entra al análisis enseguida."""
    camera = _camara_editable(camera_id, db, current_user)
    if not camera.enabled:
        antes = _talleres_de(db, camera.id)
        camera.enabled = True
        db.commit()
        _resincronizar(db, antes)
        registrar(db, current_user, 'ENCENDER_CAMARA', 'camaras', f'{camera.name} (id {camera.id})')
    return _respuesta(camera)


@router.patch('/cameras/{camera_id}', response_model=schemas.CameraResponse)
def editar_camara(camera_id: int, datos: schemas.CameraUpdate, db: Session = Depends(get_db),
                  current_user=Depends(get_current_user)):
    """Cambia los parámetros de la cámara. Si cambia la fuente o cómo se lee, la cámara se reabre."""
    from app.core.permisos import is_admin
    from app.modules.ai_vision.router import tipo_fuente
    camera = _camara_editable(camera_id, db, current_user)
    cambios = datos.model_dump(exclude_unset=True)
    if 'laboratory_type' in cambios and cambios['laboratory_type'] != camera.laboratory_type and not is_admin(current_user):
        raise HTTPException(status_code=403, detail='Solo el administrador cambia el área de una cámara')
    if 'stream_url' in cambios:
        if tipo_fuente(camera) != 'camara':
            raise HTTPException(status_code=400, detail='La fuente de un video o de la estación del navegador no se edita aquí')
        cambios['stream_url'] = cambios['stream_url'].strip()
    if cambios.get('password') == '':
        cambios.pop('password')  # vacío: se mantiene la clave actual
    if 'analysis_side' in cambios:
        cambios['analysis_side'] = cambios['analysis_side'] or None  # 0 = automático
    nuevo_tamano = 'analysis_side' in cambios and cambios['analysis_side'] != camera.analysis_side
    reabrir = any(k in cambios and cambios[k] != getattr(camera, k)
                  for k in ('stream_url', 'username', 'password', 'processing_fps'))
    nombres = {'name': 'nombre', 'laboratory_type': 'área', 'stream_url': 'fuente', 'username': 'usuario',
               'password': 'clave', 'confidence_threshold': 'confianza', 'processing_fps': 'imágenes por segundo',
               'overlay_enabled': 'recuadros', 'analysis_side': 'tamaño de análisis'}
    cambiados = [nombres[k] for k, v in cambios.items() if v != getattr(camera, k)]
    for campo, valor in cambios.items():
        setattr(camera, campo, valor)
    db.commit()
    if reabrir:
        antes = _talleres_de(db, camera.id)
        video_processor.release_camera(camera.id)
        _resincronizar(db, {taller: previas - {camera.id} for taller, previas in antes.items()})
    if nuevo_tamano and camera.original_path:
        # La copia del tamaño nuevo se prepara sin bloquear; al terminar, la cámara pasa a usarla.
        from app.modules.ai_vision.video_files import sincronizar_copias_en_segundo_plano
        sincronizar_copias_en_segundo_plano([camera.id])
    if cambiados:
        registrar(db, current_user, 'EDITAR_CAMARA', 'camaras',
                  f'{camera.name} (id {camera.id}): ' + ', '.join(cambiados))
    return _respuesta(camera)


@router.post('/cameras/{camera_id}/video', response_model=schemas.CameraResponse)
async def reemplazar_video(camera_id: int, video: UploadFile = File(...), db: Session = Depends(get_db),
                           current_user=Depends(get_current_user)):
    """Cambia el video de una cámara de video: conserva su número, taller, configuración e historial.
    Los archivos anteriores (original y copias) se borran."""
    from app.modules.ai_vision.router import tipo_fuente
    from app.modules.ai_vision.video_files import archivos_de
    camera = _camara_editable(camera_id, db, current_user)
    if tipo_fuente(camera) != 'video':
        raise HTTPException(status_code=400, detail='Solo las cámaras de video pueden cambiar su archivo')
    anteriores = [Path(camera.stream_url)]
    if camera.original_path:
        anteriores += archivos_de(Path(camera.original_path))
    original_path, analizado = await _guardar_video(video, camera.analysis_side)
    antes = _talleres_de(db, camera.id)
    camera.stream_url = analizado
    camera.original_path = original_path.resolve().as_posix()
    db.commit()
    video_processor.release_camera(camera.id)  # se reabre con el video nuevo
    _resincronizar(db, {taller: previas - {camera.id} for taller, previas in antes.items()})
    for ruta in {r for r in anteriores if r.resolve() != original_path.resolve()}:
        try:
            ruta.resolve().relative_to(VIDEO_UPLOAD_DIR.resolve())  # solo archivos subidos, nunca otros
        except ValueError:
            continue
        remove_video_file(ruta, db)
    registrar(db, current_user, 'REEMPLAZAR_VIDEO', 'camaras',
              f'{camera.name} (id {camera.id}): {video.filename or "video"}')
    return _respuesta(camera)


@router.delete('/cameras/{camera_id}', status_code=204)
def delete_camera(
    camera_id: int,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user),
):
    camera = db.query(models.Camera).filter(models.Camera.id == camera_id, models.Camera.is_active.is_(True)).first()
    if not camera:
        raise HTTPException(status_code=404, detail='Cámara no encontrada')

    from app.core.permisos import ensure_camera_access
    ensure_camera_access(db, current_user, camera.id)
    from app.modules.reglas_lab.models import Incident, WorkshopCamera

    has_history = db.query(Incident.id).filter_by(camera_id=camera.id).first() is not None
    camera_label = f'{camera.name} (id {camera.id})'  # antes de borrarla, para la bitácora

    stored_video_path = Path(camera.stream_url)
    try:
        stored_video_path.resolve().relative_to(VIDEO_UPLOAD_DIR.resolve())
    except ValueError:
        stored_video_path = None
    from app.modules.ai_vision.video_files import archivos_de
    videos = [stored_video_path] if stored_video_path else []
    if camera.original_path:
        videos = list({*videos, *archivos_de(Path(camera.original_path))})

    db.query(WorkshopCamera).filter_by(camera_id=camera.id).delete(synchronize_session=False)
    video_processor.release_camera(camera.id)
    if has_history:
        # El historial conserva sus propios datos (nombre, taller, laboratorio). De la cámara se borra la
        # fuente y las credenciales; solo queda una fila oculta para que su número no se reutilice
        # (SQLite reutiliza el último id) y no se mezcle con el historial de otra cámara.
        camera.is_active = False
        camera.status = 'offline'
        camera.stream_url = f'eliminada:{camera.id}'
        camera.output_stream_url = camera.ip_address = camera.username = camera.password = None
    else:
        db.delete(camera)
    db.commit()
    registrar(db, current_user, 'ELIMINAR_CAMARA', 'camaras',
              camera_label + (': se conserva su historial' if has_history else ''))
    for path in videos:
        remove_video_file(path, db)
