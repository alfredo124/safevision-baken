"""Rutas de configuración inicial (primer administrador), inicio de sesión y usuario actual."""

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.bitacora import registrar
from app.core.database import get_db
from app.core.security import verify_password
from app.modules.auth_db import models, schemas
from app.modules.auth_db.dependencies import get_current_user

from .servicio import ADMIN, active_admins, hash_password, login_payload, user_response


router = APIRouter(prefix='/modules/auth_db', tags=['auth_db'])


@router.get('/setup', response_model=schemas.SetupStatus)
def setup_status(db: Session = Depends(get_db)):
    """Pública: la web muestra la pantalla de configuración inicial si todavía no hay administrador."""
    return {'needs_setup': active_admins(db) == 0}


@router.post('/setup', status_code=status.HTTP_201_CREATED)
def setup_first_admin(payload: schemas.SetupCreate, db: Session = Depends(get_db)):
    """Crea el administrador general la primera vez que se usa el sistema. Después queda cerrada:
    los demás usuarios los crea ese administrador."""
    if active_admins(db) > 0:
        raise HTTPException(status_code=409, detail='El sistema ya tiene un administrador. Inicia sesión.')
    if db.query(models.User).filter(models.User.username == payload.username).first():
        raise HTTPException(status_code=400, detail='Ese nombre de usuario ya está registrado')
    user = models.User(
        username=payload.username, full_name=payload.full_name.strip(), dni=payload.dni, phone=payload.phone,
        email=payload.email, role=ADMIN, is_active=True, hashed_password=hash_password(payload.password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    registrar(db, user, 'CREAR_ADMIN_INICIAL', 'usuarios', f'Administrador general inicial: {user.username}')
    return login_payload(db, user)


@router.post('/login')
async def login(request: Request, db: Session = Depends(get_db)):
    body = await request.json()
    username = body.get('username')
    password = body.get('password')

    user = db.query(models.User).filter(models.User.username == username).first()
    if not user or not verify_password(password, user.hashed_password):
        # Intentos fallidos: sirven para ver si alguien prueba contraseñas.
        registrar(db, None, 'INICIO_SESION_FALLIDO', 'usuarios', f'Usuario intentado: {str(username)[:80]}',
                  usuario_nombre=str(username)[:120] if username else None)
        raise HTTPException(status_code=401, detail='Credenciales incorrectas')
    if user.is_active is False:
        registrar(db, user, 'INICIO_SESION_FALLIDO', 'usuarios', 'Usuario desactivado')
        raise HTTPException(status_code=401, detail='Usuario desactivado. Consulta al administrador.')
    registrar(db, user, 'INICIAR_SESION', 'usuarios')
    return login_payload(db, user)


@router.get('/me', response_model=schemas.UserResponse)
def get_me(db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    return user_response(db, current_user)
