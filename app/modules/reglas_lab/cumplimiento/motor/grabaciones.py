"""Lee detecciones grabadas (JSON por línea) como FrameObservation, para reproducirlas y evaluar."""

from __future__ import annotations

from typing import Mapping

from .tipos import EquipmentDetection, FrameObservation, PersonDetection


def observation_from_record(record: Mapping) -> FrameObservation:
    """Crea una observación a partir de una línea JSON de tools/record_detections.py."""
    persons, equipment = [], []
    # Formato con pose: personas (con puntos clave) y EPP por separado.
    for detection in record.get('persons', []):
        if detection.get('track_id') is None:
            continue
        keypoints = detection.get('keypoints')
        persons.append(PersonDetection(
            int(detection['track_id']),
            tuple(float(value) for value in detection['box']),
            float(detection['conf']),
            keypoints=tuple(tuple(float(v) for v in kp) for kp in keypoints) if keypoints else None,
            torso_light=detection.get('torso_light'),
        ))
    for detection in record.get('equipment', []):
        if detection['name'] != 'person':
            equipment.append(EquipmentDetection(
                detection['name'], tuple(float(v) for v in detection['box']), float(detection['conf']),
            ))
    # Formato anterior: todas las detecciones de best.pt mezcladas.
    for detection in record.get('detections', []):
        box = tuple(float(value) for value in detection['box'])
        confidence = float(detection['conf'])
        if detection['name'] == 'person':
            if detection.get('track_id') is not None:
                persons.append(PersonDetection(int(detection['track_id']), box, confidence))
        else:
            equipment.append(EquipmentDetection(detection['name'], box, confidence))
    frame_size = record.get('frame_size')
    return FrameObservation(
        timestamp=float(record['timestamp']),
        persons=persons,
        equipment=equipment,
        frame_size=tuple(frame_size) if frame_size else None,
    )
