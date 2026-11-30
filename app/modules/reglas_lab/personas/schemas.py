"""Datos que llegan del navegador al crear o editar una persona."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


TipoPersona = Literal['ESTUDIANTE', 'DOCENTE', 'VISITANTE']


class PersonaIn(BaseModel):
    nombres: str = Field(min_length=2, max_length=160)
    codigo: str | None = Field(default=None, max_length=40)
    tipo: TipoPersona = 'ESTUDIANTE'
    workshop_id: int | None = None
    consentimiento: bool = False
    is_active: bool = True
