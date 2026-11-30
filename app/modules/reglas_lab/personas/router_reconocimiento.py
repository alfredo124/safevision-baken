"""Rutas para probar el reconocimiento facial y seguirlo durante la práctica (avisos de identidad
y prueba guiada)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, UploadFile
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.permisos import allowed_workshop_ids
from app.modules.auth_db.dependencies import get_current_user

from .muestras import frame_de_camara, leer_imagen
from .reconocimiento import probar_imagen


router = APIRouter(prefix='/personas', tags=['personas'])


@router.get('/avisos')
def avisos_identidad(desde_id: int = 0, current_user=Depends(get_current_user)):
    """Avisos informativos de la práctica: persona PERDIDA (no se la encuentra) o RECUPERADA."""
    from app.modules.reglas_lab.personas import avisos
    return avisos.recientes(allowed_workshop_ids(current_user), desde_id)


@router.get('/prueba-guiada')
def prueba_guiada(current_user=Depends(get_current_user)):
    """Instrucción en curso de la prueba guiada de reconocimiento (tools/prueba_rostros.py), para avisar
    en pantalla, con vibración y voz en el celular cuando no se oye el PC."""
    from app.modules.ai_vision.rostros import diagnostico
    return diagnostico.fase_actual()


@router.post('/probar')
async def probar_reconocimiento(imagen: UploadFile = File(...), db: Session = Depends(get_db),
                                current_user=Depends(get_current_user)):
    frame = await leer_imagen(imagen)
    return probar_imagen(db, frame, current_user, 'navegador')


@router.post('/probar/desde-camara/{camera_id}')
def probar_desde_camara(camera_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    frame = frame_de_camara(db, camera_id, current_user)
    return probar_imagen(db, frame, current_user, str(camera_id))
