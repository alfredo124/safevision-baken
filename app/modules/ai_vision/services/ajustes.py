"""Ajustes del análisis de video que vienen de variables de entorno (ver iniciar.bat y .env.example):
análisis por segundo, tamaño de imagen, análisis simultáneos y el resumen de rendimiento."""

from app.modules.reglas_lab.cumplimiento.motor import ComplianceConfig


def _max_fps_from_env() -> float:
    """Análisis por segundo y cámara fijado a mano (SAFEVISION_MAX_FPS, 2 por defecto)."""
    import os
    try:
        return max(0.5, float(os.environ.get('SAFEVISION_MAX_FPS', '2')))
    except ValueError:
        return 2.0


def _image_size_from_env() -> int:
    """Tamaño de imagen para YOLO (SAFEVISION_IMGSZ, 480 por defecto). Múltiplo de 32.
    480 desde el 2026-11-12 (antes 640): con los videos etiquetados del equipo da exactamente las mismas
    faltas y falsas alarmas que 640, y con 5 cámaras por turnos cada una se analiza cada ~3 s en vez de ~5."""
    import os
    try:
        value = int(os.environ.get('SAFEVISION_IMGSZ', '480'))
    except ValueError:
        return 480
    return min(1280, max(320, round(value / 32) * 32))


# Límite de análisis por cámara. Automático según la velocidad medida del equipo (performance.py);
# SAFEVISION_MAX_FPS, si está definida, manda. MAX_PROCESSING_FPS queda como valor inicial.
MAX_PROCESSING_FPS = _max_fps_from_env()


def max_processing_fps() -> float:
    """Límite vigente de análisis por segundo y cámara: el manual si existe, si no el medido."""
    import os
    from app.modules.ai_vision import performance
    if os.environ.get('SAFEVISION_MAX_FPS'):
        return _max_fps_from_env()
    return performance.profile()['auto_max_fps']


def performance_summary() -> dict:
    """Datos de rendimiento para GET /modules/ai_vision/rendimiento."""
    import os
    from app.modules.ai_vision import performance
    from .procesador import video_processor  # aquí: procesador.py importa este archivo
    return {**performance.profile(), 'max_fps': max_processing_fps(),
            'manual': bool(os.environ.get('SAFEVISION_MAX_FPS')), 'imgsz': _image_size_from_env(),
            'preparacion': video_processor.estado_preparacion()}


def _analysis_slots_from_env() -> int:
    """Análisis simultáneos al arrancar, hasta que se mide el equipo al iniciar la primera práctica
    (performance.plan_analysis decide entonces, salvo que SAFEVISION_ANALISIS_SIMULTANEOS esté definida)."""
    import os
    try:
        return max(1, int(os.environ.get('SAFEVISION_ANALISIS_SIMULTANEOS', '1')))
    except ValueError:
        return 1


def analysis_confidence(config: ComplianceConfig) -> float:
    """Umbral del detector de EPP durante el monitoreo: el mínimo que el motor acepta."""
    return config.min_equipment_confidence


# Sincronización video/recuadros durante la práctica: el video se retrasa lo mismo
# que tarda el análisis, para que cada recuadro coincida con el frame analizado.
MAX_SYNC_DELAY = 4.0
