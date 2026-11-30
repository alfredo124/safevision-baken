"""Rutas del catálogo común de EPP (reglas reutilizables entre laboratorios, sin duplicados)."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.bitacora import registrar
from app.core.database import get_db
from app.modules.auth_db.dependencies import get_current_user, require_admin
from app.modules.reglas_lab import models
from app.modules.reglas_lab.comun import ensure_can_manage
from app.modules.reglas_lab.laboratorios import schemas


router = APIRouter()


def _sin_duplicados(db: Session, nombre: str, codigo: str, excepto: str | None = None) -> None:
    """Mismo nombre o código que otra regla del catálogo (sin importar tildes, mayúsculas ni espacios): 409."""
    from app.modules.reglas_lab.laboratorios.protocolo import normalizar
    nombre, codigo = normalizar(nombre), normalizar(codigo)
    for existente in db.query(models.SafetyEquipment).filter(models.SafetyEquipment.id != (excepto or '')):
        if normalizar(existente.name) == nombre or normalizar(existente.missing_code) == codigo:
            estado = '' if existente.is_active else ' (desactivada)'
            raise HTTPException(status_code=409, detail=f'Ya existe en el catálogo: {existente.name} '
                                                        f'({existente.missing_code}){estado}. Agrégala desde el buscador.')


@router.patch('/equipment/{equipment_id}', response_model=schemas.SafetyEquipmentResponse)
def update_equipment(equipment_id: str, payload: schemas.SafetyEquipmentUpdate, db: Session = Depends(get_db),
                     admin=Depends(require_admin)):
    """Corrige o desactiva una regla del catálogo. Lo ya registrado no cambia: las prácticas e incidencias
    guardan su propia copia. No se desactiva mientras algún laboratorio la exija."""
    equipment = db.get(models.SafetyEquipment, equipment_id)
    if equipment is None:
        raise HTTPException(status_code=404, detail='Regla no encontrada en el catálogo')
    cambios = payload.model_dump(exclude_unset=True)
    _sin_duplicados(db, cambios.get('name', equipment.name), cambios.get('missing_code', equipment.missing_code),
                    excepto=equipment.id)
    if cambios.get('is_active') is False and equipment.is_active:
        en_uso = (db.query(models.Workshop.name)
                  .join(models.WorkshopEquipmentRule, models.WorkshopEquipmentRule.workshop_id == models.Workshop.id)
                  .filter(models.WorkshopEquipmentRule.equipment_id == equipment.id, models.Workshop.is_active.is_(True))
                  .all())
        if en_uso:
            raise HTTPException(status_code=409, detail='La exigen estos laboratorios; quítala primero de: '
                                                        + ', '.join(nombre for (nombre,) in en_uso))
    for campo, valor in cambios.items():
        setattr(equipment, campo, valor.strip() if isinstance(valor, str) else valor)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail='El nombre o el código ya existe') from error
    db.refresh(equipment)
    accion = 'DESACTIVAR_EPP' if cambios.get('is_active') is False else 'EDITAR_EPP'
    registrar(db, admin, accion, 'laboratorios', f'{equipment.name} ({equipment.missing_code}): cambió '
              + (', '.join(cambios) or 'nada'))
    return equipment


@router.post('/equipment', response_model=schemas.SafetyEquipmentResponse, status_code=status.HTTP_201_CREATED)
def create_equipment(
    payload: schemas.SafetyEquipmentCreate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    # El catálogo es común a todos los laboratorios: lo amplían el administrador y los encargados, sin
    # duplicar reglas (mismo nombre o código, sin importar tildes, mayúsculas ni espacios).
    ensure_can_manage(current_user)
    _sin_duplicados(db, payload.name, payload.missing_code)
    equipment = models.SafetyEquipment(**payload.model_dump())
    db.add(equipment)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail='El identificador, nombre o código ya existe') from error
    db.refresh(equipment)
    registrar(db, current_user, 'CREAR_EPP', 'laboratorios',
              f'{equipment.name} ({equipment.missing_code}, {equipment.impact})')
    return equipment
