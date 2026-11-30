"""Rutas de verificación manual de las reglas que la cámara no detecta."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.bitacora import registrar
from app.core.database import get_db
from app.modules.auth_db.dependencies import get_current_user
from app.modules.reglas_lab import models

from .respuestas import nombre_de, sesion_visible
from .schemas import Verificacion

router = APIRouter()


@router.get('/sessions/{session_id}/verificaciones')
def listar_verificaciones(session_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Reglas que revisa el encargado (la cámara no las detecta) y lo que se verificó de cada una."""
    from app.modules.reglas_lab.comun import as_utc
    sesion_visible(db, session_id, current_user)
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
    from app.modules.reglas_lab.practicas.reglas_practica import regla_de_practica
    session = sesion_visible(db, session_id, current_user, abierta=True)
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
        verified_by=current_user.id, verified_by_name=nombre_de(current_user), verified_at=now))
    db.commit()
    if incidente is not None:
        events.notify('incidents')
    registrar(db, current_user, 'VERIFICAR_REGLA', 'practicas',
              f'{session.code}: {regla.equipment_name or regla.equipment_id}: '
              + ('todos cumplen' if payload.cumple else f'{persona.persona_nombre} no cumple ({incidente.code})'))
    return {'ok': True, 'incident_code': incidente.code if incidente else None}
