"""Cómo se devuelve cada cosa al navegador (laboratorio, cámara, regla, protocolo, local) y
validaciones compartidas por las rutas de laboratorios."""

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.modules.ai_vision.models import Camera
from app.modules.reglas_lab import models
from app.modules.reglas_lab.comun import as_utc


def camera_summary(camera: Camera) -> dict:
    return {
        'id': camera.id,
        'name': camera.name,
        'laboratory_type': camera.laboratory_type,
        'status': camera.status or 'offline',
    }


def effective_rule(rule: models.WorkshopEquipmentRule, equipment: models.SafetyEquipment) -> dict:
    """Código y gravedad vigentes: los del reglamento o, si faltan, los del catálogo. Con el respaldo en el
    protocolo (página y texto del apartado) si la regla vino de uno."""
    return {
        'equipment_id': rule.equipment_id,
        'rule_code': rule.rule_code or equipment.missing_code,
        'severity': rule.severity or equipment.impact,
        'manual_verification': not equipment.model_class,
        'protocol_id': rule.protocol_id,
        'pagina': rule.source_page,
        'texto': rule.source_text,
    }


def protocolo_vigente(db: Session, workshop_id: int) -> models.WorkshopProtocol | None:
    return (db.query(models.WorkshopProtocol)
            .filter(models.WorkshopProtocol.workshop_id == workshop_id,
                    models.WorkshopProtocol.applied_at.isnot(None),
                    models.WorkshopProtocol.replaced_at.is_(None))
            .order_by(models.WorkshopProtocol.applied_at.desc(), models.WorkshopProtocol.id.desc()).first())


def protocol_summary(protocol: models.WorkshopProtocol) -> dict:
    return {
        'id': protocol.id,
        'archivo': protocol.filename,
        'titulo': protocol.title,
        'version': protocol.version,
        'paginas': protocol.pages,
        'sha256': protocol.sha256,
        'tamano': protocol.size_bytes,
        'subido_por': protocol.uploaded_by_name,
        'subido_en': as_utc(protocol.uploaded_at),
        'aplicado_por': protocol.applied_by_name,
        'aplicado_en': as_utc(protocol.applied_at),
        'reemplazado_en': as_utc(protocol.replaced_at),
        'vigente': protocol.applied_at is not None and protocol.replaced_at is None,
    }


def nombre_de(user) -> str | None:
    return getattr(user, 'full_name', None) or getattr(user, 'username', None)


def nombre_local(db: Session, campus_id: int | None) -> str | None:
    campus = db.get(models.Campus, campus_id) if campus_id else None
    return campus.name if campus else None


def validar_local(db: Session, campus_id: int | None) -> None:
    if campus_id is not None:
        campus = db.get(models.Campus, campus_id)
        if campus is None or not campus.is_active:
            raise HTTPException(status_code=400, detail='El local indicado no existe')


def workshop_response(db: Session, workshop: models.Workshop) -> dict:
    cameras = (
        db.query(Camera)
        .join(models.WorkshopCamera, models.WorkshopCamera.camera_id == Camera.id)
        .filter(models.WorkshopCamera.workshop_id == workshop.id)
        .order_by(Camera.id)
        .all()
    )
    rule_rows = (
        db.query(models.WorkshopEquipmentRule, models.SafetyEquipment)
        .join(models.SafetyEquipment, models.SafetyEquipment.id == models.WorkshopEquipmentRule.equipment_id)
        .filter(models.WorkshopEquipmentRule.workshop_id == workshop.id, models.WorkshopEquipmentRule.is_required.is_(True))
        .order_by(models.WorkshopEquipmentRule.equipment_id)
        .all()
    )
    required_ids = [rule.equipment_id for rule, _ in rule_rows]
    protocolo = protocolo_vigente(db, workshop.id)
    return {
        'id': workshop.id,
        'name': workshop.name,
        'laboratory_type': workshop.laboratory_type,
        'description': workshop.description,
        'campus_id': workshop.campus_id,
        'campus_name': nombre_local(db, workshop.campus_id),
        'cameras': [camera_summary(camera) for camera in cameras],
        'required_equipment_ids': required_ids,
        'rules': [effective_rule(rule, equipment) for rule, equipment in rule_rows],
        'protocolo': protocol_summary(protocolo) if protocolo else None,
        'created_at': workshop.created_at,
        'updated_at': workshop.updated_at,
    }


def campus_response(db: Session, campus: models.Campus) -> dict:
    count = db.query(models.Workshop).filter(models.Workshop.campus_id == campus.id,
                                             models.Workshop.is_active.is_(True)).count()
    return {'id': campus.id, 'name': campus.name, 'city': campus.city, 'address': campus.address,
            'is_active': campus.is_active, 'workshop_count': count}
