"""Configuración por variables de entorno (sin secretos escritos en el código).

Las variables se pueden definir en el sistema, en los .bat de inicio o en el archivo .env de la raíz del
backend (ver .env.example). El .env se lee al importar la app (app/__init__.py) y nunca pisa una variable
que ya esté definida.

Se usa como `from app.core import config` y `config.rostro_umbral()`. Archivos del paquete:
    entorno.py    raíz del proyecto, .env y lectura de variables
    red.py        orígenes web permitidos
    rostros.py    reconocimiento facial
    analisis.py   análisis de video y práctica
    telegram.py   notificaciones por Telegram
"""
from .analisis import (
    personas_imgsz, practica_reanudar_minutos, track_buffer_segundos, tracker_tipo, video_max_lado,
    vista_max_lado,
)
from .entorno import ENV_FILE, PROJECT_ROOT, cargar_env, env_bool, env_float, env_int
from .red import LAN_ORIGIN_REGEX, allow_lan_origins, cors_origins
from .rostros import (
    rostro_busqueda_segundos, rostro_confirmaciones, rostro_escalas, rostro_margen, rostro_mejores_muestras,
    rostro_modo_prueba, rostro_muestras, rostro_nitidez_min, rostro_otro_rostro_ratio, rostro_piso_px,
    rostro_proporcion_max, rostro_proporcion_min, rostro_puntaje_min, rostro_tamano_min, rostro_umbral,
    rostro_usar_escalas, rostro_verificar_segundos,
)
from .telegram import (
    telegram_activo, telegram_agrupar_segundos, telegram_antigua_minutos, telegram_chat_admin,
    telegram_incluir_nombre, telegram_token,
)
