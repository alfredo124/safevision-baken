import os

# SafeVision funciona sin internet: Ultralytics no comprueba la conexión al importarse
# ni envía estadísticas de uso. Los pesos (best.pt, yolo11n-pose.pt) están en la raíz del repo.
os.environ.setdefault('YOLO_OFFLINE', '1')
