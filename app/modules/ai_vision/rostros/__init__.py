"""Rostros: detección (YuNet), huella (SFace) e identificación por similitud coseno.

Usa los modelos de OpenCV de opencv_zoo, sin entrenar nada:
  modelos_rostro/face_detection_yunet_2023mar.onnx   (cv2.FaceDetectorYN)
  modelos_rostro/face_recognition_sface_2021dec.onnx (cv2.FaceRecognizerSF, huella de 128 valores)

Los modelos se cargan una sola vez, la primera vez que se usan. No se guardan fotos: solo la huella.
Los parámetros (umbral, tamaño mínimo, nitidez, puntaje) están en app/core/config/rostros.py.

Archivos del paquete:
    modelos.py      ServicioRostros (detección y huella) y validación de cada rostro
    comparacion.py  similitud, decisión entre candidatas y reconocimiento en la práctica
    huellas.py      guardar y leer huellas, imagen del navegador
    diagnostico.py  registro de las pruebas guiadas (tools/prueba_rostros.py)
"""
from .comparacion import crear_reconocedor, decidir, identificar, normalizar, puntajes, similitud
from .huellas import a_bytes, decodificar_imagen, desde_bytes, escalas_a_bytes, huella_muestra
from .modelos import DIMENSION, ModelosNoDisponibles, Rostro, ServicioRostros, Validacion, proporcion_rostro, servicio_rostros

__all__ = [
    'DIMENSION', 'ModelosNoDisponibles', 'Rostro', 'ServicioRostros', 'Validacion', 'a_bytes', 'crear_reconocedor',
    'decidir', 'decodificar_imagen', 'desde_bytes', 'escalas_a_bytes', 'huella_muestra', 'identificar', 'normalizar',
    'proporcion_rostro', 'puntajes', 'servicio_rostros', 'similitud',
]
