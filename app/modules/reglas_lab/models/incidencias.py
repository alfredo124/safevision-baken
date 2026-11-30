"""Tablas de incidencias (alertas) y de cada falta de EPP que agrupan."""

from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Float, ForeignKey, Integer, JSON, String

from app.core.database import Base


class Incident(Base):
    __tablename__ = 'lab_incidents'

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(40), nullable=False, unique=True, index=True)
    workshop_id = Column(Integer, ForeignKey('lab_workshops.id'), nullable=False, index=True)
    camera_id = Column(Integer, ForeignKey('cameras.id'), nullable=False, index=True)
    # Datos del momento de la incidencia: el historial no cambia si la cámara se elimina o se renombra,
    # ni si el taller se desactiva. La incidencia es de lo ocurrido, no de la cámara.
    camera_name = Column(String(120), nullable=True)
    workshop_name = Column(String(120), nullable=True)
    laboratory_type = Column(String(20), nullable=True)
    equipment_id = Column(String(80), ForeignKey('lab_safety_equipment.id'), nullable=True)
    title = Column(String(160), nullable=False)
    description = Column(String(1000), nullable=False)
    severity = Column(String(20), nullable=False)
    status = Column(String(20), nullable=False, default='PENDIENTE')
    detected_class = Column(String(120), nullable=True)
    confidence = Column(Float, nullable=True)
    bounding_box = Column(JSON, nullable=True)
    frame_width = Column(Integer, nullable=True)
    frame_height = Column(Integer, nullable=True)
    occurred_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc), index=True)
    created_by = Column(Integer, ForeignKey('users.id'), nullable=True)  # None = creada por el sistema
    rule_code = Column(String(40), nullable=True)  # regla vigente al detectar
    capture_path = Column(String(300), nullable=True)  # captura con cabezas enmascaradas
    # Validación humana (Tarea 2A): el nombre sale del usuario autenticado.
    reviewed_by = Column(Integer, ForeignKey('users.id'), nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    review_reason = Column(String(300), nullable=True)
    action_taken = Column(String(30), nullable=True)  # CORREGIDO | RETIRADO_DE_PRACTICA
    track_id = Column(Integer, nullable=True)  # persona en la cámara (solo para agrupar faltas)
    # Práctica en la que ocurrió. None en incidencias anteriores a las sesiones o fuera de una práctica.
    session_id = Column(Integer, ForeignKey('lab_practice_sessions.id'), nullable=True, index=True)
    # Quién cometió la falta (reconocimiento facial o asignación manual al validar). None = sin identificar.
    # Sin ForeignKey: la incidencia se conserva aunque la persona se elimine; el nombre queda copiado.
    persona_id = Column(Integer, nullable=True, index=True)
    persona_nombre = Column(String(160), nullable=True)
    identidad_metodo = Column(String(20), nullable=True)  # rostro | posicion | probable | manual
    similitud = Column(Float, nullable=True)  # similitud coseno del rostro (solo con método rostro)
    practice_rule_id = Column(Integer, nullable=True, index=True)  # regla de la práctica (lab_practice_rules)
    # Cuándo se avisó por Telegram al administrador que seguía sin validar (no se repite el aviso).
    telegram_escalado_en = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))


class IncidentFault(Base):
    """Cada EPP faltante de una alerta, con su propia captura (evidencia).

    Varias faltas de la misma persona en poco tiempo forman una sola alerta.
    """
    __tablename__ = 'lab_incident_faults'

    id = Column(Integer, primary_key=True, index=True)
    incident_id = Column(Integer, ForeignKey('lab_incidents.id', ondelete='CASCADE'), nullable=False, index=True)
    equipment_id = Column(String(80), ForeignKey('lab_safety_equipment.id'), nullable=True)
    rule_code = Column(String(40), nullable=True)
    severity = Column(String(20), nullable=False)
    capture_path = Column(String(300), nullable=True)
    present_ratio = Column(Float, nullable=True)
    # None = el EPP falta; BATA_ABIERTA = está, pero mal puesto (falta leve).
    detail = Column(String(40), nullable=True)
    # Regla de la práctica que se incumplió (lab_practice_rules). None fuera de una práctica.
    practice_rule_id = Column(Integer, nullable=True, index=True)
    detected_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
