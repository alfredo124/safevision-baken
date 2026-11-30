"""Permisos y respuestas de personas: a qué personas y laboratorios llega cada usuario, cómo se
devuelve una persona y cómo se guardan los cambios (código único)."""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import config
from app.core.permisos import assigned_workshop, can_access_workshop, is_admin
from app.modules.reglas_lab import models
from app.modules.reglas_lab.comun import as_utc


def muestras_por_persona(db: Session, persona_ids: list[int]) -> dict[int, int]:
    from sqlalchemy import func
    if not persona_ids:
        return {}
    rows = (db.query(models.PersonaRostro.persona_id, func.count(models.PersonaRostro.id))
            .filter(models.PersonaRostro.persona_id.in_(persona_ids))
            .group_by(models.PersonaRostro.persona_id).all())
    return dict(rows)


def persona_response(persona: models.Persona, muestras: int, workshops: dict[int, str],
            laboratorios: list[int] | None = None) -> dict:
    labs = laboratorios if laboratorios is not None else ([persona.workshop_id] if persona.workshop_id else [])
    return {
        'id': persona.id,
        # Laboratorios en los que participa (el de registro primero); se agrega a otros sin registrarla de nuevo.
        'laboratorios': [{'id': wid, 'name': workshops.get(wid)} for wid in labs],
        'nombres': persona.nombres,
        'codigo': persona.codigo,
        'tipo': persona.tipo,
        'workshop_id': persona.workshop_id,
        'workshop_name': workshops.get(persona.workshop_id) if persona.workshop_id else None,
        'consentimiento': persona.consentimiento,
        'consentimiento_fecha': as_utc(persona.consentimiento_fecha),
        'is_active': persona.is_active,
        'muestras': muestras,
        'muestras_requeridas': config.rostro_muestras(),
        'created_at': as_utc(persona.created_at),
    }


def nombres_laboratorios(db: Session) -> dict[int, str]:
    return {row.id: row.name for row in db.query(models.Workshop.id, models.Workshop.name).all()}


def persona_para(db: Session, persona_id: int, current_user) -> models.Persona:
    persona = db.get(models.Persona, persona_id)
    if persona is None:
        raise HTTPException(status_code=404, detail='Persona no encontrada')
    if not is_admin(current_user) and (persona.workshop_id is None
                                       or not can_access_workshop(current_user, persona.workshop_id)):
        raise HTTPException(status_code=403, detail='No tienes acceso a esta persona')
    return persona


def laboratorio_destino(db: Session, current_user, workshop_id: int | None) -> int | None:
    """Laboratorio de la persona: el encargado solo puede usar el suyo; el administrador, cualquiera."""
    if not is_admin(current_user):
        return assigned_workshop(db, current_user).id
    if workshop_id is not None and db.get(models.Workshop, workshop_id) is None:
        raise HTTPException(status_code=404, detail='Laboratorio no encontrado')
    return workshop_id


def normalizar_codigo(valor: str | None) -> str | None:
    valor = (valor or '').strip()
    return valor or None


def guardar_cambios(db: Session):
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail='Ya existe una persona con ese código') from error
