"""Rutas de prácticas: iniciar y finalizar la práctica de un laboratorio (análisis de sus cámaras y
sesión guardada), estado en curso y listado de prácticas registradas.

Las URL no cambian: todas cuelgan de /modules/reglas_lab (ver reglas_lab/router.py)."""
from datetime import datetime, timezone

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.bitacora import registrar
from app.core.permisos import allowed_workshop_ids
from app.modules.auth_db.dependencies import get_current_user
from app.modules.reglas_lab import models
from app.modules.reglas_lab.comun import ensure_can_manage, ensure_workshop_access, get_db

router = APIRouter()


class Participantes(BaseModel):
    persona_ids: list[int] = Field(default_factory=list)


class Verificacion(BaseModel):
    """Verificación manual de una regla que la cámara no detecta."""
    equipment_id: str = Field(min_length=1, max_length=80)
    cumple: bool
    persona_id: int | None = None  # quién no cumple (solo con cumple=False)
    observacion: str | None = Field(default=None, max_length=300)


def _nombre(user) -> str | None:
    return getattr(user, 'full_name', None) or getattr(user, 'username', None)


# --------------------------------------------------------------------- monitoreo
def _workshop_for_monitoring(db: Session, workshop_id: int, current_user) -> models.Workshop:
    ensure_can_manage(current_user)
    workshop = db.query(models.Workshop).filter_by(id=workshop_id, is_active=True).first()
    if not workshop:
        raise HTTPException(status_code=404, detail='Taller no encontrado')
    ensure_workshop_access(workshop, current_user)
    return workshop


@router.post('/workshops/{workshop_id}/monitoring/start')
def start_monitoring(workshop_id: int, payload: Participantes | None = Body(default=None),
                     db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Inicia la práctica: analiza todas las cámaras del taller aunque nadie mire el video.
    `persona_ids`: las personas que participan (el reconocimiento facial busca solo entre ellas).
    Las incidencias anteriores se conservan siempre: lo ocurrido en el laboratorio no se borra."""
    from app.modules.reglas_lab.practicas import monitoreo, participantes, sesiones
    workshop = _workshop_for_monitoring(db, workshop_id, current_user)
    already_open = sesiones.open_session_for(db, workshop_id) is not None
    session = sesiones.start_session(db, workshop, current_user.id)  # antes del análisis: las alertas ya la usan
    if payload and payload.persona_ids:
        nuevos = participantes.agregar_participantes(db, session, payload.persona_ids, _nombre(current_user),
                                                     al_iniciar=not already_open)
        db.commit()
        if nuevos:
            registrar(db, current_user, 'PARTICIPANTES_PRACTICA', 'practicas',
                      f'{session.code}: {len(nuevos)} participante(s): ' + ', '.join(p.persona_nombre for p in nuevos))
    cameras = monitoreo.start_workshop(db, workshop_id)
    if not already_open:
        registrar(db, current_user, 'INICIAR_PRACTICA', 'practicas', f'{session.code} en {workshop.name}')
        from app.core import notificaciones
        notificaciones.aviso_practica(workshop_id, True, session.code, _nombre(current_user))
    return {'workshop_id': workshop_id, 'cameras': cameras,
            'session': _session_payload(db, session)}


@router.post('/workshops/{workshop_id}/monitoring/stop')
def stop_monitoring(workshop_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    from app.modules.reglas_lab.practicas import monitoreo, sesiones
    workshop = _workshop_for_monitoring(db, workshop_id, current_user)
    cameras = monitoreo.stop_workshop(db, workshop_id)
    session = sesiones.end_session(db, workshop_id, current_user.id)
    if session is not None:
        registrar(db, current_user, 'FINALIZAR_PRACTICA', 'practicas', f'{session.code} en {workshop.name}')
        from app.core import notificaciones
        notificaciones.aviso_practica(workshop_id, False, session.code, _nombre(current_user))
    return {'workshop_id': workshop_id, 'cameras': cameras,
            'session': _session_payload(db, session) if session else None}


@router.get('/workshops/{workshop_id}/monitoring')
def monitoring_status(workshop_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    from app.modules.reglas_lab.practicas import monitoreo
    workshop = db.query(models.Workshop).filter_by(id=workshop_id, is_active=True).first()
    if not workshop:
        raise HTTPException(status_code=404, detail='Taller no encontrado')
    ensure_workshop_access(workshop, current_user)
    from app.modules.reglas_lab.practicas.sesiones import open_session_for
    session = open_session_for(db, workshop_id)
    return {'workshop_id': workshop_id, 'active': monitoreo.is_active(workshop_id),
            'cameras': monitoreo.workshop_status(db, workshop_id),
            'session': _session_payload(db, session) if session else None}


def _session_payload(db: Session, session: models.PracticeSession) -> dict:
    from app.modules.reglas_lab.practicas import sesiones
    stats = sesiones.session_stats(db, [session.id])[session.id]
    return sesiones.session_response(session, stats, sesiones.user_names(db, [session]))


@router.get('/sessions')
def list_sessions(
    workshop_id: int | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Prácticas registradas (las más recientes primero), con sus alertas por estado.
    Con start/end: las que se solapan con ese periodo. El encargado ve solo su laboratorio."""
    from app.modules.reglas_lab.practicas import sesiones
    query = db.query(models.PracticeSession)
    allowed = allowed_workshop_ids(current_user)
    if allowed is not None:
        query = query.filter(models.PracticeSession.workshop_id.in_(allowed or {-1}))
    if workshop_id is not None:
        query = query.filter(models.PracticeSession.workshop_id == workshop_id)
    if start is not None:
        start_utc = start.astimezone(timezone.utc).replace(tzinfo=None) if start.tzinfo else start
        query = query.filter((models.PracticeSession.ended_at.is_(None)) | (models.PracticeSession.ended_at > start_utc))
    if end is not None:
        end_utc = end.astimezone(timezone.utc).replace(tzinfo=None) if end.tzinfo else end
        query = query.filter(models.PracticeSession.started_at < end_utc)
    rows = query.order_by(models.PracticeSession.started_at.desc()).limit(500).all()
    stats = sesiones.session_stats(db, [row.id for row in rows])
    names = sesiones.user_names(db, rows)
    return [sesiones.session_response(row, stats[row.id], names) for row in rows]


@router.get('/sessions/{session_id}/rules')
def session_rules(session_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Reglas que se aplicaron en la práctica (lab_practice_rules), cada una con las faltas e incidencias que
    la incumplieron. Si las reglas cambiaron durante la práctica, aparece cada versión con su vigencia."""
    from sqlalchemy import func
    from app.modules.reglas_lab.comun import as_utc
    from app.modules.reglas_lab.reportes.reporte import CONFIRMED, DISCARDED
    session = db.get(models.PracticeSession, session_id)
    allowed = allowed_workshop_ids(current_user)
    if session is None or (allowed is not None and session.workshop_id not in allowed):
        raise HTTPException(status_code=404, detail='Práctica no encontrada')
    rows = (db.query(models.PracticeRule).filter_by(session_id=session_id)
            .order_by(models.PracticeRule.version, models.PracticeRule.equipment_id).all())
    faltas = dict(db.query(models.IncidentFault.practice_rule_id, func.count())
                  .filter(models.IncidentFault.practice_rule_id.in_([r.id for r in rows] or [-1]))
                  .group_by(models.IncidentFault.practice_rule_id).all())
    alertas: dict[int, dict] = {}
    for rule_id, status, count in (
            db.query(models.IncidentFault.practice_rule_id, models.Incident.status, func.count(func.distinct(models.Incident.id)))
            .join(models.Incident, models.Incident.id == models.IncidentFault.incident_id)
            .filter(models.IncidentFault.practice_rule_id.in_([r.id for r in rows] or [-1]))
            .group_by(models.IncidentFault.practice_rule_id, models.Incident.status).all()):
        item = alertas.setdefault(rule_id, {'alerts': 0, 'confirmed': 0, 'discarded': 0})
        item['alerts'] += count
        item['confirmed'] += count if status in CONFIRMED else 0
        item['discarded'] += count if status in DISCARDED else 0
    return [{
        'id': r.id, 'version': r.version, 'since': as_utc(r.since), 'until': as_utc(r.until),
        'equipment_id': r.equipment_id, 'equipment_name': r.equipment_name, 'rule_code': r.rule_code,
        'severity': r.severity, 'manual_verification': r.manual_verification,
        'protocolo': ({'id': r.protocol_id, 'archivo': r.protocol_file, 'sha256': r.protocol_sha256}
                      if r.protocol_id else None),
        'pagina': r.source_page, 'texto': r.source_text,
        'faults': faltas.get(r.id, 0), **alertas.get(r.id, {'alerts': 0, 'confirmed': 0, 'discarded': 0}),
    } for r in rows]


def _sesion_visible(db: Session, session_id: int, current_user, abierta: bool = False) -> models.PracticeSession:
    session = db.get(models.PracticeSession, session_id)
    allowed = allowed_workshop_ids(current_user)
    if session is None or (allowed is not None and session.workshop_id not in allowed):
        raise HTTPException(status_code=404, detail='Práctica no encontrada')
    if abierta:
        ensure_can_manage(current_user)
        if session.ended_at is not None:
            raise HTTPException(status_code=409, detail='La práctica ya terminó')
    return session


@router.get('/sessions/{session_id}/participantes')
def listar_participantes(session_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Personas que participan (o participaron) en la práctica, con sus alertas en ella."""
    from sqlalchemy import func
    from app.modules.reglas_lab.practicas import participantes
    _sesion_visible(db, session_id, current_user)
    alertas = dict(db.query(models.Incident.persona_id, func.count())
                   .filter(models.Incident.session_id == session_id, models.Incident.persona_id.isnot(None))
                   .group_by(models.Incident.persona_id).all())
    return [{**participantes.salida_participante(p), 'alertas': alertas.get(p.persona_id, 0)}
            for p in participantes.participantes(db, session_id)]


@router.post('/sessions/{session_id}/participantes')
def agregar_participantes(session_id: int, payload: Participantes, db: Session = Depends(get_db),
                          current_user=Depends(get_current_user)):
    """Agrega participantes con la práctica en curso (p. ej. alguien que llegó tarde)."""
    from app.modules.reglas_lab.practicas import monitoreo, participantes
    session = _sesion_visible(db, session_id, current_user, abierta=True)
    nuevos = participantes.agregar_participantes(db, session, payload.persona_ids, _nombre(current_user), al_iniciar=False)
    db.commit()
    if nuevos:
        monitoreo.refresh_identity(db, session.workshop_id)
        registrar(db, current_user, 'PARTICIPANTES_PRACTICA', 'practicas',
                  f'{session.code}: agregó ' + ', '.join(p.persona_nombre for p in nuevos))
    return [participantes.salida_participante(p) for p in participantes.participantes(db, session_id)]


@router.delete('/sessions/{session_id}/participantes/{persona_id}')
def quitar_participante(session_id: int, persona_id: int, db: Session = Depends(get_db),
                        current_user=Depends(get_current_user)):
    """Quita a alguien listado por error. No se puede si ya tiene alertas en la práctica."""
    from app.modules.reglas_lab.practicas import monitoreo
    session = _sesion_visible(db, session_id, current_user, abierta=True)
    fila = db.query(models.PracticeParticipant).filter_by(session_id=session_id, persona_id=persona_id).first()
    if fila is None:
        raise HTTPException(status_code=404, detail='No participa en esta práctica')
    if db.query(models.Incident).filter_by(session_id=session_id, persona_id=persona_id).first():
        raise HTTPException(status_code=409, detail='Tiene alertas en esta práctica: su participación se conserva')
    nombre = fila.persona_nombre
    db.delete(fila)
    db.commit()
    monitoreo.refresh_identity(db, session.workshop_id)
    registrar(db, current_user, 'PARTICIPANTES_PRACTICA', 'practicas', f'{session.code}: quitó a {nombre}')
    return {'ok': True}


@router.get('/sessions/{session_id}/verificaciones')
def listar_verificaciones(session_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Reglas que revisa el encargado (la cámara no las detecta) y lo que se verificó de cada una."""
    from app.modules.reglas_lab.comun import as_utc
    _sesion_visible(db, session_id, current_user)
    reglas = (db.query(models.PracticeRule)
              .filter(models.PracticeRule.session_id == session_id, models.PracticeRule.manual_verification.is_(True))
              .order_by(models.PracticeRule.version.desc()).all())
    vigentes: dict[str, models.PracticeRule] = {}
    for regla in reglas:  # la última versión de cada EPP
        vigentes.setdefault(regla.equipment_id, regla)
    hechas = (db.query(models.PracticeCheck).filter_by(session_id=session_id)
              .order_by(models.PracticeCheck.verified_at).all())
    return [{
        'equipment_id': regla.equipment_id, 'equipment_name': regla.equipment_name, 'rule_code': regla.rule_code,
        'severity': regla.severity, 'practice_rule_id': regla.id, 'vigente': regla.until is None,
        'verificaciones': [{'id': v.id, 'cumple': v.cumple, 'persona_id': v.persona_id, 'persona_nombre': v.persona_nombre,
                            'observacion': v.observacion, 'incident_id': v.incident_id,
                            'verificado_por': v.verified_by_name, 'verificado_en': as_utc(v.verified_at)}
                           for v in hechas if v.equipment_id == regla.equipment_id],
    } for regla in sorted(vigentes.values(), key=lambda r: r.equipment_name or r.equipment_id)]


@router.post('/sessions/{session_id}/verificaciones', status_code=201)
def verificar(session_id: int, payload: Verificacion, db: Session = Depends(get_db),
              current_user=Depends(get_current_user)):
    """Registra la verificación manual. Un incumplimiento crea la incidencia (ya confirmada por quien la
    vio) enlazada a la regla de la práctica y a la persona, como las que detecta la cámara."""
    from app.core import events
    from app.modules.reglas_lab.incidencias.servicio import asignar_codigo, new_incident_code
    from app.modules.reglas_lab.practicas.sesiones import regla_de_practica
    session = _sesion_visible(db, session_id, current_user, abierta=True)
    regla_id = regla_de_practica(db, session_id, payload.equipment_id)
    regla = db.get(models.PracticeRule, regla_id) if regla_id else None
    if regla is None or not regla.manual_verification:
        raise HTTPException(status_code=400, detail='Esa regla no se exige en la práctica o la cámara ya la detecta')
    persona = None
    if not payload.cumple:
        if payload.persona_id is None:
            raise HTTPException(status_code=400, detail='Indica quién no cumple')
        persona = db.query(models.PracticeParticipant).filter_by(session_id=session_id,
                                                                 persona_id=payload.persona_id).first()
        if persona is None:
            raise HTTPException(status_code=400, detail='Esa persona no participa en la práctica')
    now = datetime.now(timezone.utc)
    observacion = (payload.observacion or '').strip() or None
    incidente = None
    if persona is not None:
        camara = (db.query(models.WorkshopCamera.camera_id).filter_by(workshop_id=session.workshop_id)
                  .order_by(models.WorkshopCamera.camera_id).first())
        if camara is None:
            raise HTTPException(status_code=409, detail='El laboratorio no tiene cámaras: no se puede registrar la incidencia')
        nombre_regla = regla.equipment_name or regla.equipment_id
        incidente = models.Incident(
            code=new_incident_code(now), workshop_id=session.workshop_id, camera_id=camara[0],
            workshop_name=session.workshop_name, laboratory_type=session.laboratory_type,
            equipment_id=regla.equipment_id, title=f'Sin {nombre_regla} (verificación manual)',
            description=observacion or f'{persona.persona_nombre} no cumple: {nombre_regla}',
            severity=regla.severity, status='CONFIRMADA', occurred_at=now, created_by=current_user.id,
            rule_code=regla.rule_code, session_id=session_id, practice_rule_id=regla.id,
            persona_id=persona.persona_id, persona_nombre=persona.persona_nombre, identidad_metodo='manual',
            reviewed_by=current_user.id, reviewed_at=now, review_reason='Verificación manual del encargado',
        )
        db.add(incidente)
        asignar_codigo(db, incidente)
        db.add(models.IncidentFault(incident_id=incidente.id, equipment_id=regla.equipment_id, rule_code=regla.rule_code,
                                    severity=regla.severity, practice_rule_id=regla.id, detected_at=now))
    db.add(models.PracticeCheck(
        session_id=session_id, practice_rule_id=regla.id, equipment_id=regla.equipment_id, cumple=payload.cumple,
        persona_id=persona.persona_id if persona else None, persona_nombre=persona.persona_nombre if persona else None,
        observacion=observacion, incident_id=incidente.id if incidente else None,
        verified_by=current_user.id, verified_by_name=_nombre(current_user), verified_at=now))
    db.commit()
    if incidente is not None:
        events.notify('incidents')
    registrar(db, current_user, 'VERIFICAR_REGLA', 'practicas',
              f'{session.code}: {regla.equipment_name or regla.equipment_id}: '
              + ('todos cumplen' if payload.cumple else f'{persona.persona_nombre} no cumple ({incidente.code})'))
    return {'ok': True, 'incident_code': incidente.code if incidente else None}
