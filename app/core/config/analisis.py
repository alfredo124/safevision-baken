"""Parámetros del análisis de video y de la práctica: tamaño del video, seguimiento de personas y
reanudación tras un reinicio."""

import os

from .entorno import env_float, env_int


def practica_reanudar_minutos() -> float:
    """Al arrancar el servidor, una práctica que seguía en curso se retoma si estuvo apagado como mucho
    estos minutos (un reinicio). Si fue más, se cierra como interrumpida. 0 = nunca retomar.
    SAFEVISION_REANUDAR_MIN."""
    return max(0.0, env_float('SAFEVISION_REANUDAR_MIN', 30.0))


def video_max_lado() -> int:
    """Lado máximo (px) con que se guardan los videos subidos como cámara: es la resolución que analiza el
    backend. 640 ahorraba CPU, pero los rostros quedaban de ~55 px a 1.5 m; con 1280, ~110 px (2026-11-29).
    SAFEVISION_VIDEO_MAX_LADO."""
    return max(320, env_int('SAFEVISION_VIDEO_MAX_LADO', 1280))


def vista_max_lado() -> int:
    """Lado máximo (px) de las imágenes que se envían al navegador para ver la cámara. El análisis usa la
    imagen completa; la vista va reducida para que la transmisión sea fluida. 0 = sin reducir.
    SAFEVISION_VISTA_MAX_LADO."""
    return max(0, env_int('SAFEVISION_VISTA_MAX_LADO', 640))


def personas_imgsz() -> int:
    """Tamaño de imagen con que YOLO busca personas (pose), aparte del EPP (SAFEVISION_IMGSZ, 480).
    Medido el 2026-11-29 con el video de la rutina (laboratorio con gente sentada al fondo): 480 -> 3.4
    personas por cuadro, 640 -> 4.6 (+35 %, sobre todo las del fondo) por ~170 ms más; 800/960 -> 5.3 a 2-3
    veces el costo. Múltiplo de 32. SAFEVISION_IMGSZ_PERSONAS."""
    valor = env_int('SAFEVISION_IMGSZ_PERSONAS', 640)
    return max(320, valor - valor % 32)


def tracker_tipo() -> str:
    """Seguimiento de personas: 'bytetrack' (posición y movimiento) o 'botsort' (además la apariencia, para
    no intercambiar a dos personas que se cruzan). Se aplica al iniciar la práctica. SAFEVISION_TRACKER.
    Por defecto botsort: en las pruebas del 2026-11-29 cambió menos de número a las personas (29 tracks en vez
    de 41 en el mismo video) y los nombres equivocados bajaron al 1.4 %."""
    valor = os.environ.get('SAFEVISION_TRACKER', 'botsort').strip().lower()
    return valor if valor in ('bytetrack', 'botsort') else 'botsort'


def track_buffer_segundos() -> float:
    """Segundos que ByteTrack conserva un track perdido antes de darle otro número (oclusión corta).
    ByteTrack lo cuenta en análisis, no en segundos: se convierte con la frecuencia de análisis.
    SAFEVISION_TRACK_BUFFER_S."""
    return env_float('SAFEVISION_TRACK_BUFFER_S', 10.0)
