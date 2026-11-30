"""Inicia y detiene el monitoreo continuo de un taller (una práctica activa).

El monitoreo no depende de que alguien mire el video: cada cámara asignada al taller
se analiza con su propio ComplianceEngine y cada ViolationEvent crea una incidencia
PENDIENTE con su captura enmascarada.
"""
from __future__ import annotations

import logging
import threading

from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.modules.ai_vision.capture import save_incident_capture
from app.modules.ai_vision.models import Camera
from app.modules.ai_vision.services import video_processor as default_processor
from app.modules.reglas_lab import models
from app.modules.reglas_lab.incidencias.servicio import create_system_incident, rules_for_camera

logger = logging.getLogger(__name__)

# Talleres con la práctica en curso. Se guarda aparte de las cámaras: una práctica puede iniciarse
# sin cámaras y recibirlas después. Vive en memoria, igual que el análisis (se pierde al reiniciar).
_active_workshops: set[int] = set()
_active_lock = threading.Lock()


def is_active(workshop_id: int) -> bool:
    with _active_lock:
        return workshop_id in _active_workshops


def _event_handler(workshop_id: int, session_factory=SessionLocal, capture_writer=save_incident_capture):
    def handle(camera_id, event, frame, observation):
        def save_capture(code: str):
            return capture_writer(frame, observation.persons, code, highlight_box=event.person_box)

        with session_factory() as db:
            incident = create_system_incident(db, camera_id, workshop_id, event, observation.frame_size, save_capture)
            logger.info('Incidencia %s creada (cámara %s, %s).', incident.code, camera_id, event.equipment_id)
    return handle


def identity_for(db: Session, workshop_id: int, camera_id: int | None = None):
    """Gestor de identidad para una cámara del laboratorio, o None si no hay a quién reconocer.

    Candidatas: personas activas, con consentimiento y con muestras, del laboratorio o sin laboratorio
    (registradas por el administrador para todos). Se cargan al iniciar la práctica.
    """
    from app.core import config
    from app.modules.ai_vision import rostros
    from app.modules.reglas_lab.cumplimiento.identidad import ConfigIdentidad, GestorIdentidad

    from app.modules.reglas_lab.practicas.participantes import candidatos_identidad, ids_del_laboratorio
    query = (
        db.query(models.Persona.id, models.Persona.nombres, models.PersonaRostro.embedding,
                 models.PersonaRostro.escalas)
        .join(models.PersonaRostro, models.PersonaRostro.persona_id == models.Persona.id)
        .filter(models.Persona.is_active.is_(True), models.Persona.consentimiento.is_(True))
    )
    participantes = candidatos_identidad(db, workshop_id)
    if participantes is not None:
        # Solo quienes participan en la práctica: más preciso y no confunde con alguien que no está.
        query = query.filter(models.Persona.id.in_(participantes))
    else:
        del_lab = ids_del_laboratorio(db, workshop_id)
        query = query.filter(models.Persona.id.in_(del_lab or {-1}) | models.Persona.workshop_id.is_(None))
    filas = query.all()
    if not filas or not rostros.servicio_rostros.disponible():
        return None
    candidatos = [(fila.id, rostros.huella_muestra(fila.embedding, fila.escalas)) for fila in filas]
    nombres = {fila.id: fila.nombres for fila in filas}
    return GestorIdentidad(rostros.crear_reconocedor(candidatos, camara=camera_id), nombres,
                           ConfigIdentidad(busqueda_segundos=config.rostro_busqueda_segundos(),
                                           confirmaciones=max(1, config.rostro_confirmaciones()),
                                           buffer_segundos=config.track_buffer_segundos(),
                                           verificar_segundos=config.rostro_verificar_segundos()))


def _identity_notice_handler(workshop_id: int):
    def handle(camera_id, aviso):
        from app.core import config
        from app.modules.reglas_lab.personas import avisos
        avisos.publicar(workshop_id, camera_id, aviso, config.rostro_busqueda_segundos())
        logger.info('Aviso de identidad (cámara %s): %s %s.', camera_id, aviso.nombre, aviso.tipo)
    return handle


def workshop_cameras(db: Session, workshop_id: int) -> list[Camera]:
    return (
        db.query(Camera)
        .join(models.WorkshopCamera, models.WorkshopCamera.camera_id == Camera.id)
        .filter(models.WorkshopCamera.workshop_id == workshop_id, Camera.is_active.is_(True),
                Camera.enabled.is_(True))
        .order_by(Camera.id)
        .all()
    )


def apagadas_del_taller(db: Session, workshop_id: int) -> list[Camera]:
    """Cámaras del taller apagadas por un usuario: no se analizan (se avisa al iniciar la práctica)."""
    return (
        db.query(Camera)
        .join(models.WorkshopCamera, models.WorkshopCamera.camera_id == Camera.id)
        .filter(models.WorkshopCamera.workshop_id == workshop_id, Camera.is_active.is_(True),
                Camera.enabled.is_(False))
        .order_by(Camera.id)
        .all()
    )


def start_workshop(db: Session, workshop_id: int, processor=None, session_factory=SessionLocal,
                   capture_writer=save_incident_capture) -> list[dict]:
    processor = processor or default_processor
    with _active_lock:
        _active_workshops.add(workshop_id)
    results = [{'camera_id': camera.id, 'started': False, 'apagada': True,
                'detail': f'{camera.name}: apagada, no se analiza (enciéndela para incluirla)'}
               for camera in apagadas_del_taller(db, workshop_id)]
    for camera in workshop_cameras(db, workshop_id):
        camera_rules = rules_for_camera(db, camera.id)
        detectable = [rule for rule in camera_rules.rules if rule.model_class] if camera_rules else []
        if not detectable:
            results.append({'camera_id': camera.id, 'started': False,
                            'detail': 'El taller no tiene EPP detectables configurados'})
            continue
        try:
            try:
                identity = identity_for(db, workshop_id, camera.id)
            except Exception:  # noqa: BLE001  sin reconocimiento facial, el control de EPP sigue igual
                logger.exception('No se pudo preparar el reconocimiento facial del laboratorio %s.', workshop_id)
                identity = None
            started = processor.start_monitoring(
                camera.id, camera.stream_url, list(camera_rules.rules),
                _event_handler(workshop_id, session_factory, capture_writer),
                confidence_threshold=camera.confidence_threshold,
                processing_fps=camera.processing_fps,
                workshop_id=workshop_id,
                **({'identity': identity, 'on_identity_notice': _identity_notice_handler(workshop_id)} if identity else {}),
            )
        except RuntimeError as error:
            camera.status = 'offline'
            results.append({'camera_id': camera.id, 'started': False, 'detail': str(error)})
            continue
        camera.status = 'online'
        results.append({'camera_id': camera.id, 'started': True,
                        'detail': 'Monitoreo iniciado' if started else 'Ya estaba en monitoreo'})
    db.commit()
    return results


def stop_workshop(db: Session, workshop_id: int, processor=None) -> list[dict]:
    processor = processor or default_processor
    with _active_lock:
        _active_workshops.discard(workshop_id)
    results = []
    for camera in workshop_cameras(db, workshop_id):
        stopped = processor.stop_monitoring(camera.id)
        results.append({'camera_id': camera.id, 'stopped': stopped})
    return results


def sync_workshop(db: Session, workshop_id: int, previous_camera_ids: set[int], processor=None,
                  session_factory=SessionLocal, capture_writer=save_incident_capture) -> list[dict]:
    """Tras guardar la configuración del taller con la práctica en curso: las cámaras nuevas empiezan a
    analizarse, las quitadas dejan de hacerlo y las que siguen usan las reglas nuevas."""
    if not is_active(workshop_id):
        return []
    processor = processor or default_processor
    current = {camera.id for camera in workshop_cameras(db, workshop_id)}
    results = []
    for camera_id in sorted(previous_camera_ids - current):
        results.append({'camera_id': camera_id, 'stopped': processor.stop_monitoring(camera_id),
                        'detail': 'Quitada del taller: deja de analizarse'})
    for camera_id in sorted(current & previous_camera_ids):
        camera_rules = rules_for_camera(db, camera_id)
        if camera_rules and processor.update_monitoring_rules(camera_id, list(camera_rules.rules)):
            results.append({'camera_id': camera_id, 'detail': 'Reglas actualizadas'})
    # Las nuevas (y las que no estuvieran corriendo) se inician; las que ya corren no se tocan.
    results += [item for item in start_workshop(db, workshop_id, processor, session_factory, capture_writer)
                if item.get('detail') != 'Ya estaba en monitoreo' and not item.get('apagada')]
    return results


def refresh_identity(db: Session, workshop_id: int, processor=None) -> None:
    """Con la práctica en curso, al cambiar los participantes: cada cámara reconoce a la lista nueva sin
    cortar el video ni perder el seguimiento de las personas."""
    if not is_active(workshop_id):
        return
    processor = processor or default_processor
    if not hasattr(processor, 'update_monitoring_identity'):
        return
    for camera in workshop_cameras(db, workshop_id):
        try:
            identity = identity_for(db, workshop_id, camera.id)
        except Exception:  # noqa: BLE001  sin reconocimiento facial, el control de EPP sigue igual
            logger.exception('No se pudo actualizar el reconocimiento facial del laboratorio %s.', workshop_id)
            continue
        processor.update_monitoring_identity(camera.id, identity, _identity_notice_handler(workshop_id))


def workshop_status(db: Session, workshop_id: int, processor=None) -> list[dict]:
    processor = processor or default_processor
    return [
        processor.monitoring_status(camera.id) or {'camera_id': camera.id, 'running': False}
        for camera in workshop_cameras(db, workshop_id)
    ]
