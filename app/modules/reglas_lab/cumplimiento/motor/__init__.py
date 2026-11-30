"""Motor de cumplimiento de EPP.

Convierte detecciones por frame en estados por persona y en eventos de
infracción. No depende de YOLO, OpenCV, FastAPI ni de la base de datos, de modo
que se puede probar en segundos con detecciones grabadas o simuladas.

Principio clave: "no vi el EPP" no significa "no lleva el EPP". Un fallo aislado
del modelo o una zona del cuerpo no visible no deben generar una alerta.

Cómo leer este paquete (recorrido de un cuadro de video):

1. Entrada: FrameObservation con las personas (caja, puntos clave de pose, color del torso) y el
   EPP detectado (caja, clase, confianza) en ese cuadro. Lo arma ai_vision/detectors.py.
2. ComplianceEngine.update() decide, para cada persona y cada regla, una MUESTRA (Sample):
   PRESENT (lleva el EPP), ABSENT (la zona se ve y no lo lleva), PARTIAL (lo lleva mal puesto)
   o UNKNOWN (no se ve la zona: no cuenta ni a favor ni en contra).
     - Con pose (lo normal): _pose_samples() mira si el EPP está sobre la parte del cuerpo
       (muñecas para guantes, cara para lentes, torso para la bata).
     - Sin pose: _assign_equipment() reparte el EPP por zonas de la caja de la persona.
3. _advance() guarda la muestra en una VENTANA de tiempo (window_seconds) y calcula qué
   proporción de muestras verificadas tenía el EPP. Solo con suficientes muestras y tiempo
   verificado cambia el ESTADO: INCUMPLE si casi nunca lo tenía, CUMPLE si lo tenía a menudo;
   en medio conserva el estado anterior (histéresis, para no parpadear).
4. _maybe_emit() convierte un INCUMPLE nuevo en un ViolationEvent (la alerta), una sola vez por
   persona y EPP, y sin repetir la de la misma persona si el seguimiento le cambió el número.
5. Salida: ComplianceResult con el estado de cada persona/EPP (para dibujar en el video) y los
   eventos nuevos (que incidencias/servicio.py guarda como alertas).

Hay un motor por cámara: guarda la historia reciente de cada persona que aparece en ella.
"""
from .configuracion import ComplianceConfig
from .evaluador import ComplianceEngine
from .geometria import torso_for_color
from .grabaciones import observation_from_record
from .tipos import (
    DETAIL_COAT_OPEN, DETAIL_GOGGLES_OFF, Box, ComplianceResult, ComplianceState, EquipmentDetection, EquipmentRule,
    FrameObservation, Keypoint, PersonDetection, PersonEquipmentStatus, ViolationEvent,
)

__all__ = [
    'Box', 'ComplianceConfig', 'ComplianceEngine', 'ComplianceResult', 'ComplianceState', 'DETAIL_COAT_OPEN',
    'DETAIL_GOGGLES_OFF', 'EquipmentDetection', 'EquipmentRule', 'FrameObservation', 'Keypoint', 'PersonDetection',
    'PersonEquipmentStatus', 'ViolationEvent', 'observation_from_record', 'torso_for_color',
]
