"""Rutas de video: transmisión MJPEG, miniatura y rendimiento del análisis en este equipo."""

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.ai_vision.camaras.estado import camera_encendida
from app.modules.ai_vision.services import video_processor
from app.modules.auth_db.dependencies import get_current_user, get_user_from_token

router = APIRouter(prefix='/modules/ai_vision', tags=['ai_vision'])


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


@router.get('/rendimiento')
def performance_profile(current_user=Depends(get_current_user)):
    """Equipo detectado, tiempo medido por análisis y límite por cámara (automático o manual)."""
    from app.modules.ai_vision.services import performance_summary
    return performance_summary()
