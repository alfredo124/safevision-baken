"""Datos que llegan del navegador en las rutas de prácticas."""

from pydantic import BaseModel, Field


class Participantes(BaseModel):
    persona_ids: list[int] = Field(default_factory=list)


class Verificacion(BaseModel):
    """Verificación manual de una regla que la cámara no detecta."""
    equipment_id: str = Field(min_length=1, max_length=80)
    cumple: bool
    persona_id: int | None = None  # quién no cumple (solo con cumple=False)
    observacion: str | None = Field(default=None, max_length=300)
