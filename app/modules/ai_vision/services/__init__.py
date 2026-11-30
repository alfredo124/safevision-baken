"""Captura de video y análisis por cámara.

Una sola captura y un solo análisis por cámara, sin importar cuántos clientes miren.
El monitoreo (start_monitoring) es una suscripción del sistema: mantiene la cámara
abierta y analizando aunque nadie tenga abierta la página de Monitoreo.
Los frames solo viven en memoria; nunca se escriben en disco desde aquí.

Cómo funciona (una cámara = un CameraStream con dos hilos):

- Hilo de CAPTURA (captura.py, _capture_loop): lee frames de la fuente (webcam, RTSP, archivo o estación del
  navegador) lo más rápido que da la fuente, guarda el último en `latest_frame` y, si alguien mira,
  lo comprime a JPEG para el video. Si la fuente se corta, intenta reconectar (_reconnect).
- Hilo de ANÁLISIS (analisis.py, _inference_loop): solo trabaja durante una práctica (`monitor` no es None).
  Toma el último frame, lo pasa por los detectores (pose + EPP) y por el motor de cumplimiento,
  y guarda el resultado (`overlay`) que la web dibuja sobre el video. Las alertas nuevas se
  entregan a `on_event` (reglas_lab/practicas/monitoreo.py las guarda como incidencias).
  Varias cámaras comparten la CPU por turnos (turnos.py).

Suscripciones (quién mantiene abierta la cámara; cuando no queda ninguna, se cierra):
    "<uuid>"          espectador normal (miniatura o video)
    "focus-<uuid>"    cámara vista en grande: prioridad en los turnos de análisis
    "monitor-<uuid>"  la práctica en curso (el sistema, no una persona)
    reserva de miniatura: un espectador que caduca a los SNAPSHOT_LEASE_SECONDS sin pedir imágenes

Sincronización: el análisis tarda; para que los recuadros coincidan con lo que se ve, durante la
práctica el video se publica con un retraso (`sync_delay`) igual a lo que tarda el análisis, y
latest_overlay() devuelve el resultado que corresponde a ese frame retrasado. El modo "en vivo"
(live=True) muestra el video sin retraso, con los recuadros algo atrasados.

Archivos del paquete:
    procesador.py  VideoStreamProcessor (une las tres partes) y la instancia única `video_processor`
    modelos.py     ModelosMixin: modelos de pose y EPP, preparación al encender el servidor
    captura.py     CapturaMixin: suscripciones, hilo de captura, reconexión, miniaturas, JPEG
    analisis.py    AnalisisMixin: práctica en curso, hilo de análisis, recuadros
    estado.py      CameraStream y MonitorState (estado en memoria de cada cámara)
    fuentes.py     abrir la fuente de video y resolver rutas de videos subidos
    ajustes.py     variables de entorno (análisis por segundo, tamaño de imagen) y resumen de rendimiento
"""
from .ajustes import max_processing_fps, performance_summary
from .captura import vista_reducida
from .fuentes import PROJECT_ROOT, resolve_source
from .procesador import VideoStreamProcessor, video_processor

__all__ = ['PROJECT_ROOT', 'VideoStreamProcessor', 'max_processing_fps', 'performance_summary', 'resolve_source',
           'video_processor', 'vista_reducida']
