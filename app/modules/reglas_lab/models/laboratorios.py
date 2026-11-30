"""Tablas de laboratorios: locales, laboratorios, cámaras asignadas, catálogo de EPP, EPP exigido y
protocolos en PDF."""

from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, LargeBinary, String, UniqueConstraint
from sqlalchemy.orm import deferred

from app.core.database import Base


class Campus(Base):
    """Local (sede) de la universidad. Lo registra el administrador general; cada laboratorio pertenece a uno."""
    __tablename__ = 'lab_campuses'

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(120), nullable=False, unique=True)
    city = Column(String(80), nullable=True)
    address = Column(String(200), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))


class Workshop(Base):
    __tablename__ = 'lab_workshops'
    __table_args__ = (UniqueConstraint('name', 'laboratory_type', name='uq_lab_workshop_name_area'),)

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(120), nullable=False)
    laboratory_type = Column(String(20), nullable=False)
    description = Column(String(500), nullable=True)
    # Local donde está el laboratorio. None en laboratorios creados antes de registrar locales.
    campus_id = Column(Integer, ForeignKey('lab_campuses.id'), nullable=True, index=True)
    # Grupo o chat de Telegram que recibe las alertas del laboratorio (reglas_lab/notificaciones/).
    telegram_chat_id = Column(String(64), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))


class WorkshopCamera(Base):
    __tablename__ = 'lab_workshop_cameras'
    __table_args__ = (UniqueConstraint('camera_id', name='uq_lab_camera_assignment'),)

    workshop_id = Column(Integer, ForeignKey('lab_workshops.id', ondelete='CASCADE'), primary_key=True)
    camera_id = Column(Integer, ForeignKey('cameras.id', ondelete='CASCADE'), primary_key=True)
    assigned_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))


class SafetyEquipment(Base):
    __tablename__ = 'lab_safety_equipment'

    id = Column(String(80), primary_key=True)
    name = Column(String(120), nullable=False, unique=True)
    slot = Column(String(30), nullable=False)
    icon = Column(String(20), nullable=False, default='🛡️')
    missing_code = Column(String(40), nullable=False, unique=True)
    missing_description = Column(String(500), nullable=False)
    impact = Column(String(20), nullable=False)
    model_class = Column(String(120), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))


class WorkshopEquipmentRule(Base):
    __tablename__ = 'lab_workshop_equipment_rules'
    __table_args__ = (UniqueConstraint('workshop_id', 'equipment_id', name='uq_workshop_equipment_rule'),)

    id = Column(Integer, primary_key=True, index=True)
    workshop_id = Column(Integer, ForeignKey('lab_workshops.id', ondelete='CASCADE'), nullable=False)
    equipment_id = Column(String(80), ForeignKey('lab_safety_equipment.id'), nullable=False)
    is_required = Column(Boolean, nullable=False, default=True)
    # Código y gravedad según el reglamento del laboratorio. Si faltan, se usan
    # missing_code e impact del catálogo.
    rule_code = Column(String(40), nullable=True)
    severity = Column(String(20), nullable=True)
    # Respaldo de la regla: el protocolo en PDF aplicado y dónde lo dice (página y texto del apartado).
    # protocol_id sin página = regla agregada a mano al aplicar ese protocolo. None = sin protocolo.
    protocol_id = Column(Integer, nullable=True)
    source_page = Column(Integer, nullable=True)
    source_text = Column(String(1000), nullable=True)


class WorkshopProtocol(Base):
    """Protocolo (reglamento) de seguridad de un laboratorio en PDF: el documento que respalda sus reglas.

    Se guarda al leerlo (POST /workshops/{id}/protocolo) y pasa a vigente al aplicarlo junto con sus reglas.
    Los anteriores se conservan (replaced_at): cada práctica guarda qué protocolo estaba vigente, y el PDF
    de entonces debe poder consultarse. Uno leído y nunca aplicado se borra al leer otro.
    """
    __tablename__ = 'lab_workshop_protocols'

    id = Column(Integer, primary_key=True, index=True)
    workshop_id = Column(Integer, ForeignKey('lab_workshops.id', ondelete='CASCADE'), nullable=False, index=True)
    filename = Column(String(200), nullable=False)
    sha256 = Column(String(64), nullable=False, index=True)
    size_bytes = Column(Integer, nullable=False)
    pages = Column(Integer, nullable=True)
    title = Column(String(300), nullable=True)
    version = Column(String(40), nullable=True)
    content = deferred(Column(LargeBinary, nullable=False))  # se carga solo al pedir el PDF
    uploaded_by = Column(Integer, ForeignKey('users.id'), nullable=True)
    uploaded_by_name = Column(String(120), nullable=True)
    uploaded_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    applied_at = Column(DateTime(timezone=True), nullable=True)  # None = leído, aún no aplicado
    applied_by_name = Column(String(120), nullable=True)
    replaced_at = Column(DateTime(timezone=True), nullable=True)  # None (y aplicado) = vigente
