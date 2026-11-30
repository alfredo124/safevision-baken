"""Personas de cada laboratorio y participantes de cada práctica.

- Una persona se registra una sola vez y después se agrega a otros laboratorios (lab_persona_laboratorios).
- Antes de iniciar la práctica se listan las personas que participan (lab_practica_participantes); se pueden
  agregar más con la práctica en curso. La relación se conserva aunque la persona cambie o se elimine.
- El reconocimiento facial busca solo entre los participantes de la práctica en curso. Sin lista (p. ej.
  un laboratorio sin personas registradas) usa las del laboratorio, como antes.
"""
from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.modules.reglas_lab import models


def ids_del_laboratorio(db: Session, workshop_id: int) -> set[int]:
    return {pid for (pid,) in db.query(models.PersonaLaboratorio.persona_id).filter_by(workshop_id=workshop_id)}


def laboratorios_de(db: Session, persona_ids: list[int]) -> dict[int, list[int]]:
    salida: dict[int, list[int]] = {pid: [] for pid in persona_ids}
    if persona_ids:
        for fila in (db.query(models.PersonaLaboratorio)
                     .filter(models.PersonaLaboratorio.persona_id.in_(persona_ids))
                     .order_by(models.PersonaLaboratorio.added_at)):
            salida[fila.persona_id].append(fila.workshop_id)
    return salida


def agregar_al_laboratorio(db: Session, persona: models.Persona, workshop_id: int, quien: str | None) -> bool:
    """Agrega la persona al laboratorio. No hace commit. False si ya estaba."""
    if db.query(models.PersonaLaboratorio).filter_by(persona_id=persona.id, workshop_id=workshop_id).first():
        return False
    db.add(models.PersonaLaboratorio(persona_id=persona.id, workshop_id=workshop_id, added_by_name=quien))
    return True


def participantes(db: Session, session_id: int) -> list[models.PracticeParticipant]:
    return (db.query(models.PracticeParticipant).filter_by(session_id=session_id)
            .order_by(models.PracticeParticipant.persona_nombre).all())


def agregar_participantes(db: Session, session: models.PracticeSession, persona_ids: list[int], quien: str | None,
                          al_iniciar: bool) -> list[models.PracticeParticipant]:
    """Agrega a la práctica las personas indicadas (activas y del laboratorio). No hace commit."""
    pedidos = list(dict.fromkeys(persona_ids))
    if not pedidos:
        return []
    del_lab = ids_del_laboratorio(db, session.workshop_id)
    personas = {p.id: p for p in db.query(models.Persona).filter(models.Persona.id.in_(pedidos),
                                                                  models.Persona.is_active.is_(True))}
    faltan = [pid for pid in pedidos if pid not in personas or pid not in del_lab]
    if faltan:
        raise HTTPException(status_code=400, detail='Una o más personas no están activas o no son de este '
                                                    'laboratorio: agrégalas primero al laboratorio en Personas')
    ya = {p.persona_id for p in participantes(db, session.id)}
    nuevos = [models.PracticeParticipant(session_id=session.id, persona_id=pid, persona_nombre=personas[pid].nombres,
                                         persona_codigo=personas[pid].codigo, persona_tipo=personas[pid].tipo,
                                         al_iniciar=al_iniciar, added_by_name=quien)
              for pid in pedidos if pid not in ya]
    db.add_all(nuevos)
    db.flush()
    return nuevos


def candidatos_identidad(db: Session, workshop_id: int) -> set[int] | None:
    """Personas que el reconocimiento puede identificar en el laboratorio: los participantes de la práctica
    en curso; si no se listó a nadie, None (las del laboratorio y las registradas sin laboratorio)."""
    from app.modules.reglas_lab.practicas.sesiones import open_session_for
    sesion = open_session_for(db, workshop_id)
    if sesion is None:
        return None
    ids = {p.persona_id for p in participantes(db, sesion.id)}
    return ids or None


def salida_participante(p: models.PracticeParticipant) -> dict:
    from app.modules.reglas_lab.comun import as_utc
    return {'persona_id': p.persona_id, 'nombres': p.persona_nombre, 'codigo': p.persona_codigo,
            'tipo': p.persona_tipo, 'al_iniciar': p.al_iniciar, 'agregado_en': as_utc(p.added_at),
            'agregado_por': p.added_by_name}
