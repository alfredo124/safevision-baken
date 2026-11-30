"""Rutas de laboratorios: une los routers de cada recurso. Las URL cuelgan de /modules/reglas_lab.

    router_talleres.py    laboratorios, cámaras asignadas y EPP exigido
    router_protocolos.py  protocolo de seguridad en PDF
    router_catalogo.py    catálogo común de EPP
    router_locales.py     locales (sedes)
    respuestas.py         formato de las respuestas y validaciones compartidas
"""
from fastapi import APIRouter

from app.modules.reglas_lab.laboratorios.router_catalogo import router as catalogo
from app.modules.reglas_lab.laboratorios.router_locales import router as locales
from app.modules.reglas_lab.laboratorios.router_protocolos import router as protocolos
from app.modules.reglas_lab.laboratorios.router_talleres import router as talleres

router = APIRouter()
router.include_router(talleres)
router.include_router(protocolos)
router.include_router(catalogo)
router.include_router(locales)
