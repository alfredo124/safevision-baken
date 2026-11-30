"""Videos subidos como cámara: se guardan a 15 fps y como máximo `config.video_max_lado()` px de lado
(1280 desde el 2026-11-29: con 640 los rostros quedaban demasiado pequeños para reconocerlos; la vista que
va al navegador se reduce aparte, ver config.vista_max_lado()).

Medido el 2026-11-11 con 4 cámaras de archivo en CPU (4 núcleos): con los videos originales
(25-60 fps, hasta 960x720) leerlos en tiempo real ocupa cerca de la mitad de la CPU y deja a
YOLO sin núcleos libres. PyTorch reparte cada análisis entre todos los núcleos y espera al más
lento, así que cada análisis pasó de ~0,5 s a 20-70 s: 0,01 análisis/s por cámara y ninguna
alerta. Con los videos a 15 fps y 640 px: 0,42 análisis/s por cámara, video en tiempo real y
alertas normales. El análisis usa ~2 imágenes/s y la vista ~6-15, así que no se pierde nada.
"""

from __future__ import annotations

import logging
from pathlib import Path

import cv2

from app.core.config import PROJECT_ROOT

logger = logging.getLogger(__name__)

MAX_FPS = 15.0


def max_side() -> int:
    from app.core import config
    return config.video_max_lado()


# --- Original y copia de trabajo según el equipo (2026-11-29) -----------------------------------------
# Al subir un video se guarda el original intacto en originales/ y se analiza una copia del tamaño que el
# equipo que ejecuta el backend puede leer en tiempo real. Si el backend corre en otro PC (más o menos
# potente), la copia se regenera desde el original al arrancar. Una copia por tamaño: se hace una vez.

CARPETA_VIDEOS = PROJECT_ROOT / 'videos' / 'cameras'
CARPETA_ORIGINALES = CARPETA_VIDEOS / 'originales'
LADO_ORIGINAL = 4096  # "original": sin reducir (salvo videos enormes)


def lado_automatico() -> int:
    """Lado de análisis para este equipo. SAFEVISION_VIDEO_MAX_LADO, si está definida, manda.
    GPU: original. CPU: 6 o más núcleos físicos 1280, 4-5 960, menos 640 (con 2 núcleos, leer un video
    grande en tiempo real deja a YOLO sin CPU; ver la nota del 2026-11-11 arriba)."""
    import os
    if os.environ.get('SAFEVISION_VIDEO_MAX_LADO'):
        return max_side()
    from app.modules.ai_vision import performance
    try:
        import torch
        if torch.cuda.is_available():
            return LADO_ORIGINAL
    except Exception:  # noqa: BLE001  sin torch o sin CUDA: se decide por la CPU
        pass
    nucleos = performance.physical_cores()
    return 1280 if nucleos >= 6 else 960 if nucleos >= 4 else 640


def lado_automatico_si_se_sabe() -> int | None:
    """Para mostrar en pantalla, sin esperar: None mientras torch no esté cargado. Importarlo tarda ~10 s en
    un PC lento y congelaría la lista de cámaras; el servidor lo carga al arrancar (preparar el análisis)."""
    import os
    import sys
    if os.environ.get('SAFEVISION_VIDEO_MAX_LADO') or 'torch' in sys.modules:
        return lado_automatico()
    return None


def lado_para(analysis_side: int | None) -> int:
    return analysis_side or lado_automatico()


def copia_para(original: Path, lado: int) -> Path:
    """Ruta de la copia de trabajo de un original para un tamaño (no la crea)."""
    return CARPETA_VIDEOS / f'{original.stem}-{lado}.mp4'


_candados: dict[str, "threading.Lock"] = {}
_candados_lock = __import__('threading').Lock()


def _candado(ruta: Path):
    """Un candado por copia: al arrancar y al editar a la vez no se genera dos veces el mismo archivo."""
    import threading
    with _candados_lock:
        return _candados.setdefault(str(ruta), threading.Lock())


def preparar_copia(original: Path, lado: int) -> Path | None:
    """Copia de trabajo del original a ese tamaño (la crea si falta). El original mismo si ya cabe."""
    with _candado(copia_para(original, lado)):
        return _preparar_copia(original, lado)


def _preparar_copia(original: Path, lado: int) -> Path | None:
    info = video_info(original)
    if info is None:
        return None
    fps, width, height = info
    if fps <= MAX_FPS + 0.5 and max(width, height) <= lado:
        return original
    destino = copia_para(original, lado)
    if destino.is_file() and video_info(destino) is not None:
        return destino
    temporal = destino.with_name(destino.stem + '.tmp.mp4')
    if not optimize_video(original, temporal, max_lado=lado):
        return None
    temporal.replace(destino)
    return destino


def archivos_de(original: Path) -> list[Path]:
    """El original y todas sus copias de trabajo (para borrarlos con la cámara)."""
    return [original, *CARPETA_VIDEOS.glob(f'{original.stem}-*.mp4')]


def sincronizar_copia(camera_id: int) -> bool:
    """Deja la cámara analizando la copia del tamaño que corresponde a este equipo (o al elegido).
    Devuelve True si cambió de archivo. Se llama al arrancar y al cambiar el tamaño de análisis."""
    from app.core.database import SessionLocal
    from app.modules.ai_vision import models
    with SessionLocal() as db:
        camera = db.get(models.Camera, camera_id)
        if camera is None or not camera.is_active or not camera.original_path:
            return False
        original = Path(camera.original_path)
        lado = lado_para(camera.analysis_side)
    if not original.is_file():
        logger.warning('Cámara %s: no se encuentra el video original %s', camera_id, original)
        return False
    copia = preparar_copia(original, lado)
    if copia is None:
        return False
    ruta = str(copia.resolve()).replace('\\', '/')
    with SessionLocal() as db:
        camera = db.get(models.Camera, camera_id)
        if camera is None or camera.stream_url == ruta:
            return False
        camera.stream_url = ruta
        db.commit()
    from app.modules.ai_vision.services import video_processor
    video_processor.release_camera(camera_id)  # se reabre con la copia nueva (la práctica la retoma)
    logger.info('Cámara %s: video de análisis a %s px (%s)', camera_id, lado, copia.name)
    return True


def sincronizar_copias_en_segundo_plano(camera_ids: list[int] | None = None) -> None:
    """Al arrancar (todas las cámaras con original) o al cambiar el tamaño (una): sin bloquear el servidor."""
    import threading

    def trabajo():
        from app.core.database import SessionLocal
        from app.modules.ai_vision import models
        ids = camera_ids
        if ids is None:
            with SessionLocal() as db:
                ids = [row.id for row in db.query(models.Camera.id).filter(
                    models.Camera.is_active.is_(True), models.Camera.original_path.isnot(None))]
        for camera_id in ids:
            try:
                sincronizar_copia(camera_id)
            except Exception:  # noqa: BLE001  una cámara con problemas no frena a las demás
                logger.exception('No se pudo preparar el video de la cámara %s', camera_id)

    threading.Thread(target=trabajo, daemon=True, name='videos-copias').start()


def video_info(path: Path) -> tuple[float, int, int] | None:
    capture = cv2.VideoCapture(str(path))
    try:
        if not capture.isOpened():
            return None
        return capture.get(cv2.CAP_PROP_FPS) or 0.0, int(capture.get(cv2.CAP_PROP_FRAME_WIDTH)), int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
    finally:
        capture.release()


def needs_optimization(path: Path) -> bool:
    info = video_info(path)
    if info is None:
        return False
    fps, width, height = info
    return fps > MAX_FPS + 0.5 or max(width, height) > max_side()


def optimize_video(source: Path, target: Path, max_lado: int | None = None) -> bool:
    """Escribe en `target` el video a <= 15 fps y <= max_lado px (por defecto max_side()). Devuelve False si no se pudo leer
    o escribir (el llamador conserva entonces el original)."""
    info = video_info(source)
    if info is None:
        return False
    fps, width, height = info
    if not 1 <= fps <= 240 or width <= 0 or height <= 0:
        return False
    step = max(1, round(fps / MAX_FPS))
    scale = min(1.0, (max_lado or max_side()) / max(width, height))
    size = (max(2, int(width * scale) // 2 * 2), max(2, int(height * scale) // 2 * 2))
    capture = cv2.VideoCapture(str(source))
    writer = cv2.VideoWriter(str(target), cv2.VideoWriter_fourcc(*'mp4v'), fps / step, size)
    written = 0
    try:
        if not writer.isOpened():
            return False
        index = 0
        # grab() avanza sin convertir la imagen; solo se convierten los frames que se guardan.
        while capture.grab():
            if index % step == 0:
                ok, frame = capture.retrieve()
                if ok:
                    writer.write(frame if scale == 1.0 else cv2.resize(frame, size, interpolation=cv2.INTER_AREA))
                    written += 1
            index += 1
    finally:
        capture.release()
        writer.release()
    if written == 0:
        target.unlink(missing_ok=True)
        return False
    logger.info('Video optimizado: %s (%.0f fps %dx%d) -> %.0f fps %dx%d, %d frames',
                source.name, fps, width, height, fps / step, size[0], size[1], written)
    return True
