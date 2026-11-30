"""Rutas de personas (/modules/reglas_lab/personas): registro, muestras de rostro y prueba.

Permisos (app/core/permisos.py): el administrador gestiona todas las personas; el encargado solo las
de su laboratorio (las que crea quedan en su laboratorio). Las personas sin laboratorio son solo del
administrador. Sin consentimiento no se capturan muestras ni se reconoce a nadie.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import config
from app.core.bitacora import registrar
from app.core.permisos import allowed_workshop_ids, assigned_workshop, can_access_workshop, is_admin
from app.modules.auth_db.dependencies import get_current_user
from app.modules.ai_vision import rostros
from app.modules.reglas_lab import models
from app.modules.reglas_lab.comun import as_utc, get_db

router = APIRouter(prefix='/personas', tags=['personas'])

TipoPersona = Literal['ESTUDIANTE', 'DOCENTE', 'VISITANTE']
MAX_IMAGEN_BYTES = 5 * 1024 * 1024


class PersonaIn(BaseModel):
    nombres: str = Field(min_length=2, max_length=160)
    codigo: str | None = Field(default=None, max_length=40)
    tipo: TipoPersona = 'ESTUDIANTE'
    workshop_id: int | None = None
    consentimiento: bool = False
    is_active: bool = True


# --- Ayudas -------------------------------------------------------------------------------------


def _servicio() -> rostros.ServicioRostros:
    return rostros.servicio_rostros


def _muestras(db: Session, persona_ids: list[int]) -> dict[int, int]:
    from sqlalchemy import func
    if not persona_ids:
        return {}
    rows = (db.query(models.PersonaRostro.persona_id, func.count(models.PersonaRostro.id))
            .filter(models.PersonaRostro.persona_id.in_(persona_ids))
            .group_by(models.PersonaRostro.persona_id).all())
    return dict(rows)


def _salida(persona: models.Persona, muestras: int, workshops: dict[int, str],
            laboratorios: list[int] | None = None) -> dict:
    labs = laboratorios if laboratorios is not None else ([persona.workshop_id] if persona.workshop_id else [])
    return {
        'id': persona.id,
        # Laboratorios en los que participa (el de registro primero); se agrega a otros sin registrarla de nuevo.
        'laboratorios': [{'id': wid, 'name': workshops.get(wid)} for wid in labs],
        'nombres': persona.nombres,
        'codigo': persona.codigo,
        'tipo': persona.tipo,
        'workshop_id': persona.workshop_id,
        'workshop_name': workshops.get(persona.workshop_id) if persona.workshop_id else None,
        'consentimiento': persona.consentimiento,
        'consentimiento_fecha': as_utc(persona.consentimiento_fecha),
        'is_active': persona.is_active,
        'muestras': muestras,
        'muestras_requeridas': config.rostro_muestras(),
        'created_at': as_utc(persona.created_at),
    }


def _nombres_laboratorios(db: Session) -> dict[int, str]:
    return {row.id: row.name for row in db.query(models.Workshop.id, models.Workshop.name).all()}


def _persona_para(db: Session, persona_id: int, current_user) -> models.Persona:
    persona = db.get(models.Persona, persona_id)
    if persona is None:
        raise HTTPException(status_code=404, detail='Persona no encontrada')
    if not is_admin(current_user) and (persona.workshop_id is None
                                       or not can_access_workshop(current_user, persona.workshop_id)):
        raise HTTPException(status_code=403, detail='No tienes acceso a esta persona')
    return persona


def _laboratorio_destino(db: Session, current_user, workshop_id: int | None) -> int | None:
    """Laboratorio de la persona: el encargado solo puede usar el suyo; el administrador, cualquiera."""
    if not is_admin(current_user):
        return assigned_workshop(db, current_user).id
    if workshop_id is not None and db.get(models.Workshop, workshop_id) is None:
        raise HTTPException(status_code=404, detail='Laboratorio no encontrado')
    return workshop_id


def _borrar_huellas(db: Session, persona_id: int) -> int:
    return db.query(models.PersonaRostro).filter_by(persona_id=persona_id).delete()


def _codigo(valor: str | None) -> str | None:
    valor = (valor or '').strip()
    return valor or None


def _guardar(db: Session):
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail='Ya existe una persona con ese código') from error


async def _leer_imagen(imagen: UploadFile):
    datos = await imagen.read(MAX_IMAGEN_BYTES + 1)
    if len(datos) > MAX_IMAGEN_BYTES:
        raise HTTPException(status_code=413, detail='La imagen es demasiado grande (máximo 5 MB)')
    frame = rostros.decodificar_imagen(datos)
    if frame is None:
        raise HTTPException(status_code=400, detail='El archivo no es una imagen válida')
    return frame


def _frame_de_camara(db: Session, camera_id: int, current_user):
    """Último cuadro completo de una cámara del laboratorio: el que analiza el backend, no la vista reducida
    que va al navegador (los rostros necesitan todo el detalle)."""
    from app.modules.ai_vision.router import camera_encendida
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


def _con_modelos(funcion, *args):
    try:
        return funcion(*args)
    except rostros.ModelosNoDisponibles as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


# --- Personas -----------------------------------------------------------------------------------


@router.get('')
def listar_personas(workshop_id: int | None = None, incluir_inactivas: bool = False,
                    db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Personas de los laboratorios del usuario (o del indicado): las que participan en ellos, se hayan
    registrado ahí o en otro laboratorio."""
    from app.modules.reglas_lab.practicas.participantes import laboratorios_de
    query = db.query(models.Persona)
    allowed = allowed_workshop_ids(current_user)
    labs = allowed if workshop_id is None else ({workshop_id} if allowed is None or workshop_id in allowed else set())
    if labs is not None:
        miembros = db.query(models.PersonaLaboratorio.persona_id).filter(
            models.PersonaLaboratorio.workshop_id.in_(labs or {-1}))
        query = query.filter(models.Persona.id.in_(miembros))
    if not incluir_inactivas:
        query = query.filter(models.Persona.is_active.is_(True))
    personas = query.order_by(models.Persona.nombres).all()
    muestras = _muestras(db, [p.id for p in personas])
    workshops = _nombres_laboratorios(db)
    membresias = laboratorios_de(db, [p.id for p in personas])
    return [_salida(p, muestras.get(p.id, 0), workshops, membresias.get(p.id)) for p in personas]


@router.get('/buscar')
def buscar_personas(q: str = '', db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Busca entre todas las personas registradas (activas) por nombre o código, para agregarla a un
    laboratorio sin registrarla otra vez. Devuelve solo lo necesario para reconocerla."""
    from app.modules.reglas_lab.comun import ensure_can_manage
    from app.modules.reglas_lab.laboratorios.protocolo import normalizar
    from app.modules.reglas_lab.practicas.participantes import laboratorios_de
    ensure_can_manage(current_user)
    texto = normalizar(q)
    if len(texto) < 2:
        return []
    personas = [p for p in db.query(models.Persona).filter(models.Persona.is_active.is_(True))
                .order_by(models.Persona.nombres)
                if texto in normalizar(p.nombres) or texto in normalizar(p.codigo or '')][:20]
    workshops = _nombres_laboratorios(db)
    muestras = _muestras(db, [p.id for p in personas])
    membresias = laboratorios_de(db, [p.id for p in personas])
    return [{'id': p.id, 'nombres': p.nombres, 'codigo': p.codigo, 'tipo': p.tipo,
             'muestras': muestras.get(p.id, 0), 'consentimiento': p.consentimiento,
             'laboratorios': [{'id': wid, 'name': workshops.get(wid)} for wid in membresias.get(p.id, [])]}
            for p in personas]


@router.post('/{persona_id}/laboratorios/{workshop_id}')
def agregar_a_laboratorio(persona_id: int, workshop_id: int, db: Session = Depends(get_db),
                          current_user=Depends(get_current_user)):
    """Agrega a una persona ya registrada a un laboratorio (para listarla en sus prácticas)."""
    from app.modules.reglas_lab.comun import ensure_can_manage
    from app.modules.reglas_lab.practicas.participantes import agregar_al_laboratorio
    ensure_can_manage(current_user)
    persona = db.get(models.Persona, persona_id)
    workshop = db.get(models.Workshop, workshop_id)
    if persona is None or not persona.is_active or workshop is None:
        raise HTTPException(status_code=404, detail='Persona o laboratorio no encontrado')
    if not can_access_workshop(current_user, workshop_id):
        raise HTTPException(status_code=403, detail='No tienes acceso a este laboratorio')
    nombre_usuario = getattr(current_user, 'full_name', None) or current_user.username
    if agregar_al_laboratorio(db, persona, workshop_id, nombre_usuario):
        db.commit()
        registrar(db, current_user, 'AGREGAR_PERSONA_LABORATORIO', 'personas', f'{persona.nombres} -> {workshop.name}')
    return {'ok': True}


@router.delete('/{persona_id}/laboratorios/{workshop_id}')
def quitar_de_laboratorio(persona_id: int, workshop_id: int, db: Session = Depends(get_db),
                          current_user=Depends(get_current_user)):
    """Quita a la persona de un laboratorio (no la elimina: sus prácticas pasadas se conservan). No se
    puede quitar del laboratorio donde se registró."""
    from app.modules.reglas_lab.comun import ensure_can_manage
    ensure_can_manage(current_user)
    persona = db.get(models.Persona, persona_id)
    if persona is None:
        raise HTTPException(status_code=404, detail='Persona no encontrada')
    if not can_access_workshop(current_user, workshop_id):
        raise HTTPException(status_code=403, detail='No tienes acceso a este laboratorio')
    if persona.workshop_id == workshop_id:
        raise HTTPException(status_code=409, detail='Es el laboratorio donde se registró: edítala o desactívala')
    borradas = (db.query(models.PersonaLaboratorio)
                .filter_by(persona_id=persona_id, workshop_id=workshop_id).delete(synchronize_session=False))
    db.commit()
    if borradas:
        workshop = db.get(models.Workshop, workshop_id)
        registrar(db, current_user, 'QUITAR_PERSONA_LABORATORIO', 'personas',
                  f'{persona.nombres} <- {workshop.name if workshop else workshop_id}')
    return {'ok': True}


@router.get('/avisos')
def avisos_identidad(desde_id: int = 0, current_user=Depends(get_current_user)):
    """Avisos informativos de la práctica: persona PERDIDA (no se la encuentra) o RECUPERADA."""
    from app.modules.reglas_lab.personas import avisos
    return avisos.recientes(allowed_workshop_ids(current_user), desde_id)


@router.get('/prueba-guiada')
def prueba_guiada(current_user=Depends(get_current_user)):
    """Instrucción en curso de la prueba guiada de reconocimiento (tools/prueba_rostros.py), para avisar
    en pantalla, con vibración y voz en el celular cuando no se oye el PC."""
    from app.modules.ai_vision import diagnostico_rostros
    return diagnostico_rostros.fase_actual()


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
        'modelos_disponibles': _servicio().disponible(),
    }


@router.post('', status_code=201)
def crear_persona(datos: PersonaIn, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    persona = models.Persona(
        nombres=datos.nombres.strip(), codigo=_codigo(datos.codigo), tipo=datos.tipo,
        workshop_id=_laboratorio_destino(db, current_user, datos.workshop_id),
        consentimiento=datos.consentimiento, is_active=datos.is_active,
    )
    if datos.consentimiento:
        persona.consentimiento_fecha = datetime.now(timezone.utc)
        persona.consentimiento_registrado_por = current_user.id
    db.add(persona)
    _guardar(db)
    db.refresh(persona)
    if persona.workshop_id is not None:
        from app.modules.reglas_lab.practicas.participantes import agregar_al_laboratorio
        agregar_al_laboratorio(db, persona, persona.workshop_id, getattr(current_user, 'full_name', None))
        db.commit()
    registrar(db, current_user, 'CREAR_PERSONA', 'personas',
              f'Registró a {persona.nombres} ({persona.tipo}), consentimiento: {"sí" if persona.consentimiento else "no"}')
    return _salida(persona, 0, _nombres_laboratorios(db))


@router.put('/{persona_id}')
def editar_persona(persona_id: int, datos: PersonaIn, db: Session = Depends(get_db),
                   current_user=Depends(get_current_user)):
    persona = _persona_para(db, persona_id, current_user)
    cambios = []
    if datos.consentimiento and not persona.consentimiento:
        persona.consentimiento_fecha = datetime.now(timezone.utc)
        persona.consentimiento_registrado_por = current_user.id
        cambios.append('dio su consentimiento')
    borrar = (not datos.consentimiento and persona.consentimiento) or (not datos.is_active and persona.is_active)
    if not datos.consentimiento and persona.consentimiento:
        cambios.append('retiró su consentimiento')
    if not datos.is_active and persona.is_active:
        cambios.append('desactivada')
    persona.nombres = datos.nombres.strip()
    persona.codigo = _codigo(datos.codigo)
    persona.tipo = datos.tipo
    persona.workshop_id = (_laboratorio_destino(db, current_user, datos.workshop_id)
                           if is_admin(current_user) else persona.workshop_id)
    persona.consentimiento = datos.consentimiento
    persona.is_active = datos.is_active
    if borrar:
        borradas = _borrar_huellas(db, persona.id)
        cambios.append(f'se borraron {borradas} huellas')
    if persona.workshop_id is not None:
        from app.modules.reglas_lab.practicas.participantes import agregar_al_laboratorio
        agregar_al_laboratorio(db, persona, persona.workshop_id, getattr(current_user, 'full_name', None))
    _guardar(db)
    db.refresh(persona)
    registrar(db, current_user, 'EDITAR_PERSONA', 'personas',
              f'Editó a {persona.nombres}' + (f': {", ".join(cambios)}' if cambios else ''))
    return _salida(persona, _muestras(db, [persona.id]).get(persona.id, 0), _nombres_laboratorios(db))


@router.delete('/{persona_id}')
def eliminar_persona(persona_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    persona = _persona_para(db, persona_id, current_user)
    nombre = persona.nombres
    borradas = _borrar_huellas(db, persona.id)
    db.delete(persona)
    db.commit()
    registrar(db, current_user, 'ELIMINAR_PERSONA', 'personas', f'Eliminó a {nombre} y {borradas} huellas de rostro')
    return {'ok': True}


# --- Muestras de rostro -------------------------------------------------------------------------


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


def _registrar_captura(db: Session, current_user, tipo: str, origen: str, frame, *, persona_id=None,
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


def _agregar_muestra(db: Session, persona: models.Persona, frame, origen: str, current_user) -> dict:
    if not persona.is_active:
        raise HTTPException(status_code=409, detail='La persona está desactivada')
    if not persona.consentimiento:
        raise HTTPException(status_code=403, detail='La persona no tiene consentimiento registrado: no se puede capturar su rostro')
    servicio = _servicio()
    validacion = _con_modelos(servicio.validar_muestra, frame)
    total = _muestras(db, [persona.id]).get(persona.id, 0)
    base = {'muestras_requeridas': config.rostro_muestras(), 'modo_prueba': validacion.modo_prueba,
            'diagnostico': validacion.diagnostico()}
    if not validacion.aceptada:
        _registrar_captura(db, current_user, 'MUESTRA', origen, frame, persona_id=persona.id,
                           validacion=validacion, motivo=validacion.motivo)
        return {**base, 'aceptada': False, 'motivo': validacion.motivo, 'muestras': total}
    huella = _con_modelos(servicio.huella, frame, validacion.rostro)
    escalas = _con_modelos(servicio.huellas_escaladas, frame, validacion.rostro)
    muestra = models.PersonaRostro(persona_id=persona.id, embedding=rostros.a_bytes(huella),
                                   escalas=rostros.escalas_a_bytes(escalas),
                                   calidad=round(validacion.rostro.puntaje, 3), origen=origen)
    db.add(muestra)
    db.commit()
    _registrar_captura(db, current_user, 'MUESTRA', origen, frame, persona_id=persona.id,
                       validacion=validacion, rostro_id=muestra.id, aceptada=True)
    total += 1
    nota = (f' [modo de prueba; el filtro normal la rechazaría: {validacion.motivo_normal}]'
            if validacion.modo_prueba and validacion.motivo_normal else ' [modo de prueba]' if validacion.modo_prueba else '')
    registrar(db, current_user, 'AGREGAR_ROSTRO', 'personas',
              f'Muestra de rostro {total} de {persona.nombres} (origen: {origen}){nota}')
    return {**base, 'aceptada': True, 'motivo': None, 'muestras': total, 'rostro': validacion.rostro.como_dict(),
            # En modo de prueba: lo que habría dicho el filtro normal (None = también la habría aceptado).
            'motivo_normal': validacion.motivo_normal}


@router.post('/{persona_id}/rostros')
async def agregar_rostro(persona_id: int, imagen: UploadFile = File(...), db: Session = Depends(get_db),
                         current_user=Depends(get_current_user)):
    persona = _persona_para(db, persona_id, current_user)
    frame = await _leer_imagen(imagen)
    return _agregar_muestra(db, persona, frame, 'navegador', current_user)


@router.post('/{persona_id}/rostros/desde-camara/{camera_id}')
def agregar_rostro_desde_camara(persona_id: int, camera_id: int, db: Session = Depends(get_db),
                                current_user=Depends(get_current_user)):
    persona = _persona_para(db, persona_id, current_user)
    if not persona.consentimiento:  # antes de abrir la cámara
        raise HTTPException(status_code=403, detail='La persona no tiene consentimiento registrado: no se puede capturar su rostro')
    frame = _frame_de_camara(db, camera_id, current_user)
    return _agregar_muestra(db, persona, frame, str(camera_id), current_user)


@router.delete('/{persona_id}/rostros')
def borrar_rostros(persona_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    persona = _persona_para(db, persona_id, current_user)
    borradas = _borrar_huellas(db, persona.id)
    db.commit()
    registrar(db, current_user, 'BORRAR_ROSTROS', 'personas', f'Borró {borradas} huellas de rostro de {persona.nombres}')
    return {'borradas': borradas}


# --- Probar el reconocimiento -------------------------------------------------------------------


def candidatos(db: Session, workshop_ids: set[int] | None, usar_escalas: bool | None = None) -> list[tuple[int, object]]:
    """Huellas de personas activas y con consentimiento (de esos laboratorios; None = todas)."""
    query = (db.query(models.PersonaRostro.persona_id, models.PersonaRostro.embedding, models.PersonaRostro.escalas)
             .join(models.Persona, models.Persona.id == models.PersonaRostro.persona_id)
             .filter(models.Persona.is_active.is_(True), models.Persona.consentimiento.is_(True)))
    if workshop_ids is not None:
        miembros = db.query(models.PersonaLaboratorio.persona_id).filter(
            models.PersonaLaboratorio.workshop_id.in_(workshop_ids or {-1}))
        query = query.filter(models.Persona.id.in_(miembros))
    return [(row.persona_id, rostros.huella_muestra(row.embedding, row.escalas, usar_escalas)) for row in query.all()]


def _probar(db: Session, frame, current_user, origen: str) -> dict:
    """`origen`: 'navegador' o el id de la cámara. Cada intento queda en lab_rostro_capturas (tipo PRUEBA)."""
    servicio = _servicio()
    lista = _con_modelos(servicio.detectar_rostros, frame)
    umbral = config.rostro_umbral()
    base = {'reconocido': False, 'persona': None, 'similitud': None, 'umbral': umbral, 'rostros': len(lista)}

    def fin(respuesta: dict, rostro=None, reconocida_id=None, similitud=None) -> dict:
        _registrar_captura(db, current_user, 'PRUEBA', origen, frame, rostro=rostro, rostros_detectados=len(lista),
                           aceptada=bool(respuesta.get('reconocido')), motivo=respuesta.get('motivo'),
                           reconocida_id=reconocida_id, similitud=similitud)
        return respuesta

    if not lista:
        return fin({**base, 'motivo': 'No se detectó ningún rostro'})
    rostro = lista[0]  # el más grande
    minimo = config.rostro_tamano_min()
    if rostro.ancho < minimo and not config.rostro_modo_prueba():
        return fin({**base, 'motivo': f'El rostro es muy pequeño ({rostro.ancho:.0f} px, mínimo {minimo} px)'}, rostro)
    base['ancho_px'] = round(rostro.ancho, 1)
    huella = _con_modelos(servicio.huella, frame, rostro)
    registradas = candidatos(db, allowed_workshop_ids(current_user))
    if not registradas:
        return fin({**base, 'motivo': 'No hay personas con muestras de rostro registradas'}, rostro)
    # Puntaje de la más parecida y de la segunda aunque no lleguen al umbral (para calibrar).
    lista = rostros.puntajes(huella, registradas)
    mejor = lista[0] if lista else None
    persona = db.get(models.Persona, mejor[0]) if mejor else None
    reconocido = rostros.decidir(lista) is not None
    margen_min = config.rostro_margen()
    motivo_no = 'Nadie supera el umbral de similitud'
    if mejor and mejor[1] >= umbral and not reconocido:
        segunda = db.get(models.Persona, lista[1][0])
        motivo_no = (f'Se parece casi igual a {persona.nombres} ({mejor[1]:.3f}) y a '
                     f'{segunda.nombres if segunda else "otra persona"} ({lista[1][1]:.3f}); '
                     f'margen mínimo {margen_min:.2f}')
    base['margen_min'] = margen_min
    base['segunda_similitud'] = round(lista[1][1], 3) if len(lista) > 1 else None
    # Para ver si los perfiles por tamaño ayudan: el mismo rostro comparado solo con las muestras originales.
    base['sin_escalas'] = None
    if config.rostro_usar_escalas():
        sin = rostros.puntajes(huella, candidatos(db, allowed_workshop_ids(current_user), usar_escalas=False))
        if sin:
            primera = db.get(models.Persona, sin[0][0])
            base['sin_escalas'] = {
                'persona': primera.nombres if primera else None,
                'similitud': round(sin[0][1], 3),
                'segunda_similitud': round(sin[1][1], 3) if len(sin) > 1 else None,
                'reconocido': rostros.decidir(sin) is not None,
            }
    etiqueta = 'navegador' if origen == 'navegador' else f'cámara {origen}'
    registrar(db, current_user, 'PROBAR_RECONOCIMIENTO', 'personas',
              f'Prueba de reconocimiento ({etiqueta}): '
              + (f'{persona.nombres}, similitud {mejor[1]:.3f}' if reconocido else 'sin identificar'))
    fin({'reconocido': reconocido, 'motivo': None if reconocido else motivo_no},
        rostro, reconocida_id=persona.id if persona else None, similitud=mejor[1] if mejor else None)
    return {
        **base,
        'reconocido': reconocido,
        'persona': {'id': persona.id, 'nombres': persona.nombres, 'tipo': persona.tipo} if reconocido else None,
        'similitud': round(mejor[1], 3) if mejor else None,
        'mas_parecida': persona.nombres if persona and not reconocido else None,
        'motivo': None if reconocido else motivo_no,
    }


@router.post('/probar')
async def probar_reconocimiento(imagen: UploadFile = File(...), db: Session = Depends(get_db),
                                current_user=Depends(get_current_user)):
    frame = await _leer_imagen(imagen)
    return _probar(db, frame, current_user, 'navegador')


@router.post('/probar/desde-camara/{camera_id}')
def probar_desde_camara(camera_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    frame = _frame_de_camara(db, camera_id, current_user)
    return _probar(db, frame, current_user, str(camera_id))
