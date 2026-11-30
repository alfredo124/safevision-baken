"""Parámetros ajustables del motor de cumplimiento (ventanas de tiempo, umbrales, distancias)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ComplianceConfig:
    """Umbrales del motor. Grupos:

    - Tiempo (window_seconds, min_verified_*, cooldown_seconds, track_ttl_seconds): cuánto hay que
      observar antes de decidir y cuánto se recuerda a una persona o una alerta.
    - Proporciones (violation_max_present_ratio, compliant_min_present_ratio): qué parte de las
      muestras con EPP cuenta como incumple o cumple.
    - Detección (min_person_confidence, min_equipment_confidence, min_person_height_px, edge_margin_px):
      qué detecciones se tienen en cuenta.
    - Pose (min_keypoint_confidence, *_distance): qué tan cerca debe estar el EPP de la muñeca o la cara.
    - Bata (coat_*, min_coat_torso_coverage): cobertura y color del torso para cerrada/abierta/ausente.
    - Mal puesto (misplaced_*, goggles_misplaced_max_distance): cuándo una falta es leve.

    Junto a cada valor está la fecha y la medición con que se calibró.
    """
    # --- Tiempo ---
    # Periodo provisional decidido con el usuario (2026-11-05): 10 s de ventana y 8 s
    # verificados, probado solo con videos editados de YouTube. Recalibrar con el
    # video propio de cámara fija.
    # 12 s desde el 2026-11-12 (antes 10): con 10 s de ventana y 8 s verificados, una cámara analizada
    # cada ~3-3.5 s (varias cámaras por turnos) nunca juntaba 8 s de muestras dentro de la ventana y no
    # alertaba nunca. Con 12 s, los videos etiquetados dan las mismas faltas de 2 análisis/s a uno cada 4.5 s.
    window_seconds: float = 12.0
    min_verified_seconds: float = 8.0
    # Con varias cámaras en CPU cada una se analiza ~0.3 veces/s: 3 muestras en la ventana
    # es lo que se consigue en 10 s. Más muestras impedirían alertar.
    min_verified_samples: int = 3
    # --- Proporciones: muestras con el EPP / muestras verificadas en la ventana ---
    violation_max_present_ratio: float = 0.1  # hasta 10 % con EPP -> INCUMPLE
    compliant_min_present_ratio: float = 0.5  # desde 50 % con EPP -> CUMPLE (entre ambos: sin cambio)
    # --- Detección ---
    min_person_confidence: float = 0.4
    min_equipment_confidence: float = 0.25
    min_person_height_px: float = 80.0  # personas más pequeñas (lejos) no se evalúan
    edge_margin_px: float = 2.0  # caja pegada al borde: la zona puede estar fuera del cuadro
    # --- Memoria ---
    track_ttl_seconds: float = 3.0  # una persona no vista en este tiempo se olvida
    cooldown_seconds: float = 60.0  # no repetir la alerta del mismo EPP para la misma persona
    same_person_iou: float = 0.3  # cajas que se solapan tanto se consideran la misma persona
    # Con pose. Distancias relativas a la altura de la persona. Calibrar con videos.
    min_keypoint_confidence: float = 0.5
    glove_max_wrist_distance: float = 0.08
    goggles_max_face_distance: float = 0.06
    # Bata cerrada (abotonada): confianza y cobertura del torso altas. Calibrado el
    # 2026-11-10 con los videos de cámara fija de los compañeros: cerrada 146/148
    # muestras; sin bata 6/115 y abierta 7/81 superan ambos umbrales.
    min_coat_torso_coverage: float = 0.8
    coat_closed_min_confidence: float = 0.7
    # Bata detectada que no cumple lo anterior = abierta, si cubre algo del torso.
    coat_open_min_coverage: float = 0.2
    # Lentes detectados cerca de la persona (hasta esta distancia de la cara, relativa a su
    # altura: frente, cabeza, cuello, mano) pero no sobre los ojos = lentes mal puestos.
    goggles_misplaced_max_distance: float = 0.45
    # Al confirmar la falta: si al menos esta proporción de las muestras sin el EPP bien puesto
    # lo vio mal puesto (bata abierta, lentes fuera de los ojos), la falta es leve; si no, es grave
    # (sin el EPP). Sin bata, ~53 % de los frames no detecta nada.
    # 0.5 desde el 2026-11-12 (antes 0.8): una bata vista abierta casi siempre, con un par de fallos
    # sueltos de detección, acababa como "falta bata" grave. En los videos etiquetados del equipo
    # 0.5 y 0.8 dan las mismas faltas y gravedades; en video de stock, 3 de 5 graves pasan a leves.
    misplaced_min_ratio: float = 0.5
    misplaced_severity: str = 'MEDIO'
    # Sin caderas visibles se evalúa la parte alta del torso (0 = desactivado). Calibrar.
    coat_upper_torso_ratio: float = 0.8
    # Color de la bata (con torso_light). Medido el 2026-11-12, proporción de torso claro p10-p90:
    # sin bata (polo oscuro) 0.00-0.04, bata abierta 0.48-0.85, bata cerrada 0.86-1.00 (videos del
    # equipo) y bata en video de stock 0.78-1.00. El modelo, en cambio, daba la misma confianza
    # (0.3-0.7) a un polo oscuro que a una bata de otra cámara: con el umbral de confianza las batas de
    # otras cámaras salían "abiertas" o "faltantes".
    # Menos torso claro que esto: la "bata" detectada es otra prenda y se ignora.
    coat_min_light: float = 0.3
    # Torso cubierto y al menos así de claro: bata puesta y cerrada, sin mirar la confianza del modelo.
    coat_closed_min_light: float = 0.8
    # Con pose, una persona solo se evalúa si se ve al menos un hombro. Medido el 2026-11-12: en los
    # videos de stock el 11-14 % de las "personas" eran manos o caras sueltas (primeros planos) que
    # generaban faltas de guantes y lentes; en los videos de cámara fija del equipo, 0 %.
    require_shoulder: bool = True

    def __post_init__(self) -> None:
        if not 0 <= self.violation_max_present_ratio < self.compliant_min_present_ratio <= 1:
            raise ValueError('Las proporciones de presencia no son coherentes')
        if not 0 < self.min_verified_seconds <= self.window_seconds:
            raise ValueError('min_verified_seconds debe estar dentro de window_seconds')
