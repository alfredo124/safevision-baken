"""Rutas de laboratorios (talleres): configuración completa, alta, edición, cámaras asignadas y EPP
exigido. Al guardar con la práctica en curso, el análisis toma las reglas nuevas sin cortarse."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.bitacora import registrar
from app.core.database import get_db
from app.core.permisos import allowed_camera_ids, allowed_workshop_ids, is_admin
from app.modules.ai_vision.models import Camera
from app.modules.auth_db.dependencies import get_current_user, require_admin
from app.modules.reglas_lab import models
from app.modules.reglas_lab.comun import ensure_can_manage, ensure_workshop_access
from app.modules.reglas_lab.laboratorios import schemas

from .respuestas import camera_summary, nombre_de, nombre_local, validar_local, workshop_response


router = APIRouter()


@router.get('/configuration', response_model=schemas.RulesConfigurationResponse)
def get_configuration(db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    workshops_query = db.query(models.Workshop).filter(models.Workshop.is_active.is_(True))
    cameras_query = db.query(Camera).filter(Camera.is_active.is_(True))
    allowed = allowed_workshop_ids(current_user)
    if allowed is not None:
        # Encargado: su laboratorio. Las cámaras sin laboratorio las asigna el administrador.
        workshops_query = workshops_query.filter(models.Workshop.id.in_(allowed))
        cameras_query = cameras_query.filter(Camera.id.in_(allowed_camera_ids(db, current_user) or set()))

    workshops = workshops_query.order_by(models.Workshop.name).all()
    catalog = db.query(models.SafetyEquipment).filter_by(is_active=True).order_by(models.SafetyEquipment.name).all()
    cameras = cameras_query.order_by(Camera.id).all()
    assigned_camera_ids = {row.camera_id for row in db.query(models.WorkshopCamera.camera_id).all()}

    return {
        'workshops': [workshop_response(db, workshop) for workshop in workshops],
        'catalog': catalog,
        'available_cameras': [camera_summary(camera) for camera in cameras if camera.id not in assigned_camera_ids],
    }


@router.post('/workshops', response_model=schemas.WorkshopResponse, status_code=status.HTTP_201_CREATED)
def create_workshop(
    payload: schemas.WorkshopCreate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    # Los laboratorios pertenecen a un local: los crea el administrador general.
    if not is_admin(current_user):
        raise HTTPException(status_code=403, detail='Solo el administrador general crea laboratorios')

    validar_local(db, payload.campus_id)
    workshop = models.Workshop(
        name=payload.name.strip(),
        laboratory_type=payload.laboratory_type,
        description=payload.description,
        campus_id=payload.campus_id,
    )
    db.add(workshop)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail='Ya existe un taller con ese nombre y área') from error
    db.refresh(workshop)
    registrar(db, current_user, 'CREAR_LABORATORIO', 'laboratorios',
              f'{workshop.name} ({workshop.laboratory_type})' + (f', local {nombre_local(db, workshop.campus_id)}'
                                                                if workshop.campus_id else ''))
    return workshop_response(db, workshop)


@router.put('/workshops/{workshop_id}/configuration', response_model=schemas.WorkshopResponse)
def update_workshop_configuration(
    workshop_id: int,
    payload: schemas.WorkshopConfigurationUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    ensure_can_manage(current_user)
    workshop = db.query(models.Workshop).filter_by(id=workshop_id, is_active=True).first()
    if not workshop:
        raise HTTPException(status_code=404, detail='Taller no encontrado')
    ensure_workshop_access(workshop, current_user)

    camera_ids = set(payload.camera_ids)
    allowed_cameras = allowed_camera_ids(db, current_user)
    if allowed_cameras is not None and not camera_ids <= allowed_cameras:
        # Un encargado solo puede quitar o dejar cámaras de su laboratorio; las nuevas las asigna el administrador.
        raise HTTPException(status_code=403, detail='Solo el administrador puede asignar otras cámaras a este laboratorio')
    previous = {
        row.equipment_id: row
        for row in db.query(models.WorkshopEquipmentRule).filter_by(workshop_id=workshop_id).all()
    }
    protocolo = None
    if payload.protocolo_id is not None:
        protocolo = db.query(models.WorkshopProtocol).filter_by(id=payload.protocolo_id, workshop_id=workshop_id).first()
        if protocolo is None:
            raise HTTPException(status_code=400, detail='El protocolo indicado no es de este laboratorio; vuelve a cargar el PDF')
    if payload.rules is not None:
        requested_rules = {rule.equipment_id: rule for rule in payload.rules}
    else:
        # Compatibilidad: solo identificadores; se conservan los códigos ya guardados.
        requested_rules = {
            equipment_id: schemas.WorkshopRule(
                equipment_id=equipment_id,
                rule_code=previous[equipment_id].rule_code if equipment_id in previous else None,
                severity=previous[equipment_id].severity if equipment_id in previous else None,
            )
            for equipment_id in payload.required_equipment_ids
        }
    equipment_ids = set(requested_rules)
    cameras = db.query(Camera).filter(Camera.id.in_(camera_ids), Camera.is_active.is_(True)).all() if camera_ids else []
    if len(cameras) != len(camera_ids):
        raise HTTPException(status_code=400, detail='Una o más cámaras no existen o están inactivas')
    if any(camera.laboratory_type != workshop.laboratory_type for camera in cameras):
        raise HTTPException(status_code=400, detail='Las cámaras deben pertenecer al área del taller')

    assigned_elsewhere = (
        db.query(models.WorkshopCamera)
        .filter(models.WorkshopCamera.camera_id.in_(camera_ids), models.WorkshopCamera.workshop_id != workshop_id)
        .first()
        if camera_ids else None
    )
    if assigned_elsewhere:
        raise HTTPException(status_code=409, detail='Una cámara ya está asignada a otro taller')

    known_equipment = {
        row.id for row in db.query(models.SafetyEquipment.id)
        .filter(models.SafetyEquipment.id.in_(equipment_ids), models.SafetyEquipment.is_active.is_(True)).all()
    } if equipment_ids else set()
    if known_equipment != equipment_ids:
        raise HTTPException(status_code=400, detail='Uno o más equipos de seguridad no existen o están inactivos')

    catalogo = {e.id: e for e in db.query(models.SafetyEquipment).filter(models.SafetyEquipment.id.in_(equipment_ids or {''}))}

    def propios(rule, fuente: dict) -> dict:
        """Código y gravedad propios del laboratorio. Si son iguales a los del catálogo se guardan vacíos,
        para que sigan al catálogo si este se corrige; los leídos del protocolo se guardan siempre (los fija
        el documento)."""
        equipo = catalogo.get(rule.equipment_id)
        codigo = (rule.rule_code or '').strip() or None
        if fuente.get('source_page') is not None:
            return {'rule_code': codigo, 'severity': rule.severity}
        if equipo is not None and codigo == equipo.missing_code:
            codigo = None
        gravedad = rule.severity if equipo is None or rule.severity != equipo.impact else None
        return {'rule_code': codigo, 'severity': gravedad}

    def respaldo(rule) -> dict:
        """Dónde lo dice el protocolo. Al aplicar uno, lo que indica la propuesta; si no, lo que ya tenía."""
        if protocolo is not None:
            texto = (getattr(rule, 'texto', None) or '').strip()[:1000] or None
            return {'protocol_id': protocolo.id, 'source_page': getattr(rule, 'pagina', None), 'source_text': texto}
        anterior = previous.get(rule.equipment_id)
        return {'protocol_id': anterior.protocol_id if anterior else None,
                'source_page': anterior.source_page if anterior else None,
                'source_text': anterior.source_text if anterior else None}

    previous_camera_ids = {
        row.camera_id for row in db.query(models.WorkshopCamera.camera_id).filter_by(workshop_id=workshop_id).all()
    }
    now = datetime.now(timezone.utc)
    try:
        db.query(models.WorkshopCamera).filter_by(workshop_id=workshop_id).delete(synchronize_session=False)
        db.query(models.WorkshopEquipmentRule).filter_by(workshop_id=workshop_id).delete(synchronize_session=False)
        db.add_all(models.WorkshopCamera(workshop_id=workshop_id, camera_id=camera_id) for camera_id in camera_ids)
        db.add_all(
            models.WorkshopEquipmentRule(
                workshop_id=workshop_id, equipment_id=rule.equipment_id, is_required=True,
                **propios(rule, fuente), **fuente,
            )
            for rule in requested_rules.values() for fuente in [respaldo(rule)]
        )
        if protocolo is not None:
            # Pasa a ser el vigente; el anterior queda en el historial (las prácticas pasadas lo citan).
            (db.query(models.WorkshopProtocol)
             .filter(models.WorkshopProtocol.workshop_id == workshop_id, models.WorkshopProtocol.id != protocolo.id,
                     models.WorkshopProtocol.applied_at.isnot(None), models.WorkshopProtocol.replaced_at.is_(None))
             .update({'replaced_at': now}, synchronize_session=False))
            protocolo.applied_at, protocolo.applied_by_name, protocolo.replaced_at = now, nombre_de(current_user), None
        workshop.updated_at = now
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail='No se pudo guardar la asignación de cámaras') from error

    # Con la práctica en curso, la sesión guarda la nueva versión de las reglas y el análisis sigue la
    # configuración nueva sin reiniciar la práctica.
    from app.modules.reglas_lab.practicas import monitoreo, reglas_practica, sesiones
    open_session = sesiones.open_session_for(db, workshop_id)
    if open_session is not None and reglas_practica.record_rules(db, open_session):
        db.commit()
    monitoreo.sync_workshop(db, workshop_id, previous_camera_ids)
    registrar(db, current_user, 'CONFIGURAR_LABORATORIO', 'laboratorios',
              f'{workshop.name}: cámaras {sorted(camera_ids) or "ninguna"}; EPP exigido: '
              + (', '.join(f'{rule.equipment_id} ({(rule.rule_code or "").strip() or "código del catálogo"}, '
                           f'{rule.severity or "gravedad del catálogo"})'
                           for rule in requested_rules.values()) or 'ninguno'))
    if protocolo is not None:
        registrar(db, current_user, 'APLICAR_PROTOCOLO', 'laboratorios',
                  f'{workshop.name}: {protocolo.filename}' + (f' (versión {protocolo.version})' if protocolo.version else '')
                  + f', SHA-256 {protocolo.sha256[:16]}…; es el protocolo vigente')
    db.refresh(workshop)
    return workshop_response(db, workshop)


@router.patch('/workshops/{workshop_id}', response_model=schemas.WorkshopResponse)
def update_workshop(workshop_id: int, payload: schemas.WorkshopUpdate, db: Session = Depends(get_db),
                    admin=Depends(require_admin)):
    workshop = db.get(models.Workshop, workshop_id)
    if workshop is None or not workshop.is_active:
        raise HTTPException(status_code=404, detail='Taller no encontrado')
    changes = payload.model_dump(exclude_unset=True)
    if 'campus_id' in changes:
        validar_local(db, changes['campus_id'])
    for field, value in changes.items():
        setattr(workshop, field, value.strip() if isinstance(value, str) else value)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail='Ya existe un taller con ese nombre y área') from error
    db.refresh(workshop)
    registrar(db, admin, 'EDITAR_LABORATORIO', 'laboratorios', f'{workshop.name}: cambió {", ".join(changes) or "nada"}')
    return workshop_response(db, workshop)
