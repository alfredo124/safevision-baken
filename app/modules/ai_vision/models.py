from sqlalchemy import Column, Integer, String, Boolean, DateTime, Float, func
from datetime import datetime
from app.core.database import Base

class Camera(Base):
    __tablename__ = 'cameras'
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    laboratory_type = Column(String, nullable=False) # QUIMICA o FISICA
    stream_url = Column(String, nullable=False)
    # STREAM: webcam/RTSP/archivo abierto por el servidor. BROWSER: estación de cámara del navegador.
    source_type = Column(String, nullable=False, default='STREAM', server_default='STREAM')
    output_stream_url = Column(String, nullable=True)
    ip_address = Column(String, nullable=True)
    username = Column(String, nullable=True)
    password = Column(String, nullable=True)
    confidence_threshold = Column(Float, nullable=False, default=0.5, server_default='0.5')
    processing_fps = Column(Integer, nullable=False, default=10, server_default='20')
    is_active = Column(Boolean, default=True)  # False = eliminada (fila oculta que conserva el historial)
    # Apagada por un usuario: no se lee ni se analiza, pero conserva configuración, taller e historial y
    # se puede volver a encender. Distinto de "desconectada" (la fuente falla; ver router.estado_camara).
    enabled = Column(Boolean, nullable=False, default=True, server_default='1')
    # Videos subidos: el archivo original intacto (stream_url apunta a la copia que se analiza).
    original_path = Column(String, nullable=True)
    # Lado máximo con que se analiza un video subido; None = automático según el equipo.
    analysis_side = Column(Integer, nullable=True)
    overlay_enabled = Column(Boolean, default=True)
    status = Column(String, nullable=False, default='offline', server_default='offline')
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow, server_default=func.current_timestamp())
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow,
                         server_default=func.current_timestamp())
