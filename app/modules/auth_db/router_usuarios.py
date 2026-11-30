"""Rutas de gestión de usuarios (solo el administrador general). Siempre queda al menos un
administrador activo."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.bitacora import registrar
from app.core.database import get_db
from app.modules.auth_db import models, schemas
from app.modules.auth_db.dependencies import require_admin

from .servicio import ADMIN, active_admins, hash_password, resolve_role, user_response


router = APIRouter(prefix='/modules/auth_db', tags=['auth_db'])


@router.get('/users', response_model=list[schemas.UserResponse])
def list_users(db: Session = Depends(get_db), _admin=Depends(require_admin)):
    users = db.query(models.User).order_by(models.User.role, models.User.full_name).all()
    return [user_response(db, user) for user in users]


@router.post('/users', response_model=schemas.UserResponse, status_code=status.HTTP_201_CREATED)
def create_user(user: schemas.UserCreate, db: Session = Depends(get_db), _admin=Depends(require_admin)):
    if db.query(models.User).filter(models.User.username == user.username).first():
        raise HTTPException(status_code=400, detail='Ese nombre de usuario ya está registrado')
    role, workshop_id = resolve_role(db, user.role, user.workshop_id)
    db_user = models.User(
        username=user.username, full_name=user.full_name.strip(), dni=user.dni, phone=user.phone,
        email=user.email, role=role, workshop_id=workshop_id, is_active=True, hashed_password=hash_password(user.password),
        telegram_chat_id=user.telegram_chat_id,
    )
    db.add(db_user)
    db.commit()
    db.refresh(db_user)
    data = user_response(db, db_user)
    registrar(db, _admin, 'CREAR_USUARIO', 'usuarios',
              f'{db_user.username} ({role.value}' + (f', {data["workshop_name"]})' if data['workshop_name'] else ')'))
    return data


@router.patch('/users/{username}', response_model=schemas.UserResponse)
def update_user(
    username: str,
    user_update: schemas.UserUpdate,
    db: Session = Depends(get_db),
    admin=Depends(require_admin),
):
    db_user = db.query(models.User).filter(models.User.username == username).first()
    if not db_user:
        raise HTTPException(status_code=404, detail='Usuario no encontrado')

    changes = user_update.model_dump(exclude_unset=True)
    password = changes.pop('password', None)
    if 'role' in changes or 'workshop_id' in changes:
        role, workshop_id = resolve_role(db, changes.pop('role', None) or db_user.role,
                                          changes.pop('workshop_id', db_user.workshop_id))
        changes.update(role=role, workshop_id=workshop_id)

    is_self = db_user.id == admin.id
    loses_admin = db_user.role == ADMIN and (changes.get('role', ADMIN) != ADMIN or changes.get('is_active') is False)
    if is_self and loses_admin:
        raise HTTPException(status_code=400, detail='No puedes quitarte el rol de administrador ni desactivarte')
    if loses_admin and db_user.is_active is not False and active_admins(db) <= 1:
        raise HTTPException(status_code=400, detail='Debe quedar al menos un administrador activo')

    # Qué cambió, para la bitácora (sin escribir la contraseña).
    changed = [field for field, value in changes.items() if getattr(db_user, field) != value]
    for field, value in changes.items():
        setattr(db_user, field, value)
    if password:
        db_user.hashed_password = hash_password(password)
        changed.append('contraseña')
    db.commit()
    db.refresh(db_user)
    if changed:
        action = 'DESACTIVAR_USUARIO' if changes.get('is_active') is False and 'is_active' in changed else 'EDITAR_USUARIO'
        registrar(db, admin, action, 'usuarios', f'{db_user.username}: cambió {", ".join(changed)}')
    return user_response(db, db_user)
