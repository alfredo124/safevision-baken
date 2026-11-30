"""AnalisisMixin: análisis de las cámaras durante la práctica (hilo de análisis, motor de cumplimiento,
identidad y recuadros que la web dibuja sobre el video)."""

import logging
import time

from app.modules.reglas_lab.cumplimiento.motor import ComplianceConfig, ComplianceEngine, EquipmentRule

from .ajustes import MAX_SYNC_DELAY, analysis_confidence
from .estado import CameraStream, EventHandler, MonitorState

logger = logging.getLogger(__name__)


def _diagnostico_identidad(camera_id, gestor, identities, persons, frame) -> None:
    """Con el diagnóstico de rostros activo (tools/prueba_rostros.py): identidad de cada persona seguida y
    una medición de control de las ya identificadas. No cambia ninguna asignación."""
    from app.modules.ai_vision.rostros import diagnostico as diag

    if not diag.activo():
        return
    try:
        if diag.toca('cuadro', camera_id, None, 0.5):
            from app.core import config
            diag.registrar({'ev': 'cuadro', 'camara': camera_id, 'tracker': config.tracker_tipo(), 'personas': [
                {'track': p.track_id, 'caja': [round(float(v)) for v in p.box],
                 'persona': identities.por_track[p.track_id].persona_id if p.track_id in identities.por_track else None,
                 'metodo': identities.por_track[p.track_id].metodo if p.track_id in identities.por_track else None}
                for p in persons]})
        if getattr(getattr(gestor, 'config', None), 'verificar_segundos', 0) > 0:
            return  # la verificación periódica de la práctica ya mide a los identificados (y queda registrada)
        for person in persons:
            identidad = identities.por_track.get(person.track_id)
            if identidad is None or identidad.persona_id is None:
                continue
            if diag.toca('control', camera_id, person.track_id, 1.0):
                gestor.reconocer(frame, person.box, tipo='control')
    except Exception:  # noqa: BLE001  el diagnóstico nunca debe afectar a la práctica
        logger.exception('Falló el diagnóstico de rostros en la cámara %s.', camera_id)


class AnalisisMixin:
    """Análisis de cada cámara durante la práctica. Usa: streams, lock, inference_lock, turns y los
    métodos de ModelosMixin y CapturaMixin."""

    # --------------------------------------------------------------- monitoreo
    def start_monitoring(self, camera_id, stream_url, rules: list[EquipmentRule], on_event: EventHandler,
                         confidence_threshold=0.5, processing_fps=None, workshop_id=None,
                         config: ComplianceConfig | None = None, identity=None, on_identity_notice=None) -> bool:
        """Inicia el análisis continuo de una cámara. Devuelve False si ya estaba activo."""
        with self.lock:
            stream = self.streams.get(camera_id)
            if stream and stream.monitor and not stream.stop_event.is_set():
                return False
        monitor = MonitorState(ComplianceEngine(rules, config), self._new_pipeline(), on_event, workshop_id,
                               identity=identity, on_identity_notice=on_identity_notice)
        self.subscribe(camera_id, stream_url, confidence_threshold=confidence_threshold,
                       processing_fps=processing_fps, monitor=True)
        with self.lock:
            stream = self.streams[camera_id]
            with stream.condition:
                stream.monitor = monitor
        return True

    def update_monitoring_rules(self, camera_id, rules: list[EquipmentRule]) -> bool:
        """Cambia las reglas de una cámara en práctica sin cortar el video. Devuelve True si cambiaron.
        La verificación de cada persona empieza de nuevo con las reglas nuevas."""
        with self.lock:
            stream = self.streams.get(camera_id)
        if not stream or not stream.monitor:
            return False
        with stream.condition:
            monitor = stream.monitor
            current = monitor.engine.rules + monitor.engine.unsupported_rules
            key = lambda items: sorted(items, key=lambda rule: rule.equipment_id)
            if key(current) == key(list(rules)):
                return False
            monitor.engine = ComplianceEngine(rules, monitor.engine.config)
        return True

    def update_monitoring_identity(self, camera_id, identity, on_identity_notice=None) -> bool:
        """Cambia a quién reconoce la cámara (p. ej. se agregó un participante) sin cortar el video. Si ya
        reconocía, conserva el seguimiento de cada persona y solo cambia la lista de candidatas."""
        with self.lock:
            stream = self.streams.get(camera_id)
        if not stream or not stream.monitor:
            return False
        with stream.condition:
            monitor = stream.monitor
            if identity is None:
                monitor.identity = None
            elif monitor.identity is not None and hasattr(monitor.identity, 'reconocer'):
                monitor.identity.reconocer = identity.reconocer
                monitor.identity.nombres = dict(identity.nombres)
            else:
                monitor.identity = identity
                monitor.on_identity_notice = on_identity_notice
        return True

    def stop_monitoring(self, camera_id) -> bool:
        """Termina el análisis de la cámara; sigue abierta solo si alguien la está mirando."""
        with self.lock:
            stream = self.streams.get(camera_id)
            if not stream or not stream.monitor:
                return False
            with stream.condition:
                stream.monitor = None
            tokens = [t for t in tuple(stream.subscriptions) if t.startswith('monitor-')]
        self.turns.forget(camera_id)
        for token in tokens:
            self.unsubscribe(camera_id, token)
        return True

    def monitoring_status(self, camera_id) -> dict | None:
        """Estado del análisis de la cámara en la práctica (None si no hay práctica en ella)."""
        with self.lock:
            stream = self.streams.get(camera_id)
        if not stream or not stream.monitor:
            return None
        monitor = stream.monitor
        return {
            'camera_id': camera_id,
            'workshop_id': monitor.workshop_id,
            'running': not stream.stop_event.is_set(),
            'error': stream.error,
            'analyses': monitor.analyses,
            'events': monitor.events,
            'viewers': sum(not t.startswith('monitor-') for t in tuple(stream.subscriptions)),
            'started_at': monitor.started_at,
            'reconnecting': stream.reconnecting,
            # Para la barra de sincronización del frontend.
            'sync_delay': round(stream.sync_delay, 2),
            'analysis_rate': round(monitor.analyses / max(1.0, time.time() - monitor.started_at), 2),
            # Cada cuánto se analiza esta cámara (últimos 30 análisis), para ver el efecto de los turnos.
            'gap_median': round(sorted(monitor.gaps)[len(monitor.gaps) // 2], 2) if monitor.gaps else None,
            'gap_max': round(max(monitor.gaps), 2) if monitor.gaps else None,
            'focused': any(t.startswith('focus-') for t in tuple(stream.subscriptions)),
        }

    def _inference_loop(self, stream: CameraStream):
        """Hilo de análisis: durante la práctica, analiza el último frame como mucho
        `processing_fps` veces por segundo, esperando su turno entre cámaras (turnos.py).
        Si el análisis falla, la cámara se detiene y el error queda en `stream.error`."""
        last_frame_sequence = 0
        next_inference_at = 0.0
        interval = 1 / stream.processing_fps
        while not stream.stop_event.is_set():
            if stream.monitor is None:
                # Sin práctica iniciada no se analiza: no hay alertas fuera de la práctica.
                with stream.condition:
                    stream.sync_delay, stream.due_overlay = 0.0, None
                    stream.overlays.clear()
                stream.stop_event.wait(interval)
                continue
            with stream.condition:
                ready = stream.condition.wait_for(
                    lambda: stream.stop_event.is_set() or (
                        stream.frame_sequence > last_frame_sequence
                        and time.monotonic() >= next_inference_at
                    ),
                    timeout=max(0.01, next_inference_at - time.monotonic()),
                )
                if stream.stop_event.is_set():
                    return
                if not ready or stream.latest_frame is None:
                    continue
                focused = any(t.startswith('focus-') for t in tuple(stream.subscriptions))
            # Turno de análisis compartido entre cámaras (turnos.py): se espera fuera del lock de la cámara.
            if not self.turns.acquire(stream.camera_id, focused, stream.stop_event):
                continue
            try:
                with stream.condition:
                    # Siempre el último frame, tomado al recibir el turno: los intermedios se descartan.
                    frame = stream.latest_frame.copy() if stream.latest_frame is not None else None
                    frame_ts = stream.latest_frame_ts
                    last_frame_sequence = stream.frame_sequence
                    monitor = stream.monitor
                if monitor is None or frame is None:
                    continue
                now = time.monotonic()
                if monitor.last_analysis_at is not None:
                    monitor.gaps.append(now - monitor.last_analysis_at)
                monitor.last_analysis_at = now
                overlay = self._analyze_for_monitoring(stream, monitor, frame, frame_ts)
                latency = time.monotonic() - frame_ts
                with stream.condition:
                    stream.overlay = overlay
                    stream.overlays.append(overlay)
                    # Sube rápido si el análisis tarda más; baja despacio para no dar saltos.
                    target = min(MAX_SYNC_DELAY, latency + 0.15)
                    stream.sync_delay = target if target > stream.sync_delay else 0.95 * stream.sync_delay + 0.05 * target
                    stream.inference_count += 1
                    stream.processed_frame_sequence = last_frame_sequence
                    stream.condition.notify_all()
                next_inference_at = time.monotonic() + interval
            except Exception as error:
                logger.exception('Error ejecutando inferencia para cámara %s.', stream.camera_id)
                with stream.condition:
                    stream.error = str(error)
                    stream.stop_event.set()
                    stream.condition.notify_all()
                return
            finally:
                self.turns.release(stream.camera_id)

    def _analyze_for_monitoring(self, stream: CameraStream, monitor: MonitorState, frame,
                                frame_ts: float | None = None) -> dict:
        """Un análisis: detectores -> motor -> alertas a on_event -> mensaje para dibujar en la web."""
        frame_ts = frame_ts if frame_ts is not None else time.monotonic()
        # El EPP se detecta con el umbral con que se calibró el motor (min_equipment_confidence, 0.25),
        # no con el de la cámara (0.5 por defecto, pensado para los recuadros de la vista). Con 0.5 se
        # perdían el 20-35 % de las detecciones de EPP y el motor las contaba como "no lo lleva"
        # (medido el 2026-11-12 con los videos etiquetados del equipo).
        observation = monitor.pipeline.analyze(frame, frame_ts, analysis_confidence(monitor.engine.config))
        identities = None
        if monitor.identity is not None:
            # Quién es cada persona seguida (solo se reconoce a quien no tiene identidad, con límite).
            try:
                identities = monitor.identity.update(frame_ts, observation.persons, frame)
            except Exception:
                # Un fallo del reconocimiento no debe detener el análisis de EPP.
                logger.exception('Falló la identificación de personas en la cámara %s.', stream.camera_id)
            if identities is not None:
                _diagnostico_identidad(stream.camera_id, monitor.identity, identities, observation.persons, frame)
            if identities is not None and identities.avisos and monitor.on_identity_notice:
                for aviso in identities.avisos:
                    try:
                        monitor.on_identity_notice(stream.camera_id, aviso)
                    except Exception:
                        logger.exception('No se pudo publicar el aviso de identidad de la cámara %s.', stream.camera_id)
        result = monitor.engine.update(observation, identities.personas() if identities else None)
        monitor.analyses += 1
        monitor.last_result = result
        for event in result.events:
            monitor.events += 1
            identity = identities.por_track.get(event.track_id) if identities else None
            if identity is not None and identity.persona_id is not None:
                from dataclasses import replace
                event = replace(event, persona_id=identity.persona_id, persona_nombre=identity.nombre,
                                identidad_metodo=identity.metodo, similitud=identity.similitud)
            try:
                monitor.on_event(stream.camera_id, event, frame, observation)
            except Exception:
                # Un fallo al guardar no debe detener el análisis de la cámara.
                logger.exception('No se pudo registrar la incidencia de la cámara %s.', stream.camera_id)
        from app.modules.reglas_lab.cumplimiento.overlay import build_overlay_message
        message = build_overlay_message(
            stream.camera_id, monitor.analyses, time.time(), observation, result,
            monitor.engine.rules + monitor.engine.unsupported_rules,
            identities.por_track if identities else None,
        )
        message['frame_ts'] = frame_ts
        return message

    def latest_overlay(self, camera_id, live=False) -> dict | None:
        """Mensaje del motor que corresponde al frame que ven ahora los espectadores
        (el video va retrasado `sync_delay`). None si no hay práctica en curso."""
        with self.lock:
            stream = self.streams.get(camera_id)
        if not stream or not stream.monitor or stream.stop_event.is_set():
            return None
        with stream.condition:
            if live:
                return stream.overlay  # el más reciente, aunque el video vaya por delante
            limit = time.monotonic() - stream.sync_delay
            for overlay in stream.overlays:
                if overlay.get('frame_ts', 0) <= limit:
                    stream.due_overlay = overlay
            return stream.due_overlay
