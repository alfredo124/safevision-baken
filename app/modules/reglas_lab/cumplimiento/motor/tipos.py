"""Tipos del motor de cumplimiento: reglas, detecciones de un cuadro, estados, eventos y resultados,
y las constantes de zonas del cuerpo y puntos clave de pose."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Sequence


Box = tuple[float, float, float, float]  # x1, y1, x2, y2 en píxeles


# Zona del cuerpo donde va cada EPP (campo "slot" del catálogo). Decide qué parte se mira.
SLOT_HEAD = {'ojos', 'cabeza'}
SLOT_HANDS = {'manos'}
SLOT_BODY = {'cuerpo'}


# Puntos clave COCO de un modelo de pose (yolo11n-pose): (x, y, confianza).
Keypoint = tuple[float, float, float]
KP_NOSE, KP_LEFT_EYE, KP_RIGHT_EYE = 0, 1, 2
KP_LEFT_SHOULDER, KP_RIGHT_SHOULDER = 5, 6
KP_LEFT_WRIST, KP_RIGHT_WRIST = 9, 10
KP_LEFT_HIP, KP_RIGHT_HIP = 11, 12
FACE_KEYPOINTS = (KP_NOSE, KP_LEFT_EYE, KP_RIGHT_EYE)
WRIST_KEYPOINTS = (KP_LEFT_WRIST, KP_RIGHT_WRIST)
SHOULDER_KEYPOINTS = (KP_LEFT_SHOULDER, KP_RIGHT_SHOULDER)
HIP_KEYPOINTS = (KP_LEFT_HIP, KP_RIGHT_HIP)


class ComplianceState(str, Enum):
    """Estado de una persona respecto a un EPP. El valor (en español) es el que ve la web."""
    COMPLIANT = 'CUMPLE'
    VIOLATION = 'INCUMPLE'
    NOT_VERIFIABLE = 'NO_VERIFICABLE'
    # Solo para mostrar: el motor acumula evidencia de una falta que aún no confirma.
    AT_RISK = 'EN_RIESGO'


class Sample(Enum):
    """Lo observado en UN cuadro para una persona y un EPP (paso 2 del recorrido)."""
    PRESENT = 'present'
    ABSENT = 'absent'
    UNKNOWN = 'unknown'
    # EPP detectado pero mal puesto (bata abierta). Para el cumplimiento cuenta como
    # no presente; al confirmar la falta decide si es leve (mal puesto) o grave (ausente).
    PARTIAL = 'partial'


# Detalle de una falta cuando el EPP está, pero mal puesto (falta leve: se corrige en el momento).
DETAIL_COAT_OPEN = 'BATA_ABIERTA'
DETAIL_GOGGLES_OFF = 'LENTES_MAL_PUESTOS'  # lentes en la frente, el cuello o la mano, no en los ojos


@dataclass(frozen=True)
class EquipmentRule:
    """Regla de un taller. Equivale a SafetyEquipment + WorkshopEquipmentRule."""
    equipment_id: str
    slot: str
    model_class: str | None
    severity: str = 'MEDIO'
    rule_code: str | None = None


@dataclass(frozen=True)
class EquipmentDetection:
    """Un EPP visto por el modelo (best.pt) en el cuadro. `name` es la clase: gloves, goggles, lab_coat..."""
    name: str
    box: Box
    confidence: float


@dataclass(frozen=True)
class PersonDetection:
    """Una persona en el cuadro. `track_id` la sigue entre cuadros (lo asigna el seguimiento del detector)."""
    track_id: int
    box: Box
    confidence: float = 1.0
    # Zonas visibles según una fuente externa, por ejemplo un modelo de pose.
    # None significa que solo se usan las comprobaciones geométricas básicas.
    visible_slots: frozenset[str] | None = None
    # Puntos clave de pose. Si existen, la visibilidad y la asociación del EPP
    # se calculan con coordenadas reales del cuerpo en lugar de zonas de la caja.
    keypoints: tuple[Keypoint, ...] | None = None
    # Proporción de píxeles claros y poco saturados (blanco o gris claro) en el torso, calculada por el
    # detector con la imagen (detectors.torso_light). None = sin dato: se usa la confianza del modelo.
    torso_light: float | None = None


@dataclass(frozen=True)
class FrameObservation:
    """Todo lo detectado en un cuadro de una cámara: la entrada del motor."""
    timestamp: float  # segundos, monótono dentro de cada cámara
    persons: Sequence[PersonDetection]
    equipment: Sequence[EquipmentDetection]
    frame_size: tuple[int, int] | None = None  # ancho, alto


@dataclass(frozen=True)
class ViolationEvent:
    """Falta confirmada (la alerta). incidencias/servicio.py la guarda en la base."""
    track_id: int
    equipment_id: str
    model_class: str
    severity: str
    timestamp: float
    started_at: float
    person_box: Box
    present_ratio: float
    rule_code: str | None = None
    # None = el EPP falta; DETAIL_COAT_OPEN / DETAIL_GOGGLES_OFF = está, pero mal puesto.
    detail: str | None = None
    # Persona registrada reconocida (cumplimiento/identidad/); None = sin identificar. El método y la
    # similitud los añade el análisis (ai_vision/services/analisis.py), que conoce la identidad completa.
    persona_id: int | None = None
    persona_nombre: str | None = None
    identidad_metodo: str | None = None
    similitud: float | None = None


@dataclass(frozen=True)
class PersonEquipmentStatus:
    """Estado de una persona para un EPP en este cuadro: lo que la web dibuja sobre el video."""
    track_id: int
    equipment_id: str
    state: ComplianceState
    present_ratio: float | None
    progress: float = 0.0  # 0..1 hacia la confirmación de la falta (EN_RIESGO / INCUMPLE)
    # Solo con INCUMPLE: gravedad de la falta (puede ser menor que la de la regla) y detalle.
    severity: str | None = None
    detail: str | None = None


@dataclass(frozen=True)
class ComplianceResult:
    """Salida de update(): estados de todas las personas/EPP y las alertas nuevas de este cuadro."""
    timestamp: float
    statuses: tuple[PersonEquipmentStatus, ...]
    events: tuple[ViolationEvent, ...]
