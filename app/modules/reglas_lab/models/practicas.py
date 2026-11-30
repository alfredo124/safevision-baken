"""Tablas de prácticas: sesiones, reglas vigentes en cada práctica, participantes y verificaciones
manuales de EPP."""

from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, JSON, String, UniqueConstraint

from app.core.database import Base


class PracticeSession(Base):
    """Una práctica en un laboratorio: desde "Iniciar práctica" hasta "Finalizar práctica".

    Es el registro de lo ocurrido en la sala: las incidencias detectadas durante la práctica guardan
    su session_id. El nombre del laboratorio y del local se copian al iniciar, igual que en las
    incidencias, para que el historial no cambie si después se renombran.
    """
    __tablename__ = 'lab_practice_sessions'

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(40), nullable=False, unique=True, index=True)
    workshop_id = Column(Integer, ForeignKey('lab_workshops.id'), nullable=False, index=True)
    workshop_name = Column(String(120), nullable=True)
    campus_name = Column(String(120), nullable=True)
    laboratory_type = Column(String(20), nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc), index=True)
    started_by = Column(Integer, ForeignKey('users.id'), nullable=True)
    ended_at = Column(DateTime(timezone=True), nullable=True)  # None = en curso
    ended_by = Column(Integer, ForeignKey('users.id'), nullable=True)
    # FINALIZADA: la cerró un usuario. INTERRUMPIDA: el servidor se apagó con la práctica en curso
    # (ended_at es entonces la última actividad conocida, no la hora exacta).
    end_reason = Column(String(20), nullable=True)
    # Reglas de EPP que se exigieron en esta práctica. La configuración del laboratorio se reemplaza al
    # guardarla, así que aquí queda la copia: [{"since": ISO, "rules": [{equipment_id, name, rule_code,
    # severity, manual_verification}]}]. Hay una versión nueva por cada cambio hecho con la práctica en
    # curso. None en prácticas anteriores a este registro.
    rules_snapshot = Column(JSON, nullable=True)


class PracticeRule(Base):
    """Regla de EPP que se aplicó en una práctica: lo que se exigía, con qué código y gravedad, y el
    protocolo que la respaldaba. Las faltas de la práctica apuntan a la regla que incumplieron
    (practice_rule_id), así cada práctica queda con sus incidencias y las reglas aplicadas.

    Si las reglas cambian con la práctica en curso, las filas vigentes se cierran (until) y se agregan
    las nuevas con version + 1. until None = vigente mientras la práctica siga abierta.
    """
    __tablename__ = 'lab_practice_rules'

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(Integer, ForeignKey('lab_practice_sessions.id', ondelete='CASCADE'), nullable=False, index=True)
    version = Column(Integer, nullable=False, default=1)
    since = Column(DateTime(timezone=True), nullable=False)
    until = Column(DateTime(timezone=True), nullable=True)
    equipment_id = Column(String(80), nullable=False)  # sin ForeignKey: se conserva aunque el EPP cambie
    equipment_name = Column(String(120), nullable=True)
    rule_code = Column(String(40), nullable=True)
    severity = Column(String(20), nullable=False)
    manual_verification = Column(Boolean, nullable=False, default=False)
    protocol_id = Column(Integer, nullable=True)
    protocol_file = Column(String(200), nullable=True)
    protocol_sha256 = Column(String(64), nullable=True)
    protocol_version = Column(String(40), nullable=True)
    source_page = Column(Integer, nullable=True)
    source_text = Column(String(1000), nullable=True)


class PracticeParticipant(Base):
    """Persona que participa en una práctica: se listan antes de iniciarla (y se pueden agregar después).
    Mientras la lista no esté vacía, el reconocimiento facial busca solo entre ellas.

    Sin ForeignKey a la persona: el registro de la práctica se conserva aunque la persona se elimine; el
    nombre y el código quedan copiados.
    """
    __tablename__ = 'lab_practica_participantes'
    __table_args__ = (UniqueConstraint('session_id', 'persona_id', name='uq_practica_participante'),)

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(Integer, ForeignKey('lab_practice_sessions.id', ondelete='CASCADE'), nullable=False, index=True)
    persona_id = Column(Integer, nullable=False, index=True)
    persona_nombre = Column(String(160), nullable=False)
    persona_codigo = Column(String(40), nullable=True)
    persona_tipo = Column(String(20), nullable=True)
    al_iniciar = Column(Boolean, nullable=False, default=True)  # False: agregada con la práctica en curso
    added_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    added_by_name = Column(String(120), nullable=True)


class PracticeCheck(Base):
    """Verificación manual de una regla que la cámara no detecta (p. ej. botas o vestimenta), hecha por el
    encargado durante la práctica. "Todos cumplen" se guarda sin persona; cada incumplimiento, con la
    persona y la incidencia que se registró (enlazada a la regla de la práctica)."""
    __tablename__ = 'lab_practica_verificaciones'

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(Integer, ForeignKey('lab_practice_sessions.id', ondelete='CASCADE'), nullable=False, index=True)
    practice_rule_id = Column(Integer, nullable=True, index=True)
    equipment_id = Column(String(80), nullable=False)
    cumple = Column(Boolean, nullable=False)
    persona_id = Column(Integer, nullable=True)
    persona_nombre = Column(String(160), nullable=True)
    observacion = Column(String(300), nullable=True)
    incident_id = Column(Integer, nullable=True)
    verified_by = Column(Integer, ForeignKey('users.id'), nullable=True)
    verified_by_name = Column(String(120), nullable=True)
    verified_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
