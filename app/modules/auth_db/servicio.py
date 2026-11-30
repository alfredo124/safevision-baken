"""Usuarios: contraseñas, roles (el rol del encargado sale del tipo de su laboratorio), cómo se
devuelve un usuario y los datos de inicio de sesión."""

from datetime import datetime, timezone

import bcrypt
from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.security import create_access_token
from app.modules.auth_db import models


ADMIN = models.UserRole.ADMINISTRADOR


# Rol de encargado según el tipo del laboratorio asignado.
ROLE_BY_LABORATORY = {'QUIMICA': models.UserRole.ENCARGADO_QUIMICA, 'FISICA': models.UserRole.ENCARGADO_FISICA}


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')


def is_active_filter():
    # Usuarios antiguos tienen is_active NULL: cuentan como activos (igual que al validar el token).
    return or_(models.User.is_active.is_(True), models.User.is_active.is_(None))


def active_admins(db: Session) -> int:
    return db.query(models.User).filter(models.User.role == ADMIN, is_active_filter()).count()


def user_response(db: Session, user: models.User) -> dict:
    """Datos del usuario con el nombre de su laboratorio y de su local."""
    from app.modules.reglas_lab.models import Campus, Workshop  # otro módulo: se importa al usarlo
    workshop = db.get(Workshop, user.workshop_id) if user.workshop_id else None
    campus = db.get(Campus, workshop.campus_id) if workshop and workshop.campus_id else None
    return {
        'id': user.id, 'username': user.username, 'full_name': user.full_name, 'dni': user.dni,
        'phone': user.phone, 'email': user.email, 'role': user.role, 'is_active': user.is_active is not False,
        'created_at': user.created_at,
        'workshop_id': workshop.id if workshop else None, 'workshop_name': workshop.name if workshop else None,
        'laboratory_type': workshop.laboratory_type if workshop else None,
        'campus_id': campus.id if campus else None, 'campus_name': campus.name if campus else None,
        'telegram_chat_id': user.telegram_chat_id,
    }


def resolve_role(db: Session, role: models.UserRole, workshop_id: int | None) -> tuple[models.UserRole, int | None]:
    """El administrador general no tiene laboratorio. Un encargado necesita uno, y su rol
    (Química o Física) sale del tipo de ese laboratorio."""
    if role == ADMIN:
        return ADMIN, None
    if workshop_id is None:
        raise HTTPException(status_code=400, detail='Asigna un laboratorio al encargado')
    from app.modules.reglas_lab.models import Workshop
    workshop = db.get(Workshop, workshop_id)
    if workshop is None or not workshop.is_active:
        raise HTTPException(status_code=400, detail='El laboratorio asignado no existe')
    return ROLE_BY_LABORATORY[workshop.laboratory_type], workshop.id


def login_payload(db: Session, user: models.User) -> dict:
    token = create_access_token(data={'sub': user.username, 'role': user.role.value})
    data = user_response(db, user)
    return {'access_token': token, 'token_type': 'bearer',
            'user': {'email': user.username, 'role': user.role.value, 'full_name': user.full_name,
                     'campus_name': data['campus_name'], 'workshop_name': data['workshop_name']}}


def naive_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)
