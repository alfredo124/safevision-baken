from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, JSON, LargeBinary, String, UniqueConstraint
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
    # Grupo o chat de Telegram que recibe las alertas del laboratorio (app/core/notificaciones.py).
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
