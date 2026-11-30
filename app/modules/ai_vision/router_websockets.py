"""WebSockets: recuadros del análisis en vivo y recepción de video de la estación (celular o PC)."""

import asyncio
import json

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect

from app.core.database import SessionLocal
from app.modules.ai_vision import models
from app.modules.ai_vision.camaras.estado import get_camera_for_user
from app.modules.ai_vision.services import video_processor
from app.modules.auth_db.dependencies import get_user_from_token

router = APIRouter(prefix='/modules/ai_vision', tags=['ai_vision'])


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
            if received % 50 == 0 and not await run_in_threadpool(sigue_encendida, camera_id):
                await websocket.close(code=4410)  # la apagaron mientras transmitía
                return
            accepted = slot.push(frame)
            await websocket.send_text(json.dumps({'ack': received, 'accepted': accepted}))
    except WebSocketDisconnect:
        pass
    finally:
        slot.release(owner)


def sigue_encendida(camera_id: int) -> bool:
    db = SessionLocal()
    try:
        camera = db.get(models.Camera, camera_id)
        return bool(camera and camera.is_active and camera.enabled)
    finally:
        db.close()
