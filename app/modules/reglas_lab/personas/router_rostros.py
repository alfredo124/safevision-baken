"""Rutas de muestras de rostro: agregar (desde el navegador o una cámara), borrar, ver capturas y
parámetros vigentes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.core import config
from app.core.bitacora import registrar
from app.core.database import get_db
from app.core.permisos import is_admin
from app.modules.auth_db.dependencies import get_current_user
from app.modules.reglas_lab import models
from app.modules.reglas_lab.comun import as_utc

from .muestras import agregar_muestra, borrar_huellas, frame_de_camara, leer_imagen, servicio_de_rostros
from .servicio import persona_para


router = APIRouter(prefix='/personas', tags=['personas'])


@router.get('/capturas')
def capturas_de_rostro(limite: int = 200, persona_id: int | None = None, db: Session = Depends(get_db),
                       current_user=Depends(get_current_user)):
    """Intentos de captura con su contexto (solo el administrador): para calibrar los filtros."""
    if not is_admin(current_user):
        raise HTTPException(status_code=403, detail='Solo el administrador puede ver el registro de capturas')
    query = db.query(models.RostroCaptura)
    if persona_id is not None:
        query = query.filter(models.RostroCaptura.persona_id == persona_id)
    filas = query.order_by(models.RostroCaptura.id.desc()).limit(max(1, min(limite, 1000))).all()
    columnas = [c.name for c in models.RostroCaptura.__table__.columns]
    return [{c: (as_utc(getattr(f, c)) if c == 'created_at' else getattr(f, c)) for c in columnas} for f in filas]


@router.get('/configuracion')
def configuracion_rostros(current_user=Depends(get_current_user)):
    """Parámetros vigentes (para mostrarlos en la pantalla) y si los modelos están instalados."""
    return {
        'umbral': config.rostro_umbral(),
        'tamano_min_px': config.rostro_tamano_min(),
        'proporcion_min': config.rostro_proporcion_min(),
        'proporcion_max': config.rostro_proporcion_max(),
        'puntaje_min': config.rostro_puntaje_min(),
        'muestras': config.rostro_muestras(),
        'modo_prueba': config.rostro_modo_prueba(),
        'modelos_disponibles': servicio_de_rostros().disponible(),
    }


@router.post('/{persona_id}/rostros')
async def agregar_rostro(persona_id: int, imagen: UploadFile = File(...), db: Session = Depends(get_db),
                         current_user=Depends(get_current_user)):
    persona = persona_para(db, persona_id, current_user)
    frame = await leer_imagen(imagen)
    return agregar_muestra(db, persona, frame, 'navegador', current_user)


@router.post('/{persona_id}/rostros/desde-camara/{camera_id}')
def agregar_rostro_desde_camara(persona_id: int, camera_id: int, db: Session = Depends(get_db),
                                current_user=Depends(get_current_user)):
    persona = persona_para(db, persona_id, current_user)
    if not persona.consentimiento:  # antes de abrir la cámara
        raise HTTPException(status_code=403, detail='La persona no tiene consentimiento registrado: no se puede capturar su rostro')
    frame = frame_de_camara(db, camera_id, current_user)
    return agregar_muestra(db, persona, frame, str(camera_id), current_user)


@router.delete('/{persona_id}/rostros')
def borrar_rostros(persona_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    persona = persona_para(db, persona_id, current_user)
    borradas = borrar_huellas(db, persona.id)
    db.commit()
    registrar(db, current_user, 'BORRAR_ROSTROS', 'personas', f'Borró {borradas} huellas de rostro de {persona.nombres}')
    return {'borradas': borradas}
