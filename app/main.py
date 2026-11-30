from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from app.core.database import ensure_camera_schema
from app.modules.auth_db.router import router as auth_router
from app.modules.ai_vision.router import router as ai_vision_router
from app.modules.ai_vision.camaras.router import router as ai_vision_cameras_router
from app.modules.reglas_lab.router import router as reglas_lab_router
from app.modules.reglas_lab.inicializacion import initialize_reglas_lab

app = FastAPI(title="SafeVision API")

# Errores en español: la web muestra el mensaje `detail` tal cual.
from app.core import errores

errores.registrar(app)

# CORS: la red local (LAN) y los orígenes de SAFEVISION_CORS_ORIGINS. Ya no se acepta "*".
from app.core.config import LAN_ORIGIN_REGEX, allow_lan_origins, cors_origins

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins(),
    allow_origin_regex=LAN_ORIGIN_REGEX if allow_lan_origins() else None,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
    allow_headers=["Authorization", "Content-Type"],
)

# Avisos de cambios (cámaras, talleres, práctica, incidencias) para que las pantallas se actualicen solas.
from app.core import events


from app.core import bitacora


@app.middleware("http")
async def notify_changes(request: Request, call_next):
    # IP del equipo que hace la petición, para la bitácora (app/core/bitacora.py).
    bitacora.ip_actual.set(request.client.host if request.client else None)
    response = await call_next(request)
    topics = events.topics_for_request(request.method, request.url.path, response.status_code)
    if topics:
        events.notify(*topics)
    return response


@app.websocket("/ws/events")
async def websocket_events(websocket: WebSocket):
    """Avisa a cada navegador qué tema cambió ({"type": "changed", "topics": [...]}).
    No envía datos: el navegador los vuelve a pedir con su permiso habitual."""
    import asyncio
    from fastapi import HTTPException
    from app.modules.auth_db.dependencies import get_user_from_token
    try:
        get_user_from_token(websocket.query_params.get('token') or '')
    except HTTPException:
        await websocket.close(code=4401)
        return
    await websocket.accept()
    last = events.versions()
    await websocket.send_json({'type': 'hello', 'versions': last})
    idle = 0.0
    try:
        while True:
            await asyncio.sleep(0.5)
            idle += 0.5
            current = events.versions()
            changed = [topic for topic, version in current.items() if version != last.get(topic)]
            if changed:
                await websocket.send_json({'type': 'changed', 'topics': changed, 'versions': current})
                last, idle = current, 0.0
            elif idle >= 25:  # mantiene viva la conexión a través de proxies y del celular
                await websocket.send_json({'type': 'ping'})
                idle = 0.0
    except (WebSocketDisconnect, RuntimeError):
        pass


# Registrar rutas
app.include_router(auth_router)
app.include_router(ai_vision_router)
app.include_router(ai_vision_cameras_router)
app.include_router(reglas_lab_router)

@app.on_event("startup")
def migrate_camera_schema():
    ensure_camera_schema()
    initialize_reglas_lab()
    # Videos con original: la copia de análisis del tamaño de este equipo (en otro PC se regenera).
    from app.modules.ai_vision.video_files import sincronizar_copias_en_segundo_plano
    sincronizar_copias_en_segundo_plano()
    # Práctica en curso antes de un reinicio corto: se retoma. El latido marca desde ahora que el servidor vive.
    import os
    from app.core import latido
    from app.modules.reglas_lab.inicializacion import reanudar_practicas_en_segundo_plano
    if os.environ.get('SAFEVISION_REANUDAR', '1') != '0':
        reanudar_practicas_en_segundo_plano()
    # Modelos y medición del equipo (~1 min en un PC lento) en segundo plano: Iniciar práctica responde al instante.
    if os.environ.get('SAFEVISION_PRECARGAR', '1') != '0':
        from app.modules.ai_vision.services import video_processor
        video_processor.preparar_en_segundo_plano()
    latido.iniciar()
    # Telegram: aviso al administrador de las alertas sin validar (no hace nada si Telegram está apagado).
    from app.modules.reglas_lab import notificaciones
    notificaciones.iniciar_vigilante()

@app.get("/health")
def health_check():
    return {"status": "ok"}

@app.get("/certificado")
def descargar_certificado():
    """Autoridad local (certs/ca.crt) para instalar en el celular y evitar la advertencia de HTTPS.
    Es un certificado público: no contiene claves."""
    from pathlib import Path
    from fastapi import HTTPException
    from fastapi.responses import FileResponse
    from app.core.config import PROJECT_ROOT
    path = PROJECT_ROOT / 'certs' / 'ca.crt'
    if not path.is_file():
        raise HTTPException(status_code=404, detail='Ejecuta tools/crear_certificado.py')
    return FileResponse(path, media_type='application/x-x509-ca-cert', filename='SafeVision-LAN.crt')


@app.get("/favicon.ico")
async def favicon():
    from fastapi import Response
    return Response(status_code=204)
