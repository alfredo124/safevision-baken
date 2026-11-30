"""Rutas de usuarios y sesión (/modules/auth_db): une los routers de cada parte.

    router_sesion.py    configuración inicial, inicio de sesión y usuario actual
    router_usuarios.py  gestión de usuarios
    router_bitacora.py  bitácora de acciones
    servicio.py         contraseñas, roles y respuestas
"""
from fastapi import APIRouter

from app.modules.auth_db.router_bitacora import router as bitacora
from app.modules.auth_db.router_sesion import router as sesion
from app.modules.auth_db.router_usuarios import router as usuarios

router = APIRouter()
router.include_router(sesion)
router.include_router(usuarios)
router.include_router(bitacora)
