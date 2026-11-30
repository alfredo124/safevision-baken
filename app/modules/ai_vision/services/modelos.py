"""ModelosMixin: modelos del análisis (pose + EPP), su preparación al encender el servidor y las opciones
de inferencia de cada cámara."""

import logging
import threading
import time

from .ajustes import max_processing_fps

logger = logging.getLogger(__name__)


class ModelosMixin:
    """Modelos del análisis (pose + EPP) y su preparación al encender el servidor, y opciones de
    inferencia por cámara. Usa: _pipeline_factory, _equipment_detector, _model_lock, _prepare_lock,
    _preparacion, model_path, pose_model_path, image_size, confidence_floor, turns."""

    # ------------------------------------------------------------------ modelos
    @property
    def equipment_detector(self):
        """best.pt, cargado al primer uso para no bloquear el arranque."""
        with self._model_lock:
            if self._equipment_detector is None:
                from app.modules.ai_vision.detectors import EquipmentDetector
                self._equipment_detector = EquipmentDetector(self.model_path)
            return self._equipment_detector

    def _crear_pipeline(self):
        from app.core import config
        from app.modules.ai_vision.detectors import DetectorPipeline, PersonTracker
        return DetectorPipeline(self.equipment_detector, PersonTracker(self.pose_model_path), self.image_size,
                                person_imgsz=config.personas_imgsz())

    def preparar(self) -> None:
        """Carga los modelos y mide el equipo (una sola vez por proceso). Si otra llamada ya está preparando,
        espera a que termine en vez de repetir la medición."""
        if self._pipeline_factory or self._preparacion['listo']:
            return
        with self._prepare_lock:
            if self._preparacion['listo']:
                return
            from app.modules.ai_vision import performance
            inicio = time.monotonic()
            logger.warning('Preparando el análisis (modelos y medición del equipo)...')
            self._preparacion.update(desde=time.time(), error=None)
            try:
                self._preparacion['etapa'] = 'cargando el modelo de EPP'
                _ = self.equipment_detector
                self._preparacion['etapa'] = 'midiendo el equipo'
                performance.measure(self._crear_pipeline())  # ajusta el límite de análisis a este equipo
                self._preparacion['etapa'] = 'decidiendo cuántas cámaras se analizan a la vez'
                plan = performance.plan_analysis(self._crear_pipeline, prepare=self.equipment_detector.ensure_copies)
                self.equipment_detector.ensure_copies(plan['analysis_slots'])
                self.turns.set_slots(plan['analysis_slots'])
                self._preparacion['etapa'] = 'cargando el reconocimiento facial'
                try:
                    from app.modules.ai_vision import rostros
                    rostros.servicio_rostros.disponible()
                except Exception:  # noqa: BLE001  sin rostros, el control de EPP sigue igual
                    logger.exception('No se pudieron cargar los modelos de rostro.')
            except Exception as error:
                self._preparacion.update(etapa=None, error=str(error)[:200])
                raise
            self._preparacion.update(listo=True, etapa=None, segundos=round(time.monotonic() - inicio, 1))
            # Como advertencia para que se vea en la ventana del servidor (el log no muestra INFO).
            logger.warning('Análisis listo en %.1f s: Iniciar práctica ya responde al instante.', self._preparacion['segundos'])

    def preparar_en_segundo_plano(self) -> None:
        """Al arrancar el servidor: así Iniciar práctica responde al instante."""
        def trabajo():
            try:
                self.preparar()
            except Exception:  # noqa: BLE001  se reintenta al iniciar la primera práctica
                logger.exception('No se pudo preparar el análisis al arrancar.')
        threading.Thread(target=trabajo, daemon=True, name='preparar-analisis').start()

    def estado_preparacion(self) -> dict:
        datos = dict(self._preparacion)
        if not datos['listo'] and datos['desde']:
            datos['transcurridos'] = round(time.time() - datos['desde'])
        return datos

    def _new_pipeline(self):
        """Detectores (pose + EPP) para una cámara en práctica. La primera vez prepara el análisis (preparar)."""
        if self._pipeline_factory:
            return self._pipeline_factory()
        self.preparar()
        return self._crear_pipeline()

    def predict_options(self, confidence_threshold):
        """Argumentos de YOLO para una cámara.

        El umbral configurado en la cámara se respeta tal cual; confidence_floor
        solo se usa si la cámara no tiene un umbral válido.
        """
        return {
            'conf': self.effective_confidence(confidence_threshold),
            'imgsz': self.image_size,
            'max_det': 300,
            'verbose': False,
        }

    def effective_confidence(self, confidence_threshold) -> float:
        if confidence_threshold is None or not 0 < confidence_threshold <= 1:
            confidence_threshold = self.confidence_floor
        return float(confidence_threshold)

    @staticmethod
    def effective_fps(processing_fps) -> float:
        """Análisis por segundo de la cámara, limitado al máximo del equipo (mínimo 0.5)."""
        try:
            value = float(processing_fps)
        except (TypeError, ValueError):
            value = max_processing_fps()
        return min(max_processing_fps(), max(0.5, value))
