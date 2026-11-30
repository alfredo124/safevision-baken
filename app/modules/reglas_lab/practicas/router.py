"""Rutas de prácticas: une los routers de cada parte. Las URL cuelgan de /modules/reglas_lab.

    router_monitoreo.py       iniciar, finalizar y estado de la práctica
    router_sesiones.py        prácticas registradas y sus reglas
    router_participantes.py   participantes
    router_verificaciones.py  verificación manual de EPP
    monitoreo.py              análisis de las cámaras del laboratorio
    sesiones.py               ciclo de vida de una práctica
    participantes.py          participantes y candidatos del reconocimiento
"""
from fastapi import APIRouter

from app.modules.reglas_lab.practicas.router_monitoreo import router as monitoreo
from app.modules.reglas_lab.practicas.router_participantes import router as participantes
from app.modules.reglas_lab.practicas.router_sesiones import router as sesiones
from app.modules.reglas_lab.practicas.router_verificaciones import router as verificaciones

router = APIRouter()
router.include_router(monitoreo)
router.include_router(sesiones)
router.include_router(participantes)
router.include_router(verificaciones)
