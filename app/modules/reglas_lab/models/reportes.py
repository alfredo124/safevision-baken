"""Tabla de reportes emitidos, con su huella para verificarlos."""

from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, ForeignKey, Integer, JSON, String

from app.core.database import Base


class IssuedReport(Base):
    """Reporte SST emitido (al abrir el documento para imprimir o guardar en PDF).

    Guarda el periodo, los laboratorios incluidos y la huella SHA-256 del contenido. Con eso se puede
    comprobar más adelante que un PDF entregado corresponde a los datos: se recalcula el reporte con el
    mismo periodo y alcance y se compara la huella.
    """
    __tablename__ = 'lab_reports'

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(40), nullable=False, unique=True, index=True)
    period_start = Column(DateTime(timezone=True), nullable=False)
    period_end = Column(DateTime(timezone=True), nullable=False)
    # Laboratorios incluidos al emitir (lista explícita: "todos" de hoy no es "todos" de mañana).
    workshop_ids = Column(JSON, nullable=False)
    # Filtros elegidos en la pantalla, con sus nombres de ese momento.
    filters = Column(JSON, nullable=True)
    responsible = Column(String(160), nullable=True)  # "Responsable SST" que figura en el documento
    fingerprint = Column(String(64), nullable=False, index=True)
    # Cómo se calculó la huella (ver reportes/reporte.py). None = 1: emitido antes de que existiera.
    fingerprint_version = Column(Integer, nullable=True)
    summary = Column(JSON, nullable=True)  # totales del reporte, para listar sin recalcular
    generated_by = Column(Integer, ForeignKey('users.id'), nullable=True)
    generated_by_name = Column(String(120), nullable=True)
    generated_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc), index=True)
