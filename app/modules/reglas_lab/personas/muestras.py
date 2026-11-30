"""Muestras de rostro: leer la imagen (navegador o cámara del laboratorio), calcular la huella con los
modelos de rostro, guardarla y registrar la captura. Sin consentimiento no se captura nada."""

from __future__ import annotations

from fastapi import HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.core import config
from app.core.bitacora import registrar
from app.modules.ai_vision import rostros
from app.modules.reglas_lab import models

from .servicio import muestras_por_persona


MAX_IMAGEN_BYTES = 5 * 1024 * 1024


def servicio_de_rostros() -> rostros.ServicioRostros:
    return rostros.servicio_rostros


def borrar_huellas(db: Session, persona_id: int) -> int:
    return db.query(models.PersonaRostro).filter_by(persona_id=persona_id).delete()
async def leer_imagen(imagen: UploadFile):
    datos = await imagen.read(MAX_IMAGEN_BYTES + 1)
    if len(datos) > MAX_IMAGEN_BYTES:
        raise HTTPException(status_code=413, detail='La imagen es demasiado grande (máximo 5 MB)')
    frame = rostros.decodificar_imagen(datos)
    if frame is None:
        raise HTTPException(status_code=400, detail='El archivo no es una imagen válida')
    return frame


def frame_de_camara(db: Session, camera_id: int, current_user):
    """Último cuadro completo de una cámara del laboratorio: el que analiza el backend, no la vista reducida
    que va al navegador (los rostros necesitan todo el detalle)."""
    from app.modules.ai_vision.camaras.estado import camera_encendida
    from app.modules.ai_vision.services import video_processor

    camera = camera_encendida(camera_id, db, current_user)
    try:
        frame = video_processor.full_frame(camera.id, camera.stream_url,
                                           confidence_threshold=camera.confidence_threshold,
                                           processing_fps=camera.processing_fps)
    except RuntimeError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    if frame is None:
        raise HTTPException(status_code=503, detail='La cámara todavía no tiene imagen')
    return frame


def con_modelos(funcion, *args):
    try:
        return funcion(*args)
    except rostros.ModelosNoDisponibles as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


def parametros_vigentes() -> dict:
    """Umbrales en uso, guardados con cada intento (si se cambian, se sabe con cuáles se decidió)."""
    return {
        'umbral': config.rostro_umbral(),
        'piso_px': config.rostro_piso_px(),
        'proporcion_min': config.rostro_proporcion_min(),
        'proporcion_max': config.rostro_proporcion_max(),
        'puntaje_min': config.rostro_puntaje_min(),
        'nitidez_min': config.rostro_nitidez_min(),
        'otro_rostro_ratio': config.rostro_otro_rostro_ratio(),
        'tamano_min_px': config.rostro_tamano_min(),
        'margen': config.rostro_margen(),
        'mejores_muestras': config.rostro_mejores_muestras(),
        'confirmaciones': config.rostro_confirmaciones(),
        'escalas': config.rostro_escalas(),
        'usar_escalas': config.rostro_usar_escalas(),
    }


def registrar_captura(db: Session, current_user, tipo: str, origen: str, frame, *, persona_id=None,
                       validacion=None, rostro=None, rostros_detectados=0, rostro_id=None, aceptada=False,
                       motivo=None, reconocida_id=None, similitud=None) -> None:
    """Guarda el intento en lab_rostro_capturas (sin imagen). `origen`: 'navegador' o el id de la cámara."""
    camara = origen != 'navegador'
    alto, ancho = frame.shape[:2]
    if validacion is not None:
        rostro, rostros_detectados = validacion.rostro, validacion.rostros
    db.add(models.RostroCaptura(
        tipo=tipo, persona_id=persona_id, rostro_id=rostro_id, usuario_id=getattr(current_user, 'id', None),
        origen='CAMARA' if camara else 'NAVEGADOR', camera_id=int(origen) if camara else None,
        imagen_ancho=int(ancho), imagen_alto=int(alto), rostros=rostros_detectados,
        rostro_ancho_px=round(rostro.ancho, 1) if rostro else None,
        rostro_proporcion=round(rostros.proporcion_rostro(rostro, (ancho, alto)), 3) if rostro else None,
        puntaje=round(rostro.puntaje, 3) if rostro else None,
        nitidez=round(validacion.nitidez, 1) if validacion is not None and validacion.nitidez is not None else None,
        aceptada=aceptada, motivo=(motivo or None) and motivo[:300],
        motivo_normal=(validacion.motivo_normal or None) and validacion.motivo_normal[:300] if validacion else None,
        modo_prueba=bool(validacion.modo_prueba) if validacion else config.rostro_modo_prueba(),
        reconocida_id=reconocida_id, similitud=round(similitud, 3) if similitud is not None else None,
        parametros=parametros_vigentes(),
    ))
    db.commit()


def agregar_muestra(db: Session, persona: models.Persona, frame, origen: str, current_user) -> dict:
    if not persona.is_active:
        raise HTTPException(status_code=409, detail='La persona está desactivada')
    if not persona.consentimiento:
        raise HTTPException(status_code=403, detail='La persona no tiene consentimiento registrado: no se puede capturar su rostro')
    servicio = servicio_de_rostros()
    validacion = con_modelos(servicio.validar_muestra, frame)
    total = muestras_por_persona(db, [persona.id]).get(persona.id, 0)
    base = {'muestras_requeridas': config.rostro_muestras(), 'modo_prueba': validacion.modo_prueba,
            'diagnostico': validacion.diagnostico()}
    if not validacion.aceptada:
        registrar_captura(db, current_user, 'MUESTRA', origen, frame, persona_id=persona.id,
                           validacion=validacion, motivo=validacion.motivo)
        return {**base, 'aceptada': False, 'motivo': validacion.motivo, 'muestras': total}
    huella = con_modelos(servicio.huella, frame, validacion.rostro)
    escalas = con_modelos(servicio.huellas_escaladas, frame, validacion.rostro)
    muestra = models.PersonaRostro(persona_id=persona.id, embedding=rostros.a_bytes(huella),
                                   escalas=rostros.escalas_a_bytes(escalas),
                                   calidad=round(validacion.rostro.puntaje, 3), origen=origen)
    db.add(muestra)
    db.commit()
    registrar_captura(db, current_user, 'MUESTRA', origen, frame, persona_id=persona.id,
                       validacion=validacion, rostro_id=muestra.id, aceptada=True)
    total += 1
    nota = (f' [modo de prueba; el filtro normal la rechazaría: {validacion.motivo_normal}]'
            if validacion.modo_prueba and validacion.motivo_normal else ' [modo de prueba]' if validacion.modo_prueba else '')
    registrar(db, current_user, 'AGREGAR_ROSTRO', 'personas',
              f'Muestra de rostro {total} de {persona.nombres} (origen: {origen}){nota}')
    return {**base, 'aceptada': True, 'motivo': None, 'muestras': total, 'rostro': validacion.rostro.como_dict(),
            # En modo de prueba: lo que habría dicho el filtro normal (None = también la habría aceptado).
            'motivo_normal': validacion.motivo_normal}
