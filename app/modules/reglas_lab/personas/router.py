"""Rutas de personas (/modules/reglas_lab/personas): une los routers de cada parte.

    router_personas.py        registro de personas y sus laboratorios
    router_rostros.py         muestras de rostro
    router_reconocimiento.py  probar el reconocimiento, avisos de identidad y prueba guiada
    servicio.py               permisos, respuestas y guardado
    muestras.py               captura y huella de rostro
    reconocimiento.py         reconocer una imagen entre las personas candidatas
    schemas.py                datos de entrada
    avisos.py                 avisos de identidad durante la práctica

Sin consentimiento no se capturan muestras ni se reconoce a nadie.
"""
from fastapi import APIRouter

from app.modules.reglas_lab.personas.router_personas import router as personas
from app.modules.reglas_lab.personas.router_reconocimiento import router as reconocimiento
from app.modules.reglas_lab.personas.router_rostros import router as rostros

router = APIRouter()
router.include_router(personas)
router.include_router(rostros)
router.include_router(reconocimiento)
