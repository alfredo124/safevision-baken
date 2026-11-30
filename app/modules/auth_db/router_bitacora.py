"""Ruta de la bitácora: quién hizo qué y cuándo (solo el administrador general)."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.bitacora import MODULOS
from app.core.database import get_db
from app.modules.auth_db import models
from app.modules.auth_db.dependencies import require_admin

from .servicio import naive_utc


router = APIRouter(prefix='/modules/auth_db', tags=['auth_db'])


@router.get('/activity')
def list_activity(
    module: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    limit: int = Query(300, ge=1, le=2000),
    db: Session = Depends(get_db),
    _admin=Depends(require_admin),
):
    """Acciones registradas, las más recientes primero. `start`/`end` con zona horaria."""
    if module is not None and module not in MODULOS:
        raise HTTPException(status_code=422, detail='Área de la bitácora desconocida')
    query = db.query(models.ActivityLog)
    if module:
        query = query.filter(models.ActivityLog.module_affected == module)
    # SQLite guarda las fechas en UTC sin zona: los filtros se comparan igual.
    if start is not None:
        query = query.filter(models.ActivityLog.timestamp >= naive_utc(start))
    if end is not None:
        query = query.filter(models.ActivityLog.timestamp < naive_utc(end))
    rows = query.order_by(models.ActivityLog.timestamp.desc(), models.ActivityLog.id.desc()).limit(limit).all()
    return [{
        'id': row.id,
        'timestamp': row.timestamp.replace(tzinfo=timezone.utc) if row.timestamp and row.timestamp.tzinfo is None
        else row.timestamp,
        'user_id': row.user_id,
        'user_name': row.user_name,
        'action': row.action,
        'module': row.module_affected,
        'description': row.description,
        'ip_address': row.ip_address,
    } for row in rows]
