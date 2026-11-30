"""Notificaciones por Telegram: las alertas de EPP llegan al celular de los encargados.

- Alerta nueva: al grupo del laboratorio (lab_workshops.telegram_chat_id). Las alertas seguidas del mismo
  laboratorio se agrupan: como máximo un mensaje cada TELEGRAM_AGRUPAR_SEG (30 s). El mensaje se arma al
  enviarse, así incluye las faltas que se sumaron a la alerta mientras tanto (una alerta junta las faltas
  de la misma persona que llegan con segundos de diferencia).
- Alerta sin validar pasado el plazo (SAFEVISION_ESCALAR_MIN, 1 min): al chat del administrador
  (TELEGRAM_CHAT_ADMIN), una sola vez por alerta (lab_incidents.telegram_escalado_en). Una alerta de más de
  TELEGRAM_ANTIGUA_MIN (5 min) se considera antigua y ya no se avisa.
- Inicio y fin de práctica: al grupo del laboratorio.

Solo texto: nunca capturas ni rostros, y el nombre de la persona solo con TELEGRAM_INCLUIR_NOMBRE=true.
Los envíos van en un hilo propio (cola) con timeout de 5 s y un reintento: nunca frenan el análisis de
video ni lanzan excepciones. Sin TELEGRAM_ACTIVO o sin token no se envía nada. Cada envío queda en
lab_notificaciones (Bitácora > Notificaciones).
"""
from __future__ import annotations

import json
import logging
import queue
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from app.core import config

logger = logging.getLogger(__name__)

API = 'https://api.telegram.org'
TIMEOUT_S = 5
LIMITE_TEXTO = 4000  # Telegram admite 4096 caracteres por mensaje
REVISAR_CADA_S = 15  # cada cuánto se buscan alertas sin validar


# --- Envío -------------------------------------------------------------------------------------------

def _post(token: str, chat_id: str, texto: str) -> tuple[bool, str | None]:
    """Una llamada a sendMessage. Devuelve (llegó, error legible). No lanza excepciones."""
    datos = urllib.parse.urlencode({'chat_id': chat_id, 'text': texto, 'disable_web_page_preview': 'true'}).encode()
    pedido = urllib.request.Request(f'{API}/bot{token}/sendMessage', data=datos, method='POST')
    try:
        with urllib.request.urlopen(pedido, timeout=TIMEOUT_S) as respuesta:
            cuerpo = json.loads(respuesta.read().decode('utf-8') or '{}')
        return (True, None) if cuerpo.get('ok') else (False, str(cuerpo.get('description') or 'Respuesta no válida'))
    except urllib.error.HTTPError as error:  # Telegram explica el problema en el cuerpo (chat no encontrado, etc.)
        try:
            detalle = json.loads(error.read().decode('utf-8')).get('description')
        except Exception:  # noqa: BLE001
            detalle = None
        return False, f'HTTP {error.code}: {detalle or error.reason}'
    except Exception as error:  # noqa: BLE001  sin internet, timeout, DNS...
        return False, f'{type(error).__name__}: {error}'


def _enviar_con_reintento(chat_id: str, texto: str) -> tuple[bool, str | None, int]:
    token = config.telegram_token()
    if not token:
        return False, 'Falta TELEGRAM_BOT_TOKEN', 0
    ok, error = _post(token, chat_id, texto)
    if ok:
        return True, None, 1
    time.sleep(1)
    ok, error = _post(token, chat_id, texto)
    return ok, error, 2


def _registrar(tipo: str, destino: str, chat_id: str, texto: str, workshop_id: int | None, codigos: list[str] | None,
               ok: bool, error: str | None, intentos: int) -> None:
    """Guarda el envío en lab_notificaciones. Si falla, solo se anota en el log."""
    try:
        from app.core.database import SessionLocal
        from app.modules.reglas_lab import models
        with SessionLocal() as db:
            db.add(models.Notificacion(
                tipo=tipo, destino=destino, chat_id=str(chat_id)[:64], workshop_id=workshop_id,
                codigos=', '.join(codigos)[:500] if codigos else None, texto=texto[:LIMITE_TEXTO],
                enviado=ok, intentos=intentos, error=(error or '')[:300] or None))
            db.commit()
    except Exception:  # noqa: BLE001
        logger.exception('No se pudo registrar la notificación de Telegram.')


def enviar_ahora(chat_id: str, texto: str, *, tipo: str = 'PRUEBA', destino: str = 'LABORATORIO',
                 workshop_id: int | None = None, codigos: list[str] | None = None) -> tuple[bool, str | None]:
    """Envía en este hilo (con un reintento) y registra el resultado. Para el mensaje de prueba, que muestra
    en pantalla si llegó; los avisos automáticos usan enviar_telegram (en segundo plano)."""
    texto = texto[:LIMITE_TEXTO]
    ok, error, intentos = _enviar_con_reintento(str(chat_id), texto)
    if not ok:
        logger.warning('Telegram: no se pudo enviar a %s (%s intento(s)): %s', chat_id, intentos, error)
    _registrar(tipo, destino, str(chat_id), texto, workshop_id, codigos, ok, error, intentos)
    return ok, error


_cola: queue.Queue = queue.Queue()
_hilo_envio: threading.Thread | None = None
_lock = threading.Lock()


def _trabajar() -> None:
    while True:
        tarea = _cola.get()
        try:
            enviar_ahora(*tarea[0], **tarea[1])
        except Exception:  # noqa: BLE001  un envío fallido nunca detiene la cola
            logger.exception('Telegram: error inesperado al enviar.')
        finally:
            _cola.task_done()


def enviar_telegram(chat_id: str | None, texto: str, **datos) -> bool:
    """Encola el mensaje y vuelve enseguida (el envío va en un hilo propio). Devuelve False si no se
    encoló: Telegram apagado, sin token o sin chat."""
    global _hilo_envio
    if not chat_id or not config.telegram_activo():
        return False
    with _lock:
        if _hilo_envio is None or not _hilo_envio.is_alive():
            _hilo_envio = threading.Thread(target=_trabajar, daemon=True, name='telegram-envio')
            _hilo_envio.start()
    _cola.put(((str(chat_id), texto), datos))
    return True


def esperar_envios(timeout: float = 10.0) -> None:
    """Espera a que la cola termine (pruebas y apagado ordenado)."""
    limite = time.time() + timeout
    while _cola.unfinished_tasks and time.time() < limite:
        time.sleep(0.02)


# --- Textos ------------------------------------------------------------------------------------------

def _hora(valor: datetime | None) -> str:
    if valor is None:
        return '--:--'
    if valor.tzinfo is None:
        valor = valor.replace(tzinfo=timezone.utc)
    return f'{valor.astimezone():%H:%M}'  # hora local del servidor


def _faltas(db, incident) -> list[str]:
    from app.modules.reglas_lab import models
    nombres = dict(db.query(models.SafetyEquipment.id, models.SafetyEquipment.name).all())
    faltas = (db.query(models.IncidentFault).filter_by(incident_id=incident.id)
              .order_by(models.IncidentFault.detected_at, models.IncidentFault.id).all())
    salida: list[str] = []
    for falta in faltas or [None]:
        equipo = falta.equipment_id if falta else incident.equipment_id
        nombre = nombres.get(equipo, equipo) if equipo else incident.title
        if falta is not None and falta.detail:
            nombre = f'{nombre} (mal puesto)'
        if nombre and nombre not in salida:
            salida.append(nombre)
    return salida


def _gravedad(db, incident) -> str:
    from app.modules.reglas_lab import models
    from app.modules.reglas_lab.incidencias.servicio import SEVERITY_ORDER
    gravedades = [f.severity for f in db.query(models.IncidentFault).filter_by(incident_id=incident.id)] or [incident.severity]
    return max(gravedades, key=lambda g: SEVERITY_ORDER.get(g, 0))


def texto_alerta(db, incident) -> str:
    """«⚠️ INC-00123 · Laboratorio de Química · Cámara Mesa 2 / Faltan: Guantes, Lentes · Gravedad: ALTO · 16:42»"""
    lineas = [f'⚠️ {incident.code} · {incident.workshop_name or "Laboratorio"} · {incident.camera_name or "Cámara"}',
              f'Faltan: {", ".join(_faltas(db, incident))} · Gravedad: {_gravedad(db, incident)} · {_hora(incident.occurred_at)}']
    if config.telegram_incluir_nombre() and incident.persona_nombre:
        lineas.append(f'Persona: {incident.persona_nombre}')
    return '\n'.join(lineas)


def texto_alertas(db, incidents: list) -> str:
    """Una alerta: su texto. Varias del mismo laboratorio: un solo mensaje con una línea por alerta."""
    if len(incidents) == 1:
        return texto_alerta(db, incidents[0]) + '\nValide la alerta en SafeVision.'
    lineas = [f'⚠️ {len(incidents)} alertas nuevas · {incidents[0].workshop_name or "Laboratorio"}']
    for incident in incidents:
        linea = (f'• {incident.code} · {incident.camera_name or "Cámara"} · {", ".join(_faltas(db, incident))}'
                 f' · {_gravedad(db, incident)} · {_hora(incident.occurred_at)}')
        if config.telegram_incluir_nombre() and incident.persona_nombre:
            linea += f' · {incident.persona_nombre}'
        lineas.append(linea)
    lineas.append('Valide las alertas en SafeVision.')
    return '\n'.join(lineas)


# --- Alertas nuevas (agrupadas por laboratorio) -------------------------------------------------------

class _Grupo:
    def __init__(self):
        self.pendientes: list[int] = []
        self.ultimo_envio = 0.0
        self.timer: threading.Timer | None = None


_grupos: dict[int, _Grupo] = {}
_grupos_lock = threading.Lock()
ESPERA_MINIMA_S = 5.0  # la primera alerta espera un poco: así incluye las faltas que se suman enseguida


def alerta_nueva(workshop_id: int, incident_id: int) -> None:
    """Llamar al crear una alerta del sistema. Agenda el envío al grupo del laboratorio. No lanza excepciones."""
    try:
        if not config.telegram_activo():
            return
        with _grupos_lock:
            grupo = _grupos.setdefault(workshop_id, _Grupo())
            if incident_id not in grupo.pendientes:
                grupo.pendientes.append(incident_id)
            if grupo.timer is None:
                transcurrido = time.time() - grupo.ultimo_envio
                espera = max(ESPERA_MINIMA_S, config.telegram_agrupar_segundos() - transcurrido)
                grupo.timer = threading.Timer(espera, vaciar_laboratorio, args=(workshop_id,))
                grupo.timer.daemon = True
                grupo.timer.start()
    except Exception:  # noqa: BLE001
        logger.exception('Telegram: no se pudo agendar el aviso de la alerta %s.', incident_id)


def vaciar_laboratorio(workshop_id: int) -> bool:
    """Envía en un solo mensaje las alertas pendientes del laboratorio (las que siguen sin validar)."""
    with _grupos_lock:
        grupo = _grupos.get(workshop_id)
        if grupo is None:
            return False
        ids, grupo.pendientes = grupo.pendientes, []
        if grupo.timer is not None:
            grupo.timer.cancel()
        grupo.timer = None
        grupo.ultimo_envio = time.time()
    if not ids:
        return False
    try:
        from app.core.database import SessionLocal
        from app.modules.reglas_lab import models
        with SessionLocal() as db:
            workshop = db.get(models.Workshop, workshop_id)
            chat = workshop.telegram_chat_id if workshop else None
            if not chat:
                return False
            incidents = [i for i in db.query(models.Incident).filter(models.Incident.id.in_(ids))
                         .order_by(models.Incident.occurred_at, models.Incident.id)
                         if i.status == 'PENDIENTE']  # ya validada en estos segundos: no hace falta avisar
            if not incidents:
                return False
            texto = texto_alertas(db, incidents)
            codigos = [i.code for i in incidents]
        return enviar_telegram(chat, texto, tipo='ALERTA', destino='LABORATORIO', workshop_id=workshop_id, codigos=codigos)
    except Exception:  # noqa: BLE001
        logger.exception('Telegram: no se pudo preparar el aviso del laboratorio %s.', workshop_id)
        return False


def cancelar_pendientes() -> None:
    """Descarta los envíos agendados (pruebas)."""
    with _grupos_lock:
        for grupo in _grupos.values():
            if grupo.timer is not None:
                grupo.timer.cancel()
        _grupos.clear()


# --- Alertas sin validar: aviso al administrador -----------------------------------------------------

def destinatarios_personales(db) -> list[tuple[str, str | None, int | None]]:
    """Quién recibe en privado las alertas sin validar: (chat_id, nombre, laboratorio o None = todos).
    El chat de TELEGRAM_CHAT_ADMIN y cada administrador activo con ID de Telegram reciben las de todos los
    laboratorios; cada encargado activo con ID de Telegram, solo las de su laboratorio."""
    from sqlalchemy import or_
    from app.modules.auth_db.models import User, UserRole
    lista: list[tuple[str, str | None, int | None]] = []
    if config.telegram_chat_admin():
        lista.append((config.telegram_chat_admin(), None, None))
    usuarios = (db.query(User).filter(User.telegram_chat_id.isnot(None), User.telegram_chat_id != '',
                                      or_(User.is_active.is_(True), User.is_active.is_(None)))
                .order_by(User.id).all())
    for usuario in usuarios:
        if usuario.role == UserRole.ADMINISTRADOR:
            lista.append((usuario.telegram_chat_id, usuario.full_name, None))
        elif usuario.workshop_id:
            lista.append((usuario.telegram_chat_id, usuario.full_name, usuario.workshop_id))
    return lista


def _texto_sin_validar(alertas: list) -> str:
    from app.modules.reglas_lab.incidencias.servicio import escalation_seconds
    minutos = max(1, round(escalation_seconds() / 60))
    lineas = [f'⏰ {len(alertas)} alertas sin validar hace más de {minutos} min:' if len(alertas) > 1
              else f'⏰ Alerta sin validar hace más de {minutos} min:']
    lineas += [f'• {i.code} · {i.workshop_name or "Laboratorio"} · {_hora(i.occurred_at)}' for i in alertas]
    lineas.append('Revise la validación en SafeVision.')
    return '\n'.join(lineas)


def revisar_sin_validar(db, ahora: datetime | None = None) -> list[str]:
    """Avisa en privado de las alertas pendientes que superaron el plazo y aún no se avisaron (ver
    destinatarios_personales). Un mensaje por persona con sus alertas; cada alerta se avisa una vez, aunque a
    nadie le corresponda (así no se acumula). Devuelve los códigos avisados."""
    from app.modules.reglas_lab import models
    from app.modules.reglas_lab.incidencias.servicio import escalation_seconds
    if not config.telegram_activo():
        return []
    destinatarios = destinatarios_personales(db)
    if not destinatarios:
        return []
    ahora = ahora or datetime.now(timezone.utc)
    limite = (ahora - timedelta(seconds=escalation_seconds())).replace(tzinfo=None)
    desde = (ahora - ventana_antigua()).replace(tzinfo=None)
    vencidas = (db.query(models.Incident)
                .filter(models.Incident.status == 'PENDIENTE', models.Incident.telegram_escalado_en.is_(None),
                        models.Incident.occurred_at <= limite, models.Incident.occurred_at >= desde)
                .order_by(models.Incident.occurred_at).all())
    if not vencidas:
        return []
    for incident in vencidas:
        incident.telegram_escalado_en = ahora
    db.commit()
    enviados: set[str] = set()  # un mismo chat (p. ej. el .env y el usuario administrador) recibe un solo mensaje
    for chat, nombre, workshop_id in destinatarios:
        if chat in enviados:
            continue
        suyas = [i for i in vencidas if workshop_id is None or i.workshop_id == workshop_id]
        if not suyas:
            continue
        enviados.add(chat)
        enviar_telegram(chat, _texto_sin_validar(suyas), tipo='SIN_VALIDAR',
                        destino='ADMINISTRADOR' if nombre is None else 'PERSONA',
                        workshop_id=workshop_id, codigos=[i.code for i in suyas])
    return [i.code for i in vencidas]


def ventana_antigua() -> timedelta:
    """Antigüedad a partir de la cual una alerta sin aviso ya no se avisa (TELEGRAM_ANTIGUA_MIN, 5 min). Siempre
    deja al menos un minuto tras el plazo de aviso, para que el vigilante alcance a verla."""
    from app.modules.reglas_lab.incidencias.servicio import escalation_seconds
    return timedelta(seconds=max(config.telegram_antigua_minutos() * 60, escalation_seconds() + 60))


_vigilante: threading.Thread | None = None


def iniciar_vigilante() -> None:
    """Hilo que cada REVISAR_CADA_S busca alertas sin validar. Si Telegram está apagado no hace nada."""
    global _vigilante
    if _vigilante is not None and _vigilante.is_alive():
        return

    def bucle():
        from app.core.database import SessionLocal
        while True:
            time.sleep(REVISAR_CADA_S)
            if not config.telegram_activo():
                continue
            try:
                with SessionLocal() as db:
                    revisar_sin_validar(db)
            except Exception:  # noqa: BLE001  el vigilante nunca se detiene por un error
                logger.exception('Telegram: no se pudo revisar las alertas sin validar.')

    _vigilante = threading.Thread(target=bucle, daemon=True, name='telegram-sin-validar')
    _vigilante.start()


# --- Prácticas ---------------------------------------------------------------------------------------

def aviso_practica(workshop_id: int, iniciada: bool, codigo: str, usuario: str | None) -> None:
    """Aviso al grupo del laboratorio al iniciar o finalizar una práctica. No lanza excepciones."""
    try:
        if not config.telegram_activo():
            return
        from app.core.database import SessionLocal
        from app.modules.reglas_lab import models
        with SessionLocal() as db:
            workshop = db.get(models.Workshop, workshop_id)
            if workshop is None or not workshop.telegram_chat_id:
                return
            hora = _hora(datetime.now(timezone.utc))
            texto = (f'{"▶️ Práctica iniciada" if iniciada else "⏹️ Práctica finalizada"} · {workshop.name} · {hora}\n'
                     f'{codigo}' + (f' · {usuario}' if usuario else ''))
            enviar_telegram(workshop.telegram_chat_id, texto, tipo='PRACTICA', destino='LABORATORIO', workshop_id=workshop_id)
    except Exception:  # noqa: BLE001
        logger.exception('Telegram: no se pudo avisar la práctica del laboratorio %s.', workshop_id)
