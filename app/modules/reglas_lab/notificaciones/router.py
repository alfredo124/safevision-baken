"""Notificaciones por Telegram (Bitácora > Notificaciones, solo el administrador): chat de cada laboratorio,
mensaje de prueba y registro de los avisos enviados. El token del bot nunca se devuelve: solo se informa si
está configurado. El envío está en los demás archivos de este paquete."""

import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core import config
from app.core.bitacora import registrar
from app.core.database import get_db
from app.modules.auth_db.dependencies import require_admin
from app.modules.reglas_lab import notificaciones
from app.modules.reglas_lab import models
from app.modules.reglas_lab.comun import as_utc

router = APIRouter()

# chat_id de Telegram: número (los grupos son negativos, p. ej. -1001234567890) o @canal_publico.
CHAT_VALIDO = re.compile(r'^(-?\d{1,20}|@[A-Za-z0-9_]{5,32})$')


class ChatTelegram(BaseModel):
    chat_id: str | None = Field(default=None, max_length=64)


def _nombre(user) -> str | None:
    return getattr(user, 'full_name', None) or getattr(user, 'username', None)


def _estado() -> dict:
    from app.modules.reglas_lab.incidencias.servicio import escalation_seconds
    return {
        'activo': config.telegram_activo(),
        'activado': config.env_bool('TELEGRAM_ACTIVO', False),
        'token_configurado': bool(config.telegram_token()),
        'chat_admin': config.telegram_chat_admin() or None,
        'incluir_nombre': config.telegram_incluir_nombre(),
        'agrupar_segundos': config.telegram_agrupar_segundos(),
        'escalar_minutos': round(escalation_seconds() / 60, 2),
        'antigua_minutos': round(notificaciones.ventana_antigua().total_seconds() / 60, 2),
    }


@router.get('/notificaciones')
def ver_notificaciones(limite: int = 100, db: Session = Depends(get_db), _admin=Depends(require_admin)):
    """Configuración de Telegram (sin el token), chat de cada laboratorio y últimos avisos enviados."""
    talleres = db.query(models.Workshop).filter(models.Workshop.is_active.is_(True)).order_by(models.Workshop.name).all()
    locales = dict(db.query(models.Campus.id, models.Campus.name).all())
    nombres = {t.id: t.name for t in db.query(models.Workshop.id, models.Workshop.name)}
    recientes = (db.query(models.Notificacion).order_by(models.Notificacion.id.desc())
                 .limit(max(0, min(limite, 500))).all())
    personas = [{'chat_id': chat, 'nombre': nombre, 'workshop_id': workshop_id,
                 'workshop_name': nombres.get(workshop_id) if workshop_id else None}
                for chat, nombre, workshop_id in notificaciones.destinatarios_personales(db) if nombre]
    por_chat = {p['chat_id']: p['nombre'] for p in personas}
    return {
        **_estado(),
        'laboratorios': [{'id': t.id, 'name': t.name, 'campus_name': locales.get(t.campus_id),
                          'telegram_chat_id': t.telegram_chat_id} for t in talleres],
        # Usuarios con ID de Telegram: reciben en privado las alertas sin validar (todas o las de su laboratorio).
        'personas': personas,
        'recientes': [{'id': n.id, 'tipo': n.tipo, 'destino': n.destino, 'workshop_id': n.workshop_id,
                       'workshop_name': nombres.get(n.workshop_id), 'persona': por_chat.get(n.chat_id),
                       'codigos': n.codigos, 'texto': n.texto,
                       'enviado': n.enviado, 'intentos': n.intentos, 'error': n.error,
                       'created_at': as_utc(n.created_at)} for n in recientes],
    }


@router.put('/workshops/{workshop_id}/telegram')
def guardar_chat(workshop_id: int, payload: ChatTelegram, db: Session = Depends(get_db), admin=Depends(require_admin)):
    """Chat (grupo) de Telegram del laboratorio. Vacío = el laboratorio no recibe avisos."""
    workshop = db.get(models.Workshop, workshop_id)
    if workshop is None or not workshop.is_active:
        raise HTTPException(status_code=404, detail='Laboratorio no encontrado')
    nuevo = (payload.chat_id or '').strip() or None
    if nuevo is not None and not CHAT_VALIDO.match(nuevo):
        raise HTTPException(status_code=400, detail='El chat_id debe ser un número (los grupos empiezan con -) o @canal')
    anterior = workshop.telegram_chat_id
    if anterior == nuevo:
        return {'telegram_chat_id': nuevo}
    workshop.telegram_chat_id = nuevo
    db.commit()
    registrar(db, admin, 'CHAT_TELEGRAM', 'laboratorios',
              f'{workshop.name}: chat de Telegram {anterior or "(ninguno)"} -> {nuevo or "(ninguno)"}')
    return {'telegram_chat_id': nuevo}


def _probar(chat_id: str, destino: str, workshop_id: int | None, quien: str | None) -> dict:
    if not config.telegram_token():
        raise HTTPException(status_code=400, detail='Falta TELEGRAM_BOT_TOKEN en el archivo .env del backend '
                                                    '(después de ponerlo, reinicia el servidor)')
    texto = ('✅ Mensaje de prueba de SafeVision.\n'
             + ('Este grupo recibirá las alertas de EPP del laboratorio.' if destino == 'LABORATORIO'
                else 'Este chat recibirá las alertas que sigan sin validar.')
             + (f'\nEnviado por {quien}.' if quien else ''))
    ok, error = notificaciones.enviar_ahora(chat_id, texto, tipo='PRUEBA', destino=destino, workshop_id=workshop_id)
    if not ok and error and ('chat not found' in error or "can't initiate" in error or 'blocked' in error):
        error += (' · Revisa que el bot esté agregado al grupo y que el número sea el actual (si el grupo pasó a '
                  'supergrupo, empieza con -100).' if destino == 'LABORATORIO'
                  else ' · La persona debe abrir el bot en Telegram y pulsar Iniciar (un bot no puede escribir primero).')
    aviso = None if config.telegram_activo() else ('El mensaje se envió, pero TELEGRAM_ACTIVO está apagado: '
                                                   'las alertas no se enviarán hasta activarlo y reiniciar.')
    return {'ok': ok, 'error': error, 'aviso': aviso if ok else None}


@router.post('/workshops/{workshop_id}/telegram/prueba')
def probar_chat(workshop_id: int, db: Session = Depends(get_db), admin=Depends(require_admin)):
    """Envía un mensaje de prueba al chat del laboratorio y dice si llegó (o el error de Telegram)."""
    workshop = db.get(models.Workshop, workshop_id)
    if workshop is None:
        raise HTTPException(status_code=404, detail='Laboratorio no encontrado')
    if not workshop.telegram_chat_id:
        raise HTTPException(status_code=400, detail='Guarda primero el chat de Telegram del laboratorio')
    return _probar(workshop.telegram_chat_id, 'LABORATORIO', workshop.id, _nombre(admin))


@router.post('/notificaciones/prueba-admin')
def probar_chat_admin(admin=Depends(require_admin)):
    """Mensaje de prueba al chat del administrador (TELEGRAM_CHAT_ADMIN)."""
    chat = config.telegram_chat_admin()
    if not chat:
        raise HTTPException(status_code=400, detail='Falta TELEGRAM_CHAT_ADMIN en el archivo .env del backend')
    return _probar(chat, 'ADMINISTRADOR', None, _nombre(admin))


@router.post('/usuarios/{user_id}/telegram/prueba')
def probar_chat_usuario(user_id: int, db: Session = Depends(get_db), admin=Depends(require_admin)):
    """Mensaje de prueba al Telegram personal de un usuario. Para que llegue, la persona debe haber abierto
    antes el bot y pulsado Iniciar (Telegram no deja que un bot escriba primero)."""
    from app.modules.auth_db.models import User
    usuario = db.get(User, user_id)
    if usuario is None:
        raise HTTPException(status_code=404, detail='Usuario no encontrado')
    if not usuario.telegram_chat_id:
        raise HTTPException(status_code=400, detail='Guarda primero el ID de Telegram del usuario')
    return _probar(usuario.telegram_chat_id, 'PERSONA', None, _nombre(admin))
