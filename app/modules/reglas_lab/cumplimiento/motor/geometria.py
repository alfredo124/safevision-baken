"""Geometría del motor: cajas, puntos clave de pose, distancias y cobertura entre cajas."""

from __future__ import annotations

from typing import Sequence

from .configuracion import ComplianceConfig
from .tipos import Box, HIP_KEYPOINTS, PersonDetection, SHOULDER_KEYPOINTS, SLOT_BODY, SLOT_HANDS, SLOT_HEAD


def iou(a: Box, b: Box) -> float:
    """Intersección sobre unión de dos cajas: 0 = no se tocan, 1 = idénticas."""
    width = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    intersection = width * height
    area_a = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    area_b = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    union = area_a + area_b - intersection
    return intersection / union if union > 0 else 0.0


def box_center(box: Box) -> tuple[float, float]:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def association_cost(item: Box, person: Box, slot: str) -> float | None:
    """Coste de asignar un EPP a una persona, o None si no es compatible (solo sin pose).

    Cada zona define una franja de la caja de la persona donde puede estar el EPP y un punto
    "ancla" (p. ej. la altura de los ojos para los lentes). El coste es la distancia del centro
    del EPP a ese ancla, relativa a la altura de la persona: menor coste = más probable que sea suyo.
    """
    px1, py1, px2, py2 = person
    width, height = px2 - px1, py2 - py1
    if width <= 0 or height <= 0:
        return None
    x, y = box_center(item)

    if slot in SLOT_HEAD:
        margin_x, y_min, y_max, anchor_y = 0.10 * width, py1 - 0.05 * height, py1 + 0.35 * height, py1 + 0.15 * height
    elif slot in SLOT_HANDS:
        # Los brazos extendidos pueden salir de la caja de la persona.
        margin_x, y_min, y_max, anchor_y = 0.30 * width, py1, py2 + 0.05 * height, py1 + 0.50 * height
    elif slot in SLOT_BODY:
        margin_x, y_min, y_max, anchor_y = 0.0, py1, py2, py1 + 0.45 * height
        item_area = max(0.0, item[2] - item[0]) * max(0.0, item[3] - item[1])
        overlap_w = max(0.0, min(item[2], px2) - max(item[0], px1))
        overlap_h = max(0.0, min(item[3], py2) - max(item[1], py1))
        if item_area <= 0 or (overlap_w * overlap_h) / item_area < 0.5:
            return None
    else:
        margin_x, y_min, y_max, anchor_y = 0.0, py1, py2, py1 + 0.50 * height

    if not (px1 - margin_x <= x <= px2 + margin_x and y_min <= y <= y_max):
        return None
    return (abs(x - (px1 + px2) / 2) + abs(y - anchor_y)) / height


def point_box_distance(point: tuple[float, float], box: Box) -> float:
    """Distancia del punto al rectángulo (0 si está dentro)."""
    dx = max(box[0] - point[0], 0.0, point[0] - box[2])
    dy = max(box[1] - point[1], 0.0, point[1] - box[3])
    return (dx * dx + dy * dy) ** 0.5


def visible_points(person: PersonDetection, indices: Sequence[int], min_conf: float) -> dict[int, tuple[float, float]]:
    """Puntos clave pedidos que el modelo de pose ve con confianza suficiente: {índice: (x, y)}."""
    keypoints = person.keypoints or ()
    return {
        index: (keypoints[index][0], keypoints[index][1])
        for index in indices
        if index < len(keypoints) and keypoints[index][2] >= min_conf
    }


def torso_box(person: PersonDetection, min_conf: float, upper_torso_ratio: float = 0.0) -> Box | None:
    """Rectángulo hombros-caderas (al menos un hombro y una cadera visibles).

    Si las caderas no se ven (persona sentada o tras una mesa) y upper_torso_ratio > 0,
    se usa la parte alta del torso: desde los hombros hacia abajo, una altura igual a
    upper_torso_ratio veces el ancho de hombros. Requiere ver los dos hombros.
    """
    shoulders = visible_points(person, SHOULDER_KEYPOINTS, min_conf)
    hips = visible_points(person, HIP_KEYPOINTS, min_conf)
    if shoulders and not hips and upper_torso_ratio > 0 and len(shoulders) == 2:
        (ax, ay), (bx, by) = shoulders.values()
        width = abs(ax - bx)
        if width < 1.0:
            return None
        top = min(ay, by)
        return (min(ax, bx), top, max(ax, bx), top + upper_torso_ratio * width)
    if not shoulders or not hips:
        return None
    points = list(shoulders.values()) + list(hips.values())
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    x1, x2 = min(xs), max(xs)
    if x2 - x1 < 1.0:  # persona de perfil: dar un ancho mínimo al torso
        half = 0.1 * (person.box[3] - person.box[1])
        x1, x2 = x1 - half, x2 + half
    return (x1, min(ys), x2, max(ys))


def torso_for_color(person: PersonDetection, config: 'ComplianceConfig | None' = None) -> Box | None:
    """Torso que el detector usa para medir el color de la ropa (el mismo que evalúa la bata)."""
    config = config or ComplianceConfig()
    return torso_box(person, config.min_keypoint_confidence, config.coat_upper_torso_ratio)


def box_coverage(inner: Box, outer: Box) -> float:
    """Proporción de `inner` cubierta por `outer`."""
    width = max(0.0, min(inner[2], outer[2]) - max(inner[0], outer[0]))
    height = max(0.0, min(inner[3], outer[3]) - max(inner[1], outer[1]))
    area = max(0.0, inner[2] - inner[0]) * max(0.0, inner[3] - inner[1])
    return width * height / area if area > 0 else 0.0
