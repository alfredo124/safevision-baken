"""Sesiones de práctica: lo ocurrido en cada laboratorio queda guardado por práctica.

- "Iniciar práctica" abre una sesión (si ya hay una abierta en ese laboratorio, se sigue usando).
- Cada incidencia guarda la sesión abierta de su laboratorio (incidencias/servicio.py, record_system_fault).
- "Finalizar práctica" la cierra con la hora y el usuario.
- Cada sesión guarda una copia de las reglas de EPP exigidas (rules_snapshot), y una versión nueva si se
  cambian con la práctica en curso. Así el reporte de un periodo pasado muestra lo que se exigía entonces.
  Cada versión cita también el protocolo en PDF vigente (id, archivo, versión y SHA-256), que se conserva.
- Al arrancar el servidor, una sesión que quedó abierta se RETOMA si el servidor estuvo apagado poco tiempo
  (un reinicio: solo el botón de la práctica la inicia y la finaliza). Si estuvo apagado más de
  config.practica_reanudar_minutos(), se cierra como INTERRUMPIDA: su fin es la última actividad conocida.
  El tiempo apagado se sabe por el latido del servidor (app/core/latido.py).
"""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.modules.reglas_lab import models

FINALIZADA = 'FINALIZADA'
INTERRUMPIDA = 'INTERRUMPIDA'


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def open_session_for(db: Session, workshop_id: int) -> models.PracticeSession | None:
    return (db.query(models.PracticeSession)
            .filter(models.PracticeSession.workshop_id == workshop_id, models.PracticeSession.ended_at.is_(None))
            .order_by(models.PracticeSession.id.desc()).first())


def current_rules(db: Session, workshop_id: int) -> list[dict]:
    """Reglas de EPP vigentes del laboratorio, con el nombre del equipo y el código y la gravedad efectivos
    (los del reglamento o, si faltan, los del catálogo). Es lo que se copia en cada práctica."""
    rows = (
        db.query(models.WorkshopEquipmentRule, models.SafetyEquipment)
        .join(models.SafetyEquipment, models.SafetyEquipment.id == models.WorkshopEquipmentRule.equipment_id)
        .filter(models.WorkshopEquipmentRule.workshop_id == workshop_id,
                models.WorkshopEquipmentRule.is_required.is_(True))
        .order_by(models.WorkshopEquipmentRule.equipment_id)
        .all()
    )
    return [{
        'equipment_id': equipment.id,
        'name': equipment.name,
        'rule_code': rule.rule_code or equipment.missing_code,
        'severity': rule.severity or equipment.impact,
        'manual_verification': not equipment.model_class,  # sin detector: la revisa el encargado
        # Respaldo: protocolo aplicado y dónde lo dice (sin página: agregada a mano; sin protocolo: ninguno).
        'protocol_id': rule.protocol_id,
        'pagina': rule.source_page if rule.protocol_id else None,
        'texto': rule.source_text if rule.protocol_id else None,
    } for rule, equipment in rows]


def current_protocol(db: Session, workshop_id: int) -> dict | None:
    """Protocolo en PDF vigente del laboratorio (el documento que respalda sus reglas), sin el archivo."""
    protocol = (db.query(models.WorkshopProtocol)
                .filter(models.WorkshopProtocol.workshop_id == workshop_id,
                        models.WorkshopProtocol.applied_at.isnot(None),
                        models.WorkshopProtocol.replaced_at.is_(None))
                .order_by(models.WorkshopProtocol.applied_at.desc(), models.WorkshopProtocol.id.desc()).first())
    if protocol is None:
        return None
    return {'id': protocol.id, 'archivo': protocol.filename, 'version': protocol.version, 'sha256': protocol.sha256}


def record_rules(db: Session, session: models.PracticeSession, now: datetime | None = None) -> bool:
    """Añade a la sesión la versión vigente de las reglas (y del protocolo que las respalda) si es distinta
    de la última guardada. No hace commit. Devuelve True si añadió una versión."""
    rules = current_rules(db, session.workshop_id)
    protocol = current_protocol(db, session.workshop_id)
    versions = list(session.rules_snapshot or [])
    if versions and versions[-1].get('rules') == rules and versions[-1].get('protocolo') == protocol:
        return False
    now = now or datetime.now(timezone.utc)
    versions.append({'since': now.isoformat(), 'rules': rules, 'protocolo': protocol})
    session.rules_snapshot = versions  # se reasigna la lista: SQLAlchemy no detecta cambios dentro del JSON
    if session.id is None:
        db.add(session)
        db.flush()
    _guardar_filas(db, session.id, len(versions), now, None, rules, protocol, cerrar_anteriores=True)
    return True


def _guardar_filas(db: Session, session_id: int, version: int, since: datetime, until: datetime | None,
                   rules: list[dict], protocol: dict | None, cerrar_anteriores: bool = False) -> None:
    """Las reglas de una versión como filas de lab_practice_rules (cierra las vigentes si se pide)."""
    if cerrar_anteriores:
        (db.query(models.PracticeRule)
         .filter(models.PracticeRule.session_id == session_id, models.PracticeRule.until.is_(None))
         .update({'until': since}, synchronize_session=False))
    db.add_all(models.PracticeRule(
        session_id=session_id, version=version, since=since, until=until,
        equipment_id=rule['equipment_id'], equipment_name=rule.get('name'), rule_code=rule.get('rule_code'),
        severity=rule.get('severity') or 'MEDIO', manual_verification=bool(rule.get('manual_verification')),
        protocol_id=rule.get('protocol_id', protocol['id'] if protocol and rule.get('pagina') else None),
        protocol_file=protocol['archivo'] if protocol else None,
        protocol_sha256=protocol['sha256'] if protocol else None,
        protocol_version=protocol.get('version') if protocol else None,
        source_page=rule.get('pagina'), source_text=rule.get('texto'),
    ) for rule in rules)
    db.flush()


def regla_de_practica(db: Session, session_id: int | None, equipment_id: str | None) -> int | None:
    """Id de la regla vigente de la práctica para ese EPP (la que se incumple en una falta nueva)."""
    if session_id is None or equipment_id is None:
        return None
    return (db.query(models.PracticeRule.id)
            .filter(models.PracticeRule.session_id == session_id, models.PracticeRule.equipment_id == equipment_id,
                    models.PracticeRule.until.is_(None))
            .order_by(models.PracticeRule.version.desc()).scalar())


def completar_reglas_de_practicas(db: Session) -> None:
    """Prácticas anteriores a lab_practice_rules: crea sus filas desde la copia JSON y enlaza sus faltas
    a la regla que estaba vigente al detectarlas. Se puede ejecutar varias veces (solo completa lo que falta)."""
    con_filas = {sid for (sid,) in db.query(models.PracticeRule.session_id).distinct()}
    pendientes = [s for s in db.query(models.PracticeSession).filter(models.PracticeSession.rules_snapshot.isnot(None))
                  if s.id not in con_filas and s.rules_snapshot]
    for session in pendientes:
        versiones = session.rules_snapshot
        for numero, version in enumerate(versiones, start=1):
            since = _utc(datetime.fromisoformat(version['since']))
            if numero < len(versiones):
                until = _utc(datetime.fromisoformat(versiones[numero]['since']))
            else:
                until = _utc(session.ended_at)
            _guardar_filas(db, session.id, numero, since, until, version.get('rules', []), version.get('protocolo'))

    # Faltas sin regla enlazada: la del mismo EPP vigente en ese momento de su práctica.
    faltas = (db.query(models.IncidentFault, models.Incident.session_id)
              .join(models.Incident, models.Incident.id == models.IncidentFault.incident_id)
              .filter(models.IncidentFault.practice_rule_id.is_(None), models.Incident.session_id.isnot(None),
                      models.IncidentFault.equipment_id.isnot(None)).all())
    reglas: dict[int, list[models.PracticeRule]] = {}
    for fault, session_id in faltas:
        if session_id not in reglas:
            reglas[session_id] = db.query(models.PracticeRule).filter_by(session_id=session_id).all()
        momento = _utc(fault.detected_at)
        candidatas = [r for r in reglas[session_id] if r.equipment_id == fault.equipment_id
                      and _utc(r.since) <= momento and (r.until is None or momento < _utc(r.until))]
        if not candidatas:  # detectada justo antes de la primera versión: la primera de ese EPP
            candidatas = sorted((r for r in reglas[session_id] if r.equipment_id == fault.equipment_id),
                                key=lambda r: r.version)[:1]
        if candidatas:
            fault.practice_rule_id = max(candidatas, key=lambda r: r.version).id
    # La alerta apunta a la regla de su primera falta.
    for incident in (db.query(models.Incident)
                     .filter(models.Incident.practice_rule_id.is_(None), models.Incident.session_id.isnot(None))):
        primera = (db.query(models.IncidentFault.practice_rule_id)
                   .filter(models.IncidentFault.incident_id == incident.id, models.IncidentFault.practice_rule_id.isnot(None))
                   .order_by(models.IncidentFault.detected_at, models.IncidentFault.id).first())
        if primera:
            incident.practice_rule_id = primera[0]
        elif incident.equipment_id:
            reglas_sesion = db.query(models.PracticeRule).filter_by(
                session_id=incident.session_id, equipment_id=incident.equipment_id).order_by(models.PracticeRule.version).all()
            momento = _utc(incident.occurred_at)
            vigentes = [r for r in reglas_sesion if _utc(r.since) <= momento and (r.until is None or momento < _utc(r.until))]
            elegida = (vigentes or reglas_sesion[:1])
            if elegida:
                incident.practice_rule_id = elegida[-1].id
    # Filas creadas antes de guardar la versión del protocolo.
    for regla in db.query(models.PracticeRule).filter(models.PracticeRule.protocol_id.isnot(None),
                                                      models.PracticeRule.protocol_version.is_(None)):
        protocolo = db.get(models.WorkshopProtocol, regla.protocol_id)
        if protocolo is not None and protocolo.version:
            regla.protocol_version = protocolo.version
    db.commit()


def start_session(db: Session, workshop: models.Workshop, user_id: int | None) -> models.PracticeSession:
    """Abre la sesión del laboratorio o devuelve la que ya está abierta."""
    session = open_session_for(db, workshop.id)
    if session is not None:
        return session
    now = datetime.now(timezone.utc)
    campus = db.get(models.Campus, workshop.campus_id) if workshop.campus_id else None
    session = models.PracticeSession(
        code=f'SES-{now.astimezone():%Y%m%d}-{uuid4().hex[:6].upper()}',  # fecha local, no UTC
        workshop_id=workshop.id,
        workshop_name=workshop.name,
        campus_name=campus.name if campus else None,
        laboratory_type=workshop.laboratory_type,
        started_at=now,
        started_by=user_id,
    )
    db.add(session)
    db.flush()  # con id: las reglas de la práctica se guardan en filas que apuntan a ella
    record_rules(db, session, now)
    db.commit()
    db.refresh(session)
    return session


def end_session(db: Session, workshop_id: int, user_id: int | None) -> models.PracticeSession | None:
    session = open_session_for(db, workshop_id)
    if session is None:
        return None
    session.ended_at = datetime.now(timezone.utc)
    session.ended_by = user_id
    session.end_reason = FINALIZADA
    db.commit()
    db.refresh(session)
    return session


def _last_activity(db: Session, session: models.PracticeSession) -> datetime:
    last_incident = (db.query(func.max(models.Incident.occurred_at))
                     .filter(models.Incident.session_id == session.id).scalar())
    last_fault = (db.query(func.max(models.IncidentFault.detected_at))
                  .join(models.Incident, models.Incident.id == models.IncidentFault.incident_id)
                  .filter(models.Incident.session_id == session.id).scalar())
    candidates = [_utc(value) for value in (session.started_at, last_incident, last_fault) if value is not None]
    return max(candidates)


def preparar_reanudacion(db: Session, ultimo_latido: float | None, ahora: float | None = None,
                         max_minutos: float | None = None) -> list[models.PracticeSession]:
    """Al arrancar: devuelve las sesiones abiertas que se retoman (reinicio corto) y cierra como
    INTERRUMPIDA las demás (servidor apagado mucho tiempo, sin latido o laboratorio desactivado)."""
    import time
    from app.core import config
    ahora = time.time() if ahora is None else ahora
    max_minutos = config.practica_reanudar_minutos() if max_minutos is None else max_minutos
    corto = ultimo_latido is not None and 0 <= ahora - ultimo_latido <= max_minutos * 60
    pendientes = db.query(models.PracticeSession).filter(models.PracticeSession.ended_at.is_(None)).all()
    retomar, cerrar = [], []
    for session in pendientes:
        workshop = db.get(models.Workshop, session.workshop_id)
        (retomar if corto and workshop is not None and workshop.is_active else cerrar).append(session)
    for session in cerrar:
        fin = _last_activity(db, session)
        if ultimo_latido is not None:
            # El servidor seguía funcionando hasta su último latido: la práctica corrió hasta entonces.
            fin = max(fin, datetime.fromtimestamp(ultimo_latido, timezone.utc))
        session.ended_at = fin
        session.end_reason = INTERRUMPIDA
    if cerrar:
        db.commit()
    return retomar


def close_interrupted_sessions(db: Session) -> int:
    """Cierra las sesiones abiertas al arrancar el servidor (ninguna práctica sigue corriendo)."""
    pending = db.query(models.PracticeSession).filter(models.PracticeSession.ended_at.is_(None)).all()
    for session in pending:
        session.ended_at = _last_activity(db, session)
        session.end_reason = INTERRUMPIDA
    if pending:
        db.commit()
    return len(pending)


def session_stats(db: Session, session_ids: list[int]) -> dict[int, dict]:
    """Alertas de cada sesión por estado."""
    from app.modules.reglas_lab.reportes.reporte import CONFIRMED, DISCARDED, PENDING
    stats = {sid: {'alerts': 0, 'confirmed': 0, 'discarded': 0, 'pending': 0, 'participantes': 0} for sid in session_ids}
    if not session_ids:
        return stats
    for session_id, count in (db.query(models.PracticeParticipant.session_id, func.count())
                              .filter(models.PracticeParticipant.session_id.in_(session_ids))
                              .group_by(models.PracticeParticipant.session_id)):
        stats[session_id]['participantes'] = count
    rows = (db.query(models.Incident.session_id, models.Incident.status, func.count())
            .filter(models.Incident.session_id.in_(session_ids))
            .group_by(models.Incident.session_id, models.Incident.status).all())
    for session_id, status, count in rows:
        item = stats[session_id]
        item['alerts'] += count
        if status in CONFIRMED:
            item['confirmed'] += count
        elif status in DISCARDED:
            item['discarded'] += count
        elif status in PENDING:
            item['pending'] += count
    return stats


def reglas_aplicadas(db: Session, sessions: list[models.PracticeSession]) -> dict[int, tuple[list[str], list[dict]]]:
    """Por práctica: nombres de los EPP exigidos (todas las versiones, sin repetir, en orden) y protocolos
    que los respaldaron. Fuente: lab_practice_rules; la copia JSON solo para prácticas sin filas."""
    salida: dict[int, tuple[list[str], list[dict]]] = {}
    ids = [s.id for s in sessions]
    filas: dict[int, list[models.PracticeRule]] = {sid: [] for sid in ids}
    if ids:
        for fila in (db.query(models.PracticeRule).filter(models.PracticeRule.session_id.in_(ids))
                     .order_by(models.PracticeRule.session_id, models.PracticeRule.version, models.PracticeRule.id)):
            filas[fila.session_id].append(fila)
    ids_protocolo: dict[tuple[int, str], int | None] = {}
    for session in sessions:
        if not filas[session.id]:  # sin filas: la copia JSON
            nombres = []
            for version in session.rules_snapshot or []:
                for rule in version.get('rules', []):
                    nombre = rule.get('name') or rule.get('equipment_id')
                    if nombre not in nombres:
                        nombres.append(nombre)
            salida[session.id] = (nombres, session_protocols(session))
            continue
        nombres, protocolos = [], []
        for fila in filas[session.id]:
            nombre = fila.equipment_name or fila.equipment_id
            if nombre not in nombres:
                nombres.append(nombre)
            if fila.protocol_sha256:
                clave = (session.workshop_id, fila.protocol_sha256)
                if clave not in ids_protocolo:
                    guardado = (db.query(models.WorkshopProtocol.id)
                                .filter_by(workshop_id=session.workshop_id, sha256=fila.protocol_sha256).first())
                    ids_protocolo[clave] = guardado[0] if guardado else fila.protocol_id
                protocolo = {'id': ids_protocolo[clave], 'archivo': fila.protocol_file,
                             'version': fila.protocol_version, 'sha256': fila.protocol_sha256}
                if protocolo not in protocolos:
                    protocolos.append(protocolo)
        salida[session.id] = (nombres, protocolos)
    return salida


def session_protocols(session: models.PracticeSession) -> list[dict]:
    """Protocolos en PDF que respaldaron las reglas de la práctica, sin repetir y en orden."""
    vistos: list[dict] = []
    for version in session.rules_snapshot or []:
        protocolo = version.get('protocolo')
        if protocolo and protocolo not in vistos:
            vistos.append(protocolo)
    return vistos


def session_response(session: models.PracticeSession, stats: dict | None = None,
                     user_names: dict[int, str] | None = None) -> dict:
    names = user_names or {}
    started, ended = _utc(session.started_at), _utc(session.ended_at)
    end_for_duration = ended or datetime.now(timezone.utc)
    return {
        'id': session.id,
        'code': session.code,
        'workshop_id': session.workshop_id,
        'workshop_name': session.workshop_name or f'Laboratorio {session.workshop_id}',
        'campus_name': session.campus_name,
        'laboratory_type': session.laboratory_type,
        'started_at': started,
        'ended_at': ended,
        'active': ended is None,
        'end_reason': session.end_reason,
        'duration_seconds': max(0, round((end_for_duration - started).total_seconds())),
        'started_by_name': names.get(session.started_by),
        'ended_by_name': names.get(session.ended_by),
        'protocolos': session_protocols(session),
        **(stats or {'alerts': 0, 'confirmed': 0, 'discarded': 0, 'pending': 0}),
    }


def user_names(db: Session, sessions: list[models.PracticeSession]) -> dict[int, str]:
    from app.modules.auth_db.models import User
    ids = {s.started_by for s in sessions if s.started_by} | {s.ended_by for s in sessions if s.ended_by}
    if not ids:
        return {}
    return {row.id: row.full_name or row.username for row in db.query(User).filter(User.id.in_(ids)).all()}
