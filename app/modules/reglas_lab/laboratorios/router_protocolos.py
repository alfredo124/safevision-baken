"""Rutas del protocolo de seguridad en PDF: leerlo para proponer reglas, historial y descarga."""

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.core.bitacora import registrar
from app.core.database import get_db
from app.modules.auth_db.dependencies import get_current_user
from app.modules.reglas_lab import models
from app.modules.reglas_lab.comun import ensure_can_manage, ensure_workshop_access
from app.modules.reglas_lab.laboratorios import schemas

from .respuestas import nombre_de, protocol_summary


router = APIRouter()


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
            uploaded_by=getattr(current_user, 'id', None), uploaded_by_name=nombre_de(current_user),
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
