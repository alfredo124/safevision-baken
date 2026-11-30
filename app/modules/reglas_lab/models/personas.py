"""Tablas de personas registradas, sus laboratorios, muestras de rostro y capturas de reconocimiento."""

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean, Column, DateTime, Float, ForeignKey, Integer, JSON, LargeBinary, String, UniqueConstraint,
)

from app.core.database import Base


class Persona(Base):
    """Persona registrada para el reconocimiento facial (propuesta del docente, solo con consentimiento).

    Sin consentimiento no se guardan huellas ni se la reconoce. Al desactivarla, eliminarla o retirar
    el consentimiento, sus huellas se borran.
    """
    __tablename__ = 'lab_personas'

    id = Column(Integer, primary_key=True, index=True)
    nombres = Column(String(160), nullable=False)
    codigo = Column(String(40), nullable=True, unique=True)  # código de estudiante (opcional)
    tipo = Column(String(20), nullable=False, default='ESTUDIANTE')  # ESTUDIANTE | DOCENTE | VISITANTE
    workshop_id = Column(Integer, ForeignKey('lab_workshops.id'), nullable=True, index=True)
    consentimiento = Column(Boolean, nullable=False, default=False)
    consentimiento_fecha = Column(DateTime(timezone=True), nullable=True)
    consentimiento_registrado_por = Column(Integer, ForeignKey('users.id'), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))


class PersonaLaboratorio(Base):
    """Laboratorios en los que participa una persona. Se registra una sola vez (Persona.workshop_id es el
    laboratorio donde se registró, que es quien la edita) y después solo se agrega a otros laboratorios."""
    __tablename__ = 'lab_persona_laboratorios'
    __table_args__ = (UniqueConstraint('persona_id', 'workshop_id', name='uq_persona_laboratorio'),)

    id = Column(Integer, primary_key=True, index=True)
    persona_id = Column(Integer, ForeignKey('lab_personas.id', ondelete='CASCADE'), nullable=False, index=True)
    workshop_id = Column(Integer, ForeignKey('lab_workshops.id', ondelete='CASCADE'), nullable=False, index=True)
    added_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    added_by_name = Column(String(120), nullable=True)


class PersonaRostro(Base):
    """Huella de un rostro (128 float32 de SFace guardados como bytes). No se guarda la foto."""
    __tablename__ = 'lab_persona_rostros'

    id = Column(Integer, primary_key=True, index=True)
    persona_id = Column(Integer, ForeignKey('lab_personas.id', ondelete='CASCADE'), nullable=False, index=True)
    embedding = Column(LargeBinary, nullable=False)
    # Huellas de la misma foto reducida a rostros más pequeños (simulan a la persona lejos de la cámara).
    # Se calculan al registrar la muestra porque la foto no se guarda. None en muestras anteriores.
    escalas = Column(LargeBinary, nullable=True)
    calidad = Column(Float, nullable=True)  # puntaje del detector de rostros (0-1)
    origen = Column(String(40), nullable=False)  # 'navegador' o el id de la cámara
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))


class RostroCaptura(Base):
    """Cada intento de captura de rostro con su contexto: muestras (aceptadas o rechazadas) y pruebas de
    reconocimiento. Nunca guarda la imagen: solo medidas, decisión y los umbrales vigentes, para revisar
    si los filtros están bien calibrados.
    """
    __tablename__ = 'lab_rostro_capturas'

    id = Column(Integer, primary_key=True, index=True)
    tipo = Column(String(20), nullable=False)  # MUESTRA | PRUEBA
    # Persona a la que se intenta añadir la muestra (MUESTRA). Sin ForeignKey: el registro de calibración
    # se conserva aunque la persona se elimine (sus huellas sí se borran).
    persona_id = Column(Integer, nullable=True, index=True)
    rostro_id = Column(Integer, nullable=True)  # muestra creada (lab_persona_rostros.id), si se aceptó
    usuario_id = Column(Integer, ForeignKey('users.id'), nullable=True)
    origen = Column(String(20), nullable=False)  # NAVEGADOR | CAMARA
    camera_id = Column(Integer, nullable=True)
    imagen_ancho = Column(Integer, nullable=True)
    imagen_alto = Column(Integer, nullable=True)
    rostros = Column(Integer, nullable=False, default=0)  # rostros detectados en la imagen
    rostro_ancho_px = Column(Float, nullable=True)
    rostro_proporcion = Column(Float, nullable=True)  # ancho del rostro / lado corto de la imagen
    puntaje = Column(Float, nullable=True)  # confianza del detector (facilidad de detección)
    nitidez = Column(Float, nullable=True)  # varianza del laplaciano del rostro alineado 112x112
    aceptada = Column(Boolean, nullable=False, default=False)
    motivo = Column(String(300), nullable=True)  # motivo del rechazo mostrado al usuario
    motivo_normal = Column(String(300), nullable=True)  # lo que diría el filtro normal (modo de prueba)
    modo_prueba = Column(Boolean, nullable=False, default=False)
    # PRUEBA: resultado del reconocimiento
    reconocida_id = Column(Integer, nullable=True)
    similitud = Column(Float, nullable=True)
    parametros = Column(JSON, nullable=True)  # umbrales vigentes en ese momento
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc), index=True)
