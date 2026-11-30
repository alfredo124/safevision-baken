from pydantic import BaseModel, ConfigDict, Field
from typing import Literal, Optional
from datetime import datetime

class CameraBase(BaseModel):
    name: str
    laboratory_type: Literal['QUIMICA', 'FISICA']
    stream_url: str
    output_stream_url: Optional[str] = None
    ip_address: Optional[str] = None
    confidence_threshold: float = Field(default=0.5, ge=0, le=1)
    processing_fps: int = Field(default=10, ge=1, le=60)
    is_active: bool = True
    overlay_enabled: bool = True

class CameraCreate(CameraBase):
    username: Optional[str] = None
    password: Optional[str] = None

class CameraResponse(CameraBase):
    id: int
    source_type: Literal['STREAM', 'BROWSER'] = 'STREAM'
    station_connected: bool = False  # cámara de navegador que ya transmite una estación
    enabled: bool = True
    # activa | apagada (la apagó un usuario) | desconectada (la fuente no responde: se reintenta sola)
    estado: Literal['activa', 'apagada', 'desconectada'] = 'activa'
    tipo_fuente: Literal['video', 'navegador', 'camara'] = 'camara'
    tiene_original: bool = False
    analysis_side: Optional[int] = None
    lado_auto: Optional[int] = None  # videos: tamaño que elige "Automático" en el equipo del backend
    has_credentials: bool = False
    created_at: datetime
    updated_at: datetime
    status: str

    model_config = ConfigDict(from_attributes=True)


class CameraUpdate(BaseModel):
    """Parámetros editables de una cámara (solo los que se envían cambian)."""
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    laboratory_type: Optional[Literal['QUIMICA', 'FISICA']] = None
    stream_url: Optional[str] = Field(default=None, min_length=1, max_length=500)  # solo cámaras IP/webcam
    username: Optional[str] = None
    password: Optional[str] = None  # vacío = se mantiene la actual
    confidence_threshold: Optional[float] = Field(default=None, ge=0.05, le=0.95)
    processing_fps: Optional[int] = Field(default=None, ge=1, le=30)
    overlay_enabled: Optional[bool] = None
    analysis_side: Optional[int] = Field(default=None, ge=0, le=4096)  # 0 = automático


class AvailableCameraResponse(BaseModel):
    device_index: int
    name: str
    stream_url: str
    width: int
    height: int


class BrowserCameraCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    laboratory_type: Literal['QUIMICA', 'FISICA']
