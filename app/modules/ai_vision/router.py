import cv2
from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
import asyncio
import json
from app.core.database import SessionLocal
from app.modules.ai_vision import models, schemas
from app.modules.auth_db.dependencies import get_current_user, get_user_from_token
from app.modules.ai_vision.services import video_processor

router = APIRouter(prefix='/modules/ai_vision', tags=['ai_vision'])

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def frame_generator(camera_id, subscription=None, live=False):
    sequence = 0
    try:
        while True:
            frame_bytes, _, sequence = video_processor.get_frame(camera_id, after_sequence=sequence, live=live)
            if frame_bytes is None:
                break
            yield (b'--frame\r\n'
                   b'Content-Type: image/jpeg\r\n\r\n' + frame_bytes + b'\r\n')
    finally:
        video_processor.unsubscribe(camera_id, subscription)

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
        from app.modules.ai_vision.video_files import lado_automatico
        camera.lado_auto = lado_automatico()
    return camera


@router.get('/video_feed/{camera_id}')
def video_feed(camera_id: int, token: str | None = Query(None), sync: bool = Query(True),
               db: Session = Depends(get_db)):
    """Video limpio. sync=true (por defecto): retrasado para coincidir con los recuadros.
    sync=false: en vivo, sin retraso; los recuadros llegan algo atrasados."""
    if not token:
        raise HTTPException(status_code=401, detail='Autenticación requerida')
    current_user = get_user_from_token(token)
    camera = camera_encendida(camera_id, db, current_user)

    try:
        subscription = video_processor.subscribe(
            camera.id,
            camera.stream_url,
            draw_boxes=camera.overlay_enabled,
            confidence_threshold=camera.confidence_threshold,
            processing_fps=camera.processing_fps,
            focus=True,  # video continuo = cámara ampliada en Monitoreo: prioridad en los turnos de análisis
        )
    except RuntimeError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error

    return StreamingResponse(
        frame_generator(camera.id, subscription, live=not sync),
        media_type='multipart/x-mixed-replace; boundary=frame'
    )

@router.get('/snapshot/{camera_id}')
def video_snapshot(camera_id: int, sync: bool = Query(True), db: Session = Depends(get_db),
                   current_user=Depends(get_current_user)):
    """Última imagen de la cámara para la cuadrícula (se consulta ~6 veces por segundo).

    A diferencia de video_feed, no mantiene una conexión abierta por miniatura y el token
    viaja en la cabecera Authorization, no en la URL.
    """
    from fastapi import Response
    camera = camera_encendida(camera_id, db, current_user)
    try:
        jpeg = video_processor.snapshot(
            camera.id, camera.stream_url, live=not sync,
            confidence_threshold=camera.confidence_threshold, processing_fps=camera.processing_fps,
        )
    except RuntimeError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    if jpeg is None:
        raise HTTPException(status_code=503, detail='La cámara todavía no tiene imagen')
    return Response(jpeg, media_type='image/jpeg', headers={'Cache-Control': 'no-store'})


@router.websocket("/ws/detections/{camera_id}")
async def websocket_detections(websocket: WebSocket, camera_id: int):
    token = websocket.query_params.get('token')
    if not token:
        await websocket.close(code=4401)
        return
    try:
        current_user = get_user_from_token(token)
        db = SessionLocal()
        try:
            get_camera_for_user(camera_id, db, current_user)
        finally:
            db.close()
    except HTTPException as exc:
        await websocket.close(code=4403 if exc.status_code == 403 else 4401)
        return

    live = websocket.query_params.get('sync') in ('0', 'false')
    await websocket.accept()
    # Mensajes del motor (Tarea 1C): uno por análisis, no por frame. Sin práctica
    # iniciada se envía un aviso cada 2 s para que el cliente borre los recuadros.
    last_sent, idle_since = None, 0.0
    try:
        while True:
            status = video_processor.monitoring_status(camera_id)
            overlay = video_processor.latest_overlay(camera_id, live=live)
            now = asyncio.get_running_loop().time()
            meta = {'sync': not live}
            if status:
                meta.update(sync_delay=0.0 if live else status['sync_delay'], analysis_rate=status['analysis_rate'],
                            started_at=status['started_at'], reconnecting=status.get('reconnecting', False))
            if status and status.get('reconnecting'):
                overlay = None  # sin señal: no se muestran recuadros antiguos
            if overlay is not None and overlay.get('analysis_id') != last_sent:
                await websocket.send_text(json.dumps({**overlay, **meta}))
                last_sent, idle_since = overlay.get('analysis_id'), now
            elif overlay is not None and now - idle_since >= 1.0:
                # Latido: el análisis siguiente tarda (p. ej. el video volvió a empezar), pero la práctica
                # sigue. Sin esto el navegador daba el mensaje por viejo y mostraba "práctica no iniciada".
                await websocket.send_text(json.dumps({
                    'camera_id': camera_id, 'monitoring': bool(status), 'heartbeat': True, 'people': [], **meta,
                }))
                idle_since = now
            elif overlay is None and now - idle_since >= 1.0:
                # Sin práctica: aviso para borrar recuadros. Con práctica pero aún sin un
                # análisis que mostrar: "sincronizando" (no es "práctica no iniciada").
                await websocket.send_text(json.dumps({
                    'camera_id': camera_id, 'monitoring': bool(status), 'warming_up': bool(status),
                    'people': [], **meta,
                }))
                idle_since, last_sent = now, None
            await asyncio.sleep(0.1)
    except WebSocketDisconnect:
        pass

@router.websocket('/ws/ingest/{camera_id}')
async def websocket_ingest(websocket: WebSocket, camera_id: int):
    """Recibe JPEG de una estación de cámara del navegador (Tarea 0C).

    Control de saturación: tras cada frame se responde {"ack": n}; la estación envía el
    siguiente solo al recibirlo, así no se acumula cola. Los frames viven solo en memoria.
    """
    from fastapi.concurrency import run_in_threadpool
    from app.modules.ai_vision.browser_ingest import decode_jpeg, get_slot, is_browser_source

    async def reject(code: int):
        # Se acepta y se cierra con el código: si se cierra antes de aceptar, el navegador solo ve un
        # error genérico (1006) y no sabe si reintentar o avisar (p. ej. "otra estación ya transmite").
        await websocket.accept()
        await websocket.close(code=code)

    token = websocket.query_params.get('token')
    if not token:
        await reject(4401)
        return
    try:
        current_user = get_user_from_token(token)
        db = SessionLocal()
        try:
            camera = get_camera_for_user(camera_id, db, current_user)
            stream_url, encendida = camera.stream_url, camera.enabled
        finally:
            db.close()
    except HTTPException as exc:
        await reject(4403 if exc.status_code == 403 else 4404 if exc.status_code == 404 else 4401)
        return
    if not encendida:
        await reject(4410)  # la cámara está apagada: la estación lo avisa en vez de transmitir
        return
    if not is_browser_source(stream_url):
        await reject(4400)  # no es una cámara del navegador
        return
    slot = get_slot(stream_url)
    if slot.busy():
        await reject(4409)  # otra estación está transmitiendo esta cámara
        return

    await websocket.accept()
    owner = slot.claim()
    received = 0
    try:
        while True:
            data = await websocket.receive_bytes()
            if not slot.touch(owner):  # otra conexión tomó la cámara (esta llevaba un rato muda)
                await websocket.close(code=4409)
                return
            frame = await run_in_threadpool(decode_jpeg, data)
            if frame is None:
                await websocket.send_text(json.dumps({'error': 'Frame inválido o demasiado grande'}))
                continue
            received += 1
            if received % 50 == 0 and not await run_in_threadpool(_sigue_encendida, camera_id):
                await websocket.close(code=4410)  # la apagaron mientras transmitía
                return
            accepted = slot.push(frame)
            await websocket.send_text(json.dumps({'ack': received, 'accepted': accepted}))
    except WebSocketDisconnect:
        pass
    finally:
        slot.release(owner)


def _sigue_encendida(camera_id: int) -> bool:
    db = SessionLocal()
    try:
        camera = db.get(models.Camera, camera_id)
        return bool(camera and camera.is_active and camera.enabled)
    finally:
        db.close()


@router.get('/rendimiento')
def performance_profile(current_user=Depends(get_current_user)):
    """Equipo detectado, tiempo medido por análisis y límite por cámara (automático o manual)."""
    from app.modules.ai_vision.services import performance_summary
    return performance_summary()


@router.get('/cameras', response_model=list[schemas.CameraResponse])
def get_cameras(db: Session = Depends(get_db), current_user = Depends(get_current_user)):
    from app.core.permisos import allowed_camera_ids
    query = db.query(models.Camera).filter(models.Camera.is_active == True)
    allowed = allowed_camera_ids(db, current_user)  # encargado: solo las de su laboratorio
    if allowed is not None:
        query = query.filter(models.Camera.id.in_(allowed))

    # station_connected: para que la estación no ofrezca una cámara que ya transmite otro equipo.
    return [describir_camara(camera) for camera in query.all()]
