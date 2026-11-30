"""Rutas de locales (sedes de la universidad). Solo el administrador general crea y edita."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.bitacora import registrar
from app.core.database import get_db
from app.modules.auth_db.dependencies import get_current_user, require_admin
from app.modules.reglas_lab import models
from app.modules.reglas_lab.laboratorios import schemas

from .respuestas import campus_response


router = APIRouter()


@router.get('/campuses', response_model=list[schemas.CampusResponse])
def list_campuses(db: Session = Depends(get_db), _user=Depends(get_current_user)):
    return [campus_response(db, campus) for campus in db.query(models.Campus).order_by(models.Campus.name).all()]


@router.post('/campuses', response_model=schemas.CampusResponse, status_code=status.HTTP_201_CREATED)
def create_campus(payload: schemas.CampusCreate, db: Session = Depends(get_db), admin=Depends(require_admin)):
    campus = models.Campus(name=payload.name.strip(), city=payload.city, address=payload.address)
    db.add(campus)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail='Ya existe un local con ese nombre') from error
    db.refresh(campus)
    registrar(db, admin, 'CREAR_LOCAL', 'locales', campus.name)
    return campus_response(db, campus)


@router.patch('/campuses/{campus_id}', response_model=schemas.CampusResponse)
def update_campus(campus_id: int, payload: schemas.CampusUpdate, db: Session = Depends(get_db),
                  admin=Depends(require_admin)):
    campus = db.get(models.Campus, campus_id)
    if campus is None:
        raise HTTPException(status_code=404, detail='Local no encontrado')
    changes = payload.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(campus, field, value.strip() if isinstance(value, str) else value)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail='Ya existe un local con ese nombre') from error
    db.refresh(campus)
    registrar(db, admin, 'DESACTIVAR_LOCAL' if changes.get('is_active') is False else 'EDITAR_LOCAL', 'locales',
              f'{campus.name}: cambió {", ".join(changes) or "nada"}')
    return campus_response(db, campus)
