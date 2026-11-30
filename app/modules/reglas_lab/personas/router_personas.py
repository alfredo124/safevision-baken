"""Rutas de personas: listado, búsqueda, alta, edición, baja y laboratorios de cada persona.

Permisos (app/core/permisos.py): el administrador gestiona todas las personas; el encargado solo las
de su laboratorio (las que crea quedan en su laboratorio). Las personas sin laboratorio son solo del
administrador."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.bitacora import registrar
from app.core.database import get_db
from app.core.permisos import allowed_workshop_ids, can_access_workshop, is_admin
from app.modules.auth_db.dependencies import get_current_user
from app.modules.reglas_lab import models

from .muestras import borrar_huellas
from .schemas import PersonaIn
from .servicio import (
    guardar_cambios, laboratorio_destino, muestras_por_persona, nombres_laboratorios, normalizar_codigo,
    persona_para, persona_response,
)


router = APIRouter(prefix='/personas', tags=['personas'])


@router.get('')
def listar_personas(workshop_id: int | None = None, incluir_inactivas: bool = False,
                    db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Personas de los laboratorios del usuario (o del indicado): las que participan en ellos, se hayan
    registrado ahí o en otro laboratorio."""
    from app.modules.reglas_lab.practicas.participantes import laboratorios_de
    query = db.query(models.Persona)
    allowed = allowed_workshop_ids(current_user)
    labs = allowed if workshop_id is None else ({workshop_id} if allowed is None or workshop_id in allowed else set())
    if labs is not None:
        miembros = db.query(models.PersonaLaboratorio.persona_id).filter(
            models.PersonaLaboratorio.workshop_id.in_(labs or {-1}))
        query = query.filter(models.Persona.id.in_(miembros))
    if not incluir_inactivas:
        query = query.filter(models.Persona.is_active.is_(True))
    personas = query.order_by(models.Persona.nombres).all()
    muestras = muestras_por_persona(db, [p.id for p in personas])
    workshops = nombres_laboratorios(db)
    membresias = laboratorios_de(db, [p.id for p in personas])
    return [persona_response(p, muestras.get(p.id, 0), workshops, membresias.get(p.id)) for p in personas]


@router.get('/buscar')
def buscar_personas(q: str = '', db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Busca entre todas las personas registradas (activas) por nombre o código, para agregarla a un
    laboratorio sin registrarla otra vez. Devuelve solo lo necesario para reconocerla."""
    from app.modules.reglas_lab.comun import ensure_can_manage
    from app.modules.reglas_lab.laboratorios.protocolo import normalizar
    from app.modules.reglas_lab.practicas.participantes import laboratorios_de
    ensure_can_manage(current_user)
    texto = normalizar(q)
    if len(texto) < 2:
        return []
    personas = [p for p in db.query(models.Persona).filter(models.Persona.is_active.is_(True))
                .order_by(models.Persona.nombres)
                if texto in normalizar(p.nombres) or texto in normalizar(p.codigo or '')][:20]
    workshops = nombres_laboratorios(db)
    muestras = muestras_por_persona(db, [p.id for p in personas])
    membresias = laboratorios_de(db, [p.id for p in personas])
    return [{'id': p.id, 'nombres': p.nombres, 'codigo': p.codigo, 'tipo': p.tipo,
             'muestras': muestras.get(p.id, 0), 'consentimiento': p.consentimiento,
             'laboratorios': [{'id': wid, 'name': workshops.get(wid)} for wid in membresias.get(p.id, [])]}
            for p in personas]


@router.post('/{persona_id}/laboratorios/{workshop_id}')
def agregar_a_laboratorio(persona_id: int, workshop_id: int, db: Session = Depends(get_db),
                          current_user=Depends(get_current_user)):
    """Agrega a una persona ya registrada a un laboratorio (para listarla en sus prácticas)."""
    from app.modules.reglas_lab.comun import ensure_can_manage
    from app.modules.reglas_lab.practicas.participantes import agregar_al_laboratorio
    ensure_can_manage(current_user)
    persona = db.get(models.Persona, persona_id)
    workshop = db.get(models.Workshop, workshop_id)
    if persona is None or not persona.is_active or workshop is None:
        raise HTTPException(status_code=404, detail='Persona o laboratorio no encontrado')
    if not can_access_workshop(current_user, workshop_id):
        raise HTTPException(status_code=403, detail='No tienes acceso a este laboratorio')
    nombre_usuario = getattr(current_user, 'full_name', None) or current_user.username
    if agregar_al_laboratorio(db, persona, workshop_id, nombre_usuario):
        db.commit()
        registrar(db, current_user, 'AGREGAR_PERSONA_LABORATORIO', 'personas', f'{persona.nombres} -> {workshop.name}')
    return {'ok': True}


@router.delete('/{persona_id}/laboratorios/{workshop_id}')
def quitar_de_laboratorio(persona_id: int, workshop_id: int, db: Session = Depends(get_db),
                          current_user=Depends(get_current_user)):
    """Quita a la persona de un laboratorio (no la elimina: sus prácticas pasadas se conservan). No se
    puede quitar del laboratorio donde se registró."""
    from app.modules.reglas_lab.comun import ensure_can_manage
    ensure_can_manage(current_user)
    persona = db.get(models.Persona, persona_id)
    if persona is None:
        raise HTTPException(status_code=404, detail='Persona no encontrada')
    if not can_access_workshop(current_user, workshop_id):
        raise HTTPException(status_code=403, detail='No tienes acceso a este laboratorio')
    if persona.workshop_id == workshop_id:
        raise HTTPException(status_code=409, detail='Es el laboratorio donde se registró: edítala o desactívala')
    borradas = (db.query(models.PersonaLaboratorio)
                .filter_by(persona_id=persona_id, workshop_id=workshop_id).delete(synchronize_session=False))
    db.commit()
    if borradas:
        workshop = db.get(models.Workshop, workshop_id)
        registrar(db, current_user, 'QUITAR_PERSONA_LABORATORIO', 'personas',
                  f'{persona.nombres} <- {workshop.name if workshop else workshop_id}')
    return {'ok': True}


@router.post('', status_code=201)
def crear_persona(datos: PersonaIn, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    persona = models.Persona(
        nombres=datos.nombres.strip(), codigo=normalizar_codigo(datos.codigo), tipo=datos.tipo,
        workshop_id=laboratorio_destino(db, current_user, datos.workshop_id),
        consentimiento=datos.consentimiento, is_active=datos.is_active,
    )
    if datos.consentimiento:
        persona.consentimiento_fecha = datetime.now(timezone.utc)
        persona.consentimiento_registrado_por = current_user.id
    db.add(persona)
    guardar_cambios(db)
    db.refresh(persona)
    if persona.workshop_id is not None:
        from app.modules.reglas_lab.practicas.participantes import agregar_al_laboratorio
        agregar_al_laboratorio(db, persona, persona.workshop_id, getattr(current_user, 'full_name', None))
        db.commit()
    registrar(db, current_user, 'CREAR_PERSONA', 'personas',
              f'Registró a {persona.nombres} ({persona.tipo}), consentimiento: {"sí" if persona.consentimiento else "no"}')
    return persona_response(persona, 0, nombres_laboratorios(db))


@router.put('/{persona_id}')
def editar_persona(persona_id: int, datos: PersonaIn, db: Session = Depends(get_db),
                   current_user=Depends(get_current_user)):
    persona = persona_para(db, persona_id, current_user)
    cambios = []
    if datos.consentimiento and not persona.consentimiento:
        persona.consentimiento_fecha = datetime.now(timezone.utc)
        persona.consentimiento_registrado_por = current_user.id
        cambios.append('dio su consentimiento')
    borrar = (not datos.consentimiento and persona.consentimiento) or (not datos.is_active and persona.is_active)
    if not datos.consentimiento and persona.consentimiento:
        cambios.append('retiró su consentimiento')
    if not datos.is_active and persona.is_active:
        cambios.append('desactivada')
    persona.nombres = datos.nombres.strip()
    persona.codigo = normalizar_codigo(datos.codigo)
    persona.tipo = datos.tipo
    persona.workshop_id = (laboratorio_destino(db, current_user, datos.workshop_id)
                           if is_admin(current_user) else persona.workshop_id)
    persona.consentimiento = datos.consentimiento
    persona.is_active = datos.is_active
    if borrar:
        borradas = borrar_huellas(db, persona.id)
        cambios.append(f'se borraron {borradas} huellas')
    if persona.workshop_id is not None:
        from app.modules.reglas_lab.practicas.participantes import agregar_al_laboratorio
        agregar_al_laboratorio(db, persona, persona.workshop_id, getattr(current_user, 'full_name', None))
    guardar_cambios(db)
    db.refresh(persona)
    registrar(db, current_user, 'EDITAR_PERSONA', 'personas',
              f'Editó a {persona.nombres}' + (f': {", ".join(cambios)}' if cambios else ''))
    return persona_response(persona, muestras_por_persona(db, [persona.id]).get(persona.id, 0), nombres_laboratorios(db))


@router.delete('/{persona_id}')
def eliminar_persona(persona_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    persona = persona_para(db, persona_id, current_user)
    nombre = persona.nombres
    borradas = borrar_huellas(db, persona.id)
    db.delete(persona)
    db.commit()
    registrar(db, current_user, 'ELIMINAR_PERSONA', 'personas', f'Eliminó a {nombre} y {borradas} huellas de rostro')
    return {'ok': True}
