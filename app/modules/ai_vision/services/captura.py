"""CapturaMixin: abre cada cámara una sola vez y reparte el video a quienes lo miran (suscripciones,
hilo de captura, reconexión, miniaturas con reserva y publicación en JPEG)."""

import logging
import threading
import time
from uuid import uuid4

import cv2

from .ajustes import MAX_SYNC_DELAY
from .estado import CameraStream

logger = logging.getLogger(__name__)


# Reconexión de cámaras en vivo (webcam, RTSP): esperas crecientes hasta este total.
RECONNECT_MAX_SECONDS = 120.0
RECONNECT_MAX_WAIT = 10.0
RECONNECT_FIRST_WAIT = 1.0


# Miniaturas: la cámara se mantiene abierta mientras alguien pida imágenes sueltas.
SNAPSHOT_LEASE_SECONDS = 6.0


def vista_reducida(frame):
    """La imagen para ver en el navegador, como mucho config.vista_max_lado() px de lado."""
    from app.core import config
    limite = config.vista_max_lado()
    alto, ancho = frame.shape[:2]
    if not limite or max(alto, ancho) <= limite:
        return frame
    escala = limite / max(alto, ancho)
    return cv2.resize(frame, (max(2, int(ancho * escala)), max(2, int(alto * escala))), interpolation=cv2.INTER_AREA)


class CapturaMixin:
    """Abre cada cámara una sola vez y reparte el video a quienes lo miran. Usa: streams, lock,
    _capture_factory, _snapshot_leases, _lease_thread, jpeg_quality, turns."""

    # ------------------------------------------------------------ suscripciones
    def subscribe(self, camera_id, stream_url, draw_boxes=True, confidence_threshold=0.5, processing_fps=10,
                  monitor=False, focus=False) -> str:
        """Registra un espectador (o el monitoreo, con monitor=True) y devuelve su identificador.
        focus=True: la cámara se ve en grande (video continuo) y tiene prioridad en los turnos de análisis."""
        token = f'monitor-{uuid4().hex}' if monitor else f'focus-{uuid4().hex}' if focus else uuid4().hex
        with self.lock:
            stream = self.streams.get(camera_id)
            if stream and stream.stream_url == stream_url and not stream.stop_event.is_set():
                stream.subscriptions.add(token)
                return token

        # Abrir la fuente puede tardar segundos: se hace fuera del lock para no
        # congelar a los clientes de otras cámaras.
        capture, is_file = self._capture_factory(stream_url)
        if not capture.isOpened():
            capture.release()
            raise RuntimeError(f'No se pudo abrir la fuente de video: {stream_url}')
        capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        source_fps = capture.get(cv2.CAP_PROP_FPS)
        if not 1 <= source_fps <= 120:
            source_fps = 25.0

        with self.lock:
            current = self.streams.get(camera_id)
            if current and current.stream_url == stream_url and not current.stop_event.is_set():
                # Otro cliente la abrió mientras tanto: se reutiliza esa.
                capture.release()
                current.subscriptions.add(token)
                return token
            if current:
                self._stop_stream(current)
            stream = CameraStream(
                camera_id=camera_id,
                stream_url=stream_url,
                capture=capture,
                is_file=is_file,
                source_fps=source_fps,
                draw_boxes=draw_boxes,
                confidence_threshold=confidence_threshold,
                processing_fps=self.effective_fps(processing_fps),
                subscriptions={token},
            )
            stream.capture_thread = threading.Thread(
                target=self._capture_loop, args=(stream,), daemon=True, name=f'camera-capture-{camera_id}',
            )
            stream.inference_thread = threading.Thread(
                target=self._inference_loop, args=(stream,), daemon=True, name=f'camera-inference-{camera_id}',
            )
            self.streams[camera_id] = stream
            stream.capture_thread.start()
            stream.inference_thread.start()
        return token

    def unsubscribe(self, camera_id, token=None):
        """Da de baja una suscripción. Una baja de un stream anterior no afecta al actual."""
        with self.lock:
            stream = self.streams.get(camera_id)
            if not stream:
                return
            if token is None:
                # Compatibilidad: sin identificador se quita una suscripción de espectador.
                viewer_tokens = [t for t in tuple(stream.subscriptions) if not t.startswith('monitor-')]
                if not viewer_tokens:
                    return
                token = viewer_tokens[0]
            if token not in stream.subscriptions:
                return
            stream.subscriptions.discard(token)
            if stream.subscriptions:
                return
            self.streams.pop(camera_id, None)
            self._stop_stream(stream)

    def snapshot(self, camera_id, stream_url, live=False, timeout=3.0, **subscribe_options) -> bytes | None:
        """Última imagen JPEG de la cámara, para miniaturas consultadas ~6 veces por segundo.

        No deja una conexión abierta en el navegador: la cámara se mantiene abierta con una
        "reserva" que caduca a los SNAPSHOT_LEASE_SECONDS sin peticiones.
        """
        with self.lock:
            lease = self._snapshot_leases.get(camera_id)
            stream = self.streams.get(camera_id)
            valid = lease and stream and lease[0] in stream.subscriptions and not stream.stop_event.is_set()
            if valid:
                lease[1] = time.monotonic()
        if not valid:
            token = self.subscribe(camera_id, stream_url, **subscribe_options)
            with self.lock:
                self._snapshot_leases[camera_id] = [token, time.monotonic()]
            self._ensure_lease_reaper()
        with self.lock:
            stream = self.streams.get(camera_id)
        if not stream:
            return None
        with stream.condition:
            if live and stream.live_jpeg is None or not live and stream.latest_jpeg is None:
                stream.condition.wait_for(
                    lambda: (stream.live_jpeg if live else stream.latest_jpeg) is not None
                    or stream.stop_event.is_set(), timeout=timeout)
            return stream.live_jpeg if live else stream.latest_jpeg

    def full_frame(self, camera_id, stream_url, timeout=3.0, **subscribe_options):
        """Último cuadro completo de la cámara (el que analiza el backend), no la vista reducida del navegador.
        Para registrar o probar rostros desde una cámara del laboratorio, donde importa el detalle."""
        self.snapshot(camera_id, stream_url, live=True, timeout=timeout, **subscribe_options)  # abre la cámara
        with self.lock:
            stream = self.streams.get(camera_id)
        if not stream:
            return None
        with stream.condition:
            if stream.latest_frame is None:
                stream.condition.wait_for(lambda: stream.latest_frame is not None or stream.stop_event.is_set(),
                                          timeout=timeout)
            return None if stream.latest_frame is None else stream.latest_frame.copy()

    def _ensure_lease_reaper(self):
        """Arranca (si no corre) el hilo que libera las reservas de miniaturas caducadas."""
        with self.lock:
            if self._lease_thread and self._lease_thread.is_alive():
                return
            self._lease_thread = threading.Thread(target=self._reap_leases, daemon=True, name='snapshot-leases')
            self._lease_thread.start()

    def _reap_leases(self):
        """Cada segundo, da de baja las reservas sin uso; termina cuando no queda ninguna."""
        while True:
            time.sleep(1.0)
            now = time.monotonic()
            with self.lock:
                expired = [(camera_id, lease[0]) for camera_id, lease in self._snapshot_leases.items()
                           if now - lease[1] > SNAPSHOT_LEASE_SECONDS]
                for camera_id, _ in expired:
                    self._snapshot_leases.pop(camera_id, None)
                if not self._snapshot_leases and not expired:
                    self._lease_thread = None
                    return
            for camera_id, token in expired:
                self.unsubscribe(camera_id, token)

    def release_camera(self, camera_id):
        """Cierra la cámara aunque tenga suscripciones (p. ej. al eliminarla)."""
        with self.lock:
            stream = self.streams.pop(camera_id, None)
            if stream:
                self._stop_stream(stream)

    # ----------------------------------------------------------------- frames
    def get_frame(self, camera_id, after_sequence=0, timeout=5, live=False):
        """Siguiente JPEG. live=True: sin el retraso de sincronización (recuadros atrasados)."""
        with self.lock:
            stream = self.streams.get(camera_id)
        if not stream:
            return None, [], after_sequence

        def sequence():
            return stream.live_sequence if live else stream.jpeg_sequence

        with stream.condition:
            stream.condition.wait_for(
                lambda: sequence() > after_sequence or stream.error or stream.stop_event.is_set(),
                timeout=timeout,
            )
            if sequence() <= after_sequence:
                return None, [], after_sequence
            return (stream.live_jpeg if live else stream.latest_jpeg), [], sequence()

    def _capture_loop(self, stream: CameraStream):
        """Hilo de captura: lee frames, guarda el último y publica el JPEG si alguien mira.

        Un archivo se lee a su velocidad original (frame_interval) y vuelve a empezar al terminar;
        una cámara en vivo se lee tan rápido como entrega frames.
        """
        frame_interval = 1 / stream.source_fps if stream.is_file else 0
        next_frame_at = time.monotonic()
        try:
            while not stream.stop_event.is_set():
                success, frame = stream.capture.read()
                if not success:
                    if stream.is_file and not stream.stop_event.is_set():
                        stream.capture.set(cv2.CAP_PROP_POS_FRAMES, 0)
                        next_frame_at = time.monotonic()
                        continue
                    if self._reconnect(stream):
                        next_frame_at = time.monotonic()
                        continue
                    logger.warning('La captura de cámara %s terminó sin frames.', stream.camera_id)
                    with stream.condition:
                        stream.error = 'No se pudo leer un frame de la fuente.'
                        stream.condition.notify_all()
                    break

                captured_at = time.monotonic()
                with stream.condition:
                    stream.latest_frame = frame
                    stream.latest_frame_ts = captured_at
                    stream.frame_sequence += 1
                    # tuple(): copia atómica; otro hilo puede cambiar el conjunto mientras se recorre
                    # ("Set changed size during iteration" tumbó la captura de una cámara el 2026-11-11).
                    has_viewers = any(not t.startswith('monitor-') for t in tuple(stream.subscriptions))
                    delay = stream.sync_delay if stream.monitor else 0.0

                # Solo se comprime a JPEG si alguien está mirando. El video sale limpio:
                # los recuadros los dibuja el frontend con el mensaje del motor (Tarea 1C).
                if has_viewers:
                    # La vista va reducida (el análisis usa `frame` completo): transmisión fluida y los
                    # recuadros, en coordenadas del análisis, los escala el navegador.
                    encoded, buffer = cv2.imencode('.jpg', vista_reducida(frame), [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_quality])
                    if encoded:
                        self._publish_jpeg(stream, captured_at, buffer.tobytes(), delay)
                else:
                    with stream.condition:
                        stream.condition.notify_all()

                if frame_interval:
                    next_frame_at += frame_interval
                    delay = next_frame_at - time.monotonic()
                    if delay > 0:
                        stream.stop_event.wait(delay)
                    else:
                        next_frame_at = time.monotonic()
        except Exception as error:
            logger.exception('Error capturando cámara %s.', stream.camera_id)
            with stream.condition:
                stream.error = str(error)
                stream.condition.notify_all()
        finally:
            stream.capture.release()
            stream.stop_event.set()
            with stream.condition:
                stream.condition.notify_all()

    def _reconnect(self, stream: CameraStream) -> bool:
        """Reabre una cámara en vivo que dejó de dar imagen. Durante el corte no se analiza,
        así que no se generan faltas: el motor solo recibe frames reales."""
        with stream.condition:
            stream.reconnecting = True
            stream.condition.notify_all()
        logger.warning('Cámara %s sin señal: reconectando.', stream.camera_id)
        stream.capture.release()
        from app.modules.ai_vision.browser_ingest import is_browser_source
        browser = is_browser_source(stream.stream_url)
        started, wait = time.monotonic(), (0.5 if browser else RECONNECT_FIRST_WAIT)
        try:
            # Una estación del navegador puede volver en cualquier momento: se espera sin límite.
            while not stream.stop_event.is_set() and (browser or time.monotonic() - started < RECONNECT_MAX_SECONDS):
                if stream.stop_event.wait(wait):
                    return False
                wait = min(1.0 if browser else RECONNECT_MAX_WAIT, wait * 2)
                try:
                    capture, _ = self._capture_factory(stream.stream_url)
                except Exception:
                    continue
                opened = capture.slot.has_signal() if browser else capture.isOpened()
                if opened:
                    capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                    stream.capture = capture
                    logger.info('Cámara %s reconectada.', stream.camera_id)
                    return True
                capture.release()
            return False
        finally:
            with stream.condition:
                stream.reconnecting = False
                stream.condition.notify_all()

    @staticmethod
    def _publish_jpeg(stream: CameraStream, captured_at: float, jpeg: bytes, delay: float) -> None:
        """Publica el frame para los espectadores, retrasado `delay` s durante la práctica."""
        with stream.condition:
            stream.live_jpeg = jpeg
            stream.live_sequence += 1
            if delay <= 0:
                stream.jpeg_buffer.clear()
                ready = jpeg
            else:
                stream.jpeg_buffer.append((captured_at, jpeg))
                limit = time.monotonic() - delay
                ready = None
                while stream.jpeg_buffer and stream.jpeg_buffer[0][0] <= limit:
                    ready = stream.jpeg_buffer.popleft()[1]
                # Nunca acumular más de MAX_SYNC_DELAY de video en memoria.
                while stream.jpeg_buffer and captured_at - stream.jpeg_buffer[0][0] > MAX_SYNC_DELAY:
                    ready = stream.jpeg_buffer.popleft()[1]
            if ready is not None:
                stream.latest_jpeg = ready
                stream.jpeg_sequence += 1
            stream.condition.notify_all()

    def _stop_stream(self, stream: CameraStream):
        """Pide a los dos hilos que terminen; el de captura libera la fuente al salir."""
        stream.stop_event.set()
        with stream.condition:
            stream.condition.notify_all()
