"""Rutas de laboratorios: configuración (laboratorios, catálogo de EPP y cámaras libres), alta y edición
de laboratorios, cámaras y EPP exigido por laboratorio, catálogo de EPP y locales (sedes).

Las URL no cambian: todas cuelgan de /modules/reglas_lab (ver reglas_lab/router.py)."""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.bitacora import registrar
from app.core.permisos import allowed_camera_ids, allowed_workshop_ids, is_admin
from app.modules.ai_vision.models import Camera
from app.modules.auth_db.dependencies import get_current_user, require_admin
from app.modules.reglas_lab import models
from app.modules.reglas_lab.comun import as_utc, ensure_can_manage, ensure_workshop_access, get_db, rol
from app.modules.reglas_lab.laboratorios import schemas

router = APIRouter()


def _camera_summary(camera: Camera) -> dict:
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


def _nombre(user) -> str | None:
    return getattr(user, 'full_name', None) or getattr(user, 'username', None)


def _campus_name(db: Session, campus_id: int | None) -> str | None:
    campus = db.get(models.Campus, campus_id) if campus_id else None
    return campus.name if campus else None


def _check_campus(db: Session, campus_id: int | None) -> None:
    if campus_id is not None:
        campus = db.get(models.Campus, campus_id)
        if campus is None or not campus.is_active:
            raise HTTPException(status_code=400, detail='El local indicado no existe')


def _workshop_response(db: Session, workshop: models.Workshop) -> dict:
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
        'campus_name': _campus_name(db, workshop.campus_id),
        'cameras': [_camera_summary(camera) for camera in cameras],
        'required_equipment_ids': required_ids,
        'rules': [effective_rule(rule, equipment) for rule, equipment in rule_rows],
        'protocolo': protocol_summary(protocolo) if protocolo else None,
        'created_at': workshop.created_at,
        'updated_at': workshop.updated_at,
    }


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
        'workshops': [_workshop_response(db, workshop) for workshop in workshops],
        'catalog': catalog,
        'available_cameras': [_camera_summary(camera) for camera in cameras if camera.id not in assigned_camera_ids],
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

    _check_campus(db, payload.campus_id)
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
              f'{workshop.name} ({workshop.laboratory_type})' + (f', local {_campus_name(db, workshop.campus_id)}'
                                                                if workshop.campus_id else ''))
    return _workshop_response(db, workshop)


@router.post('/workshops/{workshop_id}/protocolo')
async def leer_protocolo(workshop_id: int, archivo: UploadFile = File(...), db: Session = Depends(get_db),
                         current_user=Depends(get_current_user)):
    """Lee el protocolo (reglamento) del laboratorio en PDF y propone sus reglas de EPP. Las reglas no se
    guardan: el encargado revisa la propuesta, la completa a mano y la aplica con
    PUT /workshops/{id}/configuration (con protocolo_id). El PDF sí se guarda (sin aplicar) para que, al
    aplicarlo, quede como el documento que respalda las reglas; si no se aplica, se borra al leer otro."""
    import hashlib
    from fastapi.concurrency import run_in_threadpool
    from app.modules.reglas_lab.laboratorios.protocolo import MAX_PDF_BYTES, PDFSinTexto, proponer_reglas

    ensure_can_manage(current_user)
    workshop = db.query(models.Workshop).filter_by(id=workshop_id, is_active=True).first()
    if not workshop:
        raise HTTPException(status_code=404, detail='Taller no encontrado')
    ensure_workshop_access(workshop, current_user)
    contenido = await archivo.read(MAX_PDF_BYTES + 1)
    if len(contenido) > MAX_PDF_BYTES:
        raise HTTPException(status_code=413, detail='El PDF supera el límite de 15 MB')
    if not contenido.startswith(b'%PDF'):
        raise HTTPException(status_code=400, detail='El archivo no es un PDF')
    catalogo = db.query(models.SafetyEquipment).filter_by(is_active=True).all()
    try:
        propuesta = await run_in_threadpool(proponer_reglas, contenido, catalogo, workshop.laboratory_type)
    except PDFSinTexto as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    nombre = (archivo.filename or 'protocolo.pdf').replace('\\', '/').rsplit('/', 1)[-1][:200]
    sha256 = hashlib.sha256(contenido).hexdigest()
    # El mismo archivo ya guardado en este laboratorio (aplicado o no) se reutiliza.
    protocolo = db.query(models.WorkshopProtocol).filter_by(workshop_id=workshop.id, sha256=sha256).first()
    if protocolo is None:
        protocolo = models.WorkshopProtocol(
            workshop_id=workshop.id, filename=nombre, sha256=sha256, size_bytes=len(contenido),
            pages=propuesta['paginas'], title=(propuesta['titulo'] or '')[:300] or None,
            version=(propuesta['version'] or '')[:40] or None, content=contenido,
            uploaded_by=getattr(current_user, 'id', None), uploaded_by_name=_nombre(current_user),
        )
        db.add(protocolo)
    # Los leídos antes y nunca aplicados ya no sirven.
    (db.query(models.WorkshopProtocol)
     .filter(models.WorkshopProtocol.workshop_id == workshop.id, models.WorkshopProtocol.applied_at.is_(None),
             models.WorkshopProtocol.sha256 != sha256)
     .delete(synchronize_session=False))
    db.commit()
    db.refresh(protocolo)
    registrar(db, current_user, 'LEER_PROTOCOLO', 'laboratorios',
              f'{workshop.name}: {nombre}, {len(propuesta["reglas"])} regla(s) propuesta(s)')
    return {**propuesta, 'archivo': nombre, 'protocolo_id': protocolo.id, 'sha256': sha256}


def _protocolo_del_taller(db: Session, workshop_id: int, current_user) -> models.Workshop:
    workshop = db.get(models.Workshop, workshop_id)
    if workshop is None:
        raise HTTPException(status_code=404, detail='Taller no encontrado')
    ensure_workshop_access(workshop, current_user)
    return workshop


@router.get('/workshops/{workshop_id}/protocolos', response_model=list[schemas.ProtocolSummary])
def listar_protocolos(workshop_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Protocolos aplicados en el laboratorio, el vigente primero y luego los anteriores (historial)."""
    _protocolo_del_taller(db, workshop_id, current_user)
    filas = (db.query(models.WorkshopProtocol)
             .filter(models.WorkshopProtocol.workshop_id == workshop_id, models.WorkshopProtocol.applied_at.isnot(None))
             .order_by(models.WorkshopProtocol.applied_at.desc(), models.WorkshopProtocol.id.desc()).all())
    resumenes = [protocol_summary(fila) for fila in filas]
    return sorted(resumenes, key=lambda r: not r['vigente'])


@router.get('/workshops/{workshop_id}/protocolos/{protocol_id}/pdf')
def descargar_protocolo(workshop_id: int, protocol_id: int, db: Session = Depends(get_db),
                        current_user=Depends(get_current_user)):
    """El PDF tal como se subió (su SHA-256 permite comprobar que es el mismo documento)."""
    from urllib.parse import quote
    from fastapi.responses import Response

    _protocolo_del_taller(db, workshop_id, current_user)
    protocolo = db.query(models.WorkshopProtocol).filter_by(id=protocol_id, workshop_id=workshop_id).first()
    if protocolo is None:
        raise HTTPException(status_code=404, detail='Protocolo no encontrado')
    return Response(protocolo.content, media_type='application/pdf', headers={
        'Content-Disposition': f"inline; filename*=UTF-8''{quote(protocolo.filename)}",
        'X-Content-SHA256': protocolo.sha256,
        'Cache-Control': 'private, max-age=3600',
    })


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
            protocolo.applied_at, protocolo.applied_by_name, protocolo.replaced_at = now, _nombre(current_user), None
        workshop.updated_at = now
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail='No se pudo guardar la asignación de cámaras') from error

    # Con la práctica en curso, la sesión guarda la nueva versión de las reglas y el análisis sigue la
    # configuración nueva sin reiniciar la práctica.
    from app.modules.reglas_lab.practicas import monitoreo, sesiones
    open_session = sesiones.open_session_for(db, workshop_id)
    if open_session is not None and sesiones.record_rules(db, open_session):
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
    return _workshop_response(db, workshop)


def _sin_duplicados(db: Session, nombre: str, codigo: str, excepto: str | None = None) -> None:
    """Mismo nombre o código que otra regla del catálogo (sin importar tildes, mayúsculas ni espacios): 409."""
    from app.modules.reglas_lab.laboratorios.protocolo import normalizar
    nombre, codigo = normalizar(nombre), normalizar(codigo)
    for existente in db.query(models.SafetyEquipment).filter(models.SafetyEquipment.id != (excepto or '')):
        if normalizar(existente.name) == nombre or normalizar(existente.missing_code) == codigo:
            estado = '' if existente.is_active else ' (desactivada)'
            raise HTTPException(status_code=409, detail=f'Ya existe en el catálogo: {existente.name} '
                                                        f'({existente.missing_code}){estado}. Agrégala desde el buscador.')


@router.patch('/equipment/{equipment_id}', response_model=schemas.SafetyEquipmentResponse)
def update_equipment(equipment_id: str, payload: schemas.SafetyEquipmentUpdate, db: Session = Depends(get_db),
                     admin=Depends(require_admin)):
    """Corrige o desactiva una regla del catálogo. Lo ya registrado no cambia: las prácticas e incidencias
    guardan su propia copia. No se desactiva mientras algún laboratorio la exija."""
    equipment = db.get(models.SafetyEquipment, equipment_id)
    if equipment is None:
        raise HTTPException(status_code=404, detail='Regla no encontrada en el catálogo')
    cambios = payload.model_dump(exclude_unset=True)
    _sin_duplicados(db, cambios.get('name', equipment.name), cambios.get('missing_code', equipment.missing_code),
                    excepto=equipment.id)
    if cambios.get('is_active') is False and equipment.is_active:
        en_uso = (db.query(models.Workshop.name)
                  .join(models.WorkshopEquipmentRule, models.WorkshopEquipmentRule.workshop_id == models.Workshop.id)
                  .filter(models.WorkshopEquipmentRule.equipment_id == equipment.id, models.Workshop.is_active.is_(True))
                  .all())
        if en_uso:
            raise HTTPException(status_code=409, detail='La exigen estos laboratorios; quítala primero de: '
                                                        + ', '.join(nombre for (nombre,) in en_uso))
    for campo, valor in cambios.items():
        setattr(equipment, campo, valor.strip() if isinstance(valor, str) else valor)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail='El nombre o el código ya existe') from error
    db.refresh(equipment)
    accion = 'DESACTIVAR_EPP' if cambios.get('is_active') is False else 'EDITAR_EPP'
    registrar(db, admin, accion, 'laboratorios', f'{equipment.name} ({equipment.missing_code}): cambió '
              + (', '.join(cambios) or 'nada'))
    return equipment


@router.post('/equipment', response_model=schemas.SafetyEquipmentResponse, status_code=status.HTTP_201_CREATED)
def create_equipment(
    payload: schemas.SafetyEquipmentCreate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    # El catálogo es común a todos los laboratorios: lo amplían el administrador y los encargados, sin
    # duplicar reglas (mismo nombre o código, sin importar tildes, mayúsculas ni espacios).
    ensure_can_manage(current_user)
    _sin_duplicados(db, payload.name, payload.missing_code)
    equipment = models.SafetyEquipment(**payload.model_dump())
    db.add(equipment)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail='El identificador, nombre o código ya existe') from error
    db.refresh(equipment)
    registrar(db, current_user, 'CREAR_EPP', 'laboratorios',
              f'{equipment.name} ({equipment.missing_code}, {equipment.impact})')
    return equipment


def _campus_response(db: Session, campus: models.Campus) -> dict:
    count = db.query(models.Workshop).filter(models.Workshop.campus_id == campus.id,
                                             models.Workshop.is_active.is_(True)).count()
    return {'id': campus.id, 'name': campus.name, 'city': campus.city, 'address': campus.address,
            'is_active': campus.is_active, 'workshop_count': count}


@router.get('/campuses', response_model=list[schemas.CampusResponse])
def list_campuses(db: Session = Depends(get_db), _user=Depends(get_current_user)):
    return [_campus_response(db, campus) for campus in db.query(models.Campus).order_by(models.Campus.name).all()]


@router.post('/campuses', response_model=schemas.CampusResponse, status_code=status.HTTP_201_CREATED)
def create_campus(payload: schemas.CampusCreate, db: Session = Depends(get_db), admin=Depends(require_admin)):
    campus = models.Campus(name=payload.name.strip(), city=payload.city, address=payload.address)
    db.add(campus)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail='Ya existe un local con ese nombre') from error
    db.refresh(campus)
    registrar(db, admin, 'CREAR_LOCAL', 'locales', campus.name)
    return _campus_response(db, campus)


@router.patch('/campuses/{campus_id}', response_model=schemas.CampusResponse)
def update_campus(campus_id: int, payload: schemas.CampusUpdate, db: Session = Depends(get_db),
                  admin=Depends(require_admin)):
    campus = db.get(models.Campus, campus_id)
    if campus is None:
        raise HTTPException(status_code=404, detail='Local no encontrado')
    changes = payload.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(campus, field, value.strip() if isinstance(value, str) else value)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail='Ya existe un local con ese nombre') from error
    db.refresh(campus)
    registrar(db, admin, 'DESACTIVAR_LOCAL' if changes.get('is_active') is False else 'EDITAR_LOCAL', 'locales',
              f'{campus.name}: cambió {", ".join(changes) or "nada"}')
    return _campus_response(db, campus)


@router.patch('/workshops/{workshop_id}', response_model=schemas.WorkshopResponse)
def update_workshop(workshop_id: int, payload: schemas.WorkshopUpdate, db: Session = Depends(get_db),
                    admin=Depends(require_admin)):
    workshop = db.get(models.Workshop, workshop_id)
    if workshop is None or not workshop.is_active:
        raise HTTPException(status_code=404, detail='Taller no encontrado')
    changes = payload.model_dump(exclude_unset=True)
    if 'campus_id' in changes:
        _check_campus(db, changes['campus_id'])
    for field, value in changes.items():
        setattr(workshop, field, value.strip() if isinstance(value, str) else value)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail='Ya existe un taller con ese nombre y área') from error
    db.refresh(workshop)
    registrar(db, admin, 'EDITAR_LABORATORIO', 'laboratorios', f'{workshop.name}: cambió {", ".join(changes) or "nada"}')
    return _workshop_response(db, workshop)
