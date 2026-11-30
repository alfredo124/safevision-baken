"""Rutas para gestionar una cámara registrada: apagar, encender, editar, reemplazar el video y eliminar."""

from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.core.bitacora import registrar
from app.core.database import get_db
from app.modules.ai_vision import models, schemas
from app.modules.ai_vision.services import video_processor
from app.modules.auth_db.dependencies import get_current_user

from .servicio import camara_editable, camera_response, resincronizar, talleres_de
from .videos import es_video_subido, guardar_video, remove_video_file


router = APIRouter(prefix='/modules/ai_vision', tags=['ai_vision'])


@router.post('/cameras/{camera_id}/apagar', response_model=schemas.CameraResponse)
def apagar_camara(camera_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Apaga la cámara: deja de leerse y de analizarse, pero conserva configuración, taller e historial."""
    camera = camara_editable(camera_id, db, current_user)
    if camera.enabled:
        antes = talleres_de(db, camera.id)
        camera.enabled = False
        camera.status = 'offline'
        db.commit()
        resincronizar(db, antes)
        video_processor.release_camera(camera.id)
        registrar(db, current_user, 'APAGAR_CAMARA', 'camaras', f'{camera.name} (id {camera.id})')
    return camera_response(camera)


@router.post('/cameras/{camera_id}/encender', response_model=schemas.CameraResponse)
def encender_camara(camera_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Vuelve a encender la cámara. Si su taller tiene la práctica en curso, entra al análisis enseguida."""
    camera = camara_editable(camera_id, db, current_user)
    if not camera.enabled:
        antes = talleres_de(db, camera.id)
        camera.enabled = True
        db.commit()
        resincronizar(db, antes)
        registrar(db, current_user, 'ENCENDER_CAMARA', 'camaras', f'{camera.name} (id {camera.id})')
    return camera_response(camera)


@router.patch('/cameras/{camera_id}', response_model=schemas.CameraResponse)
def editar_camara(camera_id: int, datos: schemas.CameraUpdate, db: Session = Depends(get_db),
                  current_user=Depends(get_current_user)):
    """Cambia los parámetros de la cámara. Si cambia la fuente o cómo se lee, la cámara se reabre."""
    from app.core.permisos import is_admin
    from app.modules.ai_vision.camaras.estado import tipo_fuente
    camera = camara_editable(camera_id, db, current_user)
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
        antes = talleres_de(db, camera.id)
        video_processor.release_camera(camera.id)
        resincronizar(db, {taller: previas - {camera.id} for taller, previas in antes.items()})
    if nuevo_tamano and camera.original_path:
        # La copia del tamaño nuevo se prepara sin bloquear; al terminar, la cámara pasa a usarla.
        from app.modules.ai_vision.video_files import sincronizar_copias_en_segundo_plano
        sincronizar_copias_en_segundo_plano([camera.id])
    if cambiados:
        registrar(db, current_user, 'EDITAR_CAMARA', 'camaras',
                  f'{camera.name} (id {camera.id}): ' + ', '.join(cambiados))
    return camera_response(camera)


@router.post('/cameras/{camera_id}/video', response_model=schemas.CameraResponse)
async def reemplazar_video(camera_id: int, video: UploadFile = File(...), db: Session = Depends(get_db),
                           current_user=Depends(get_current_user)):
    """Cambia el video de una cámara de video: conserva su número, taller, configuración e historial.
    Los archivos anteriores (original y copias) se borran."""
    from app.modules.ai_vision.camaras.estado import tipo_fuente
    from app.modules.ai_vision.video_files import archivos_de
    camera = camara_editable(camera_id, db, current_user)
    if tipo_fuente(camera) != 'video':
        raise HTTPException(status_code=400, detail='Solo las cámaras de video pueden cambiar su archivo')
    anteriores = [Path(camera.stream_url)]
    if camera.original_path:
        anteriores += archivos_de(Path(camera.original_path))
    original_path, analizado = await guardar_video(video, camera.analysis_side)
    antes = talleres_de(db, camera.id)
    camera.stream_url = analizado
    camera.original_path = original_path.resolve().as_posix()
    db.commit()
    video_processor.release_camera(camera.id)  # se reabre con el video nuevo
    resincronizar(db, {taller: previas - {camera.id} for taller, previas in antes.items()})
    for ruta in {r for r in anteriores if r.resolve() != original_path.resolve()}:
        if es_video_subido(ruta):  # solo archivos subidos, nunca otros
            remove_video_file(ruta, db)
    registrar(db, current_user, 'REEMPLAZAR_VIDEO', 'camaras',
              f'{camera.name} (id {camera.id}): {video.filename or "video"}')
    return camera_response(camera)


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

    stored_video_path = Path(camera.stream_url) if es_video_subido(Path(camera.stream_url)) else None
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
