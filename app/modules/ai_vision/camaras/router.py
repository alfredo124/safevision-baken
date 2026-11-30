"""Rutas de cámaras (/modules/ai_vision/cameras): une los routers de cada parte.

    router_consulta.py listado de cámaras de cada usuario
    router_alta.py     registrar cámaras (URL, navegador, equipo local, video subido)
    router_gestion.py  apagar, encender, editar, reemplazar video y eliminar
    estado.py          estado de cada cámara (activa, apagada, desconectada) y acceso
    servicio.py        permisos, laboratorio, bitácora y respuestas
    videos.py          videos subidos
"""
from fastapi import APIRouter

from app.modules.ai_vision.camaras.router_alta import router as alta
from app.modules.ai_vision.camaras.router_consulta import router as consulta
from app.modules.ai_vision.camaras.router_gestion import router as gestion

router = APIRouter()
router.include_router(consulta)
router.include_router(alta)
router.include_router(gestion)
