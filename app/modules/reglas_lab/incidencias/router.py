"""Rutas de incidencias (alertas): une los routers de cada parte. Las URL cuelgan de /modules/reglas_lab.

    router_incidencias.py  historial con filtros y registro manual
    router_validacion.py   confirmar o descartar, y asignar la persona
    router_capturas.py     capturas de evidencia
    respuestas.py          formato de las respuestas
    servicio.py            alertas del sistema: agrupar faltas, códigos INC y plazo de validación
"""
from fastapi import APIRouter

from app.modules.reglas_lab.incidencias.router_capturas import router as capturas
from app.modules.reglas_lab.incidencias.router_incidencias import router as incidencias
from app.modules.reglas_lab.incidencias.router_validacion import router as validacion

router = APIRouter()
router.include_router(incidencias)
router.include_router(validacion)
router.include_router(capturas)
