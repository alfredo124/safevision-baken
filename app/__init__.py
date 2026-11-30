import os

# SafeVision funciona sin internet: Ultralytics no comprueba la conexión al importarse
# ni envía estadísticas de uso. Los pesos (best.pt, yolo11n-pose.pt) están en la raíz del repo.
os.environ.setdefault('YOLO_OFFLINE', '1')

# Variables del archivo .env (si existe), antes de que se lean: la base de datos, Telegram, etc.
from app.core.config import cargar_env  # noqa: E402

cargar_env()
