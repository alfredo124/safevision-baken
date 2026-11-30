"""Videos subidos como cámara: formatos permitidos, guardar el original y la copia que se analiza, y
borrar solo archivos de la carpeta de videos subidos."""

from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.core.config import PROJECT_ROOT
from app.modules.ai_vision import models


VIDEO_UPLOAD_DIR = PROJECT_ROOT / 'videos' / 'cameras'
MAX_VIDEO_SIZE = 500 * 1024 * 1024
ALLOWED_VIDEO_EXTENSIONS = {'.mp4', '.avi', '.mov', '.mkv', '.webm'}
async def guardar_video(video: UploadFile, analysis_side: int | None) -> tuple[Path, str]:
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


def es_video_subido(ruta: Path) -> bool:
    """True si el archivo está en la carpeta de videos subidos (nunca se borra un video de otra carpeta)."""
    try:
        ruta.resolve().relative_to(VIDEO_UPLOAD_DIR.resolve())
    except ValueError:
        return False
    return True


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
