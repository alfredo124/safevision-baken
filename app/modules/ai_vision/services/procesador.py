"""VideoStreamProcessor: administra todas las cámaras abiertas del servidor. Une las tres partes
(modelos.py, captura.py y analisis.py); la instancia única es `video_processor`."""

import threading

from .ajustes import _analysis_slots_from_env, _image_size_from_env
from .analisis import AnalisisMixin
from .captura import CapturaMixin
from .estado import CameraStream
from .fuentes import open_capture
from .modelos import ModelosMixin


class VideoStreamProcessor(ModelosMixin, CapturaMixin, AnalisisMixin):
    """Administra todas las cámaras abiertas del servidor (una instancia: `video_processor`, al final).

    Lo usan las rutas de video y miniaturas (ai_vision/router_video.py y router_websockets.py) y la práctica
    (reglas_lab/practicas/monitoreo.py). En las pruebas se crea con fábricas falsas de captura y de
    detectores para no abrir cámaras ni cargar modelos.
    """

    def __init__(self, model_path='best.pt', image_size=None, jpeg_quality=75, confidence_floor=0.25,
                 pose_model_path='yolo11n-pose.pt', capture_factory=None, pipeline_factory=None):
        self.model_path = model_path
        self.pose_model_path = pose_model_path
        self.image_size = image_size or _image_size_from_env()
        self.jpeg_quality = jpeg_quality
        self.confidence_floor = confidence_floor
        self.streams: dict[int, CameraStream] = {}
        from app.modules.ai_vision.turnos import AnalysisTurns
        self.turns = AnalysisTurns(slots=_analysis_slots_from_env())  # turnos de análisis entre cámaras (turnos.py)
        self.lock = threading.RLock()
        self.inference_lock = threading.Lock()
        self._capture_factory = capture_factory or open_capture
        self._pipeline_factory = pipeline_factory
        self._equipment_detector = None
        self._model_lock = threading.Lock()
        # Preparación del análisis (modelos + medición del equipo): ~1 min en un PC lento. Se hace una vez,
        # en segundo plano al arrancar; quien llegue mientras tanto (p. ej. Iniciar práctica) espera a esa.
        self._prepare_lock = threading.Lock()
        self._preparacion = {'listo': False, 'etapa': None, 'desde': None, 'segundos': None, 'error': None}
        self._snapshot_leases: dict[int, list] = {}  # camera_id -> [token, último uso]
        self._lease_thread: threading.Thread | None = None


# Única instancia del servidor: todas las rutas y la práctica comparten las mismas cámaras abiertas.
video_processor = VideoStreamProcessor()
