"""Rutas de video (/modules/ai_vision): une los routers de cada parte.

    router_video.py       video MJPEG, miniaturas y rendimiento
    router_websockets.py  recuadros en vivo y estación del navegador

Las rutas de cámaras (alta, gestión y listado) están en camaras/.
"""
from fastapi import APIRouter

from app.modules.ai_vision.router_video import router as video
from app.modules.ai_vision.router_websockets import router as websockets

router = APIRouter()
router.include_router(video)
router.include_router(websockets)
