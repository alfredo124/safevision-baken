"""Estado en memoria de cada cámara abierta (CameraStream) y de su práctica en curso (MonitorState)."""

import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable

from app.modules.reglas_lab.cumplimiento.motor import ComplianceEngine


# Callback de incidencias: (camera_id, evento, frame, observación) -> None
EventHandler = Callable[[int, object, object, object], None]


@dataclass
class MonitorState:
    """Análisis de una cámara durante la práctica. Existe solo mientras la práctica está en curso."""
    engine: ComplianceEngine  # motor de cumplimiento de esta cámara (con las reglas del laboratorio)
    pipeline: object  # DetectorPipeline o un sustituto en pruebas
    on_event: EventHandler  # recibe cada alerta nueva para guardarla
    workshop_id: int | None = None
    # Identidad por reconocimiento facial (cumplimiento/identidad/). None = sin personas registradas.
    identity: object | None = None
    on_identity_notice: object | None = None  # recibe los avisos PERDIDO/RECUPERADO
    started_at: float = field(default_factory=time.time)
    analyses: int = 0  # cuadros analizados
    events: int = 0  # alertas emitidas
    last_result: object | None = None
    last_analysis_at: float | None = None
    gaps: deque = field(default_factory=lambda: deque(maxlen=30))  # segundos entre análisis


@dataclass
class CameraStream:
    """Una cámara abierta: su fuente, sus dos hilos y lo último capturado y analizado.

    `condition` protege todos los campos que comparten los hilos y avisa a quien espera un frame
    nuevo. Los números *_sequence suben con cada frame/JPEG nuevo: quien pide el siguiente frame
    indica el último que vio y espera a que el número suba.
    """
    # --- Fuente ---
    camera_id: int
    stream_url: str
    capture: object  # cv2.VideoCapture o la captura de una estación del navegador
    is_file: bool  # un archivo se reproduce a su velocidad y vuelve a empezar al terminar
    source_fps: float
    draw_boxes: bool
    confidence_threshold: float
    processing_fps: float
    # --- Coordinación entre hilos ---
    condition: threading.Condition = field(default_factory=threading.Condition)
    stop_event: threading.Event = field(default_factory=threading.Event)  # al activarse, los hilos terminan
    # --- Último frame capturado (para el análisis) ---
    latest_frame: object | None = None
    latest_frame_ts: float = 0.0
    frame_sequence: int = 0
    processed_frame_sequence: int = 0
    # --- Video para los espectadores ---
    latest_jpeg: bytes | None = None  # con el retraso de sincronización
    jpeg_sequence: int = 0
    # --- Resultado del análisis (lo que se dibuja) ---
    overlay: dict | None = None  # último mensaje del motor (temporal, no se guarda)
    overlays: deque = field(default_factory=lambda: deque(maxlen=20))  # recientes, para elegir el sincronizado
    due_overlay: dict | None = None  # el que corresponde al frame que se está viendo
    sync_delay: float = 0.0  # segundos de retraso del video durante la práctica
    jpeg_buffer: deque = field(default_factory=deque)  # (ts, jpeg) solo en memoria
    live_jpeg: bytes | None = None  # sin retraso, para el modo "en vivo"
    reconnecting: bool = False
    live_sequence: int = 0
    # --- Quién la usa ---
    subscriptions: set = field(default_factory=set)  # identificadores (ver la cabecera del archivo)
    monitor: MonitorState | None = None  # None = sin práctica: no se analiza
    error: str | None = None
    inference_count: int = 0
    capture_thread: threading.Thread | None = None
    inference_thread: threading.Thread | None = None

    @property
    def subscribers(self) -> int:
        return len(self.subscriptions)
