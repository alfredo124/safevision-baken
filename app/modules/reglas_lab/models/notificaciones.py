"""Tabla de mensajes de Telegram enviados (o que fallaron)."""

from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Integer, String

from app.core.database import Base


class Notificacion(Base):
    """Mensaje de Telegram enviado (o que falló): registro para revisar los avisos en la Bitácora.
    Solo texto: nunca capturas ni rostros."""
    __tablename__ = 'lab_notificaciones'

    id = Column(Integer, primary_key=True, index=True)
    tipo = Column(String(20), nullable=False)  # ALERTA | SIN_VALIDAR | PRACTICA | PRUEBA
    workshop_id = Column(Integer, nullable=True, index=True)
    destino = Column(String(20), nullable=False)  # LABORATORIO | ADMINISTRADOR (.env) | PERSONA (usuario)
    chat_id = Column(String(64), nullable=False)
    codigos = Column(String(500), nullable=True)  # incidencias incluidas, separadas por comas
    texto = Column(String(4000), nullable=False)
    enviado = Column(Boolean, nullable=False, default=False)
    intentos = Column(Integer, nullable=False, default=0)
    error = Column(String(300), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc), index=True)
