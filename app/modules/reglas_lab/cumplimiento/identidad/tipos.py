"""Tipos de la identidad: estados de una persona, métodos de identificación, avisos y resultado por cuadro."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Callable

from app.modules.reglas_lab.cumplimiento.motor import Box


class EstadoIdentidad(str, Enum):
    IDENTIFICADO = 'IDENTIFICADO'
    BUSCANDO = 'BUSCANDO'
    PERDIDO = 'PERDIDO'
    DESCONOCIDO = 'DESCONOCIDO'
METODO_ROSTRO = 'rostro'
METODO_POSICION = 'posicion'
METODO_PROBABLE = 'probable'


# reconocer(frame, caja de la persona) -> (persona_id, similitud) o None (sin rostro visible o sin coincidencia)
Reconocedor = Callable[[object, Box], 'tuple[int, float] | None']


@dataclass(frozen=True)
class Identidad:
    """Identidad de un track en este cuadro (lo que se dibuja y lo que lleva la alerta)."""
    track_id: int
    estado: EstadoIdentidad
    persona_id: int | None = None
    nombre: str | None = None
    metodo: str | None = None
    similitud: float | None = None


@dataclass(frozen=True)
class AvisoIdentidad:
    """Aviso informativo para el encargado (no es una falta de EPP ni crea una incidencia)."""
    persona_id: int
    nombre: str
    tipo: str  # PERDIDO | RECUPERADO
    timestamp: float


@dataclass
class ResultadoIdentidad:
    por_track: dict[int, Identidad]
    avisos: list[AvisoIdentidad] = field(default_factory=list)

    def personas(self) -> dict[int, int]:
        """{track_id: persona_id} de los tracks identificados (para el motor de cumplimiento)."""
        return {t: i.persona_id for t, i in self.por_track.items() if i.persona_id is not None}
