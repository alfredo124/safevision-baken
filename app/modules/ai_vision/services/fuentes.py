"""Fuentes de video: resolver la ruta de un video subido y abrir la captura (webcam, RTSP, archivo o
estación del navegador)."""

from pathlib import Path

import cv2

from app.core.config import PROJECT_ROOT


def resolve_source(stream_url: str) -> str:
    """Ruta de video que funciona en cualquier PC: si la ruta guardada no existe (el proyecto
    está en otra carpeta), se busca el mismo archivo en videos/cameras o videos/ del proyecto."""
    if stream_url.isdigit() or '://' in stream_url or Path(stream_url).is_file():
        return stream_url
    name = Path(stream_url.replace('\\', '/')).name
    for folder in (PROJECT_ROOT / 'videos' / 'cameras', PROJECT_ROOT / 'videos'):
        candidate = folder / name
        if name and candidate.is_file():
            return str(candidate)
    return stream_url


def open_capture(stream_url: str):
    """Abre la fuente y devuelve (captura, es_archivo). Un número ("0") es una webcam local."""
    from app.modules.ai_vision.browser_ingest import is_browser_source, open_browser_capture
    if is_browser_source(stream_url):
        return open_browser_capture(stream_url)
    stream_url = resolve_source(stream_url)
    is_file = Path(stream_url).is_file()
    source = stream_url if is_file or not stream_url.isdigit() else int(stream_url)
    return cv2.VideoCapture(source), is_file
