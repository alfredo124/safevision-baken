"""Descarga los modelos que no están en Git (lo llama instalar.bat, una vez, con internet).

- yolo11n-pose.pt: personas y pose (Ultralytics).
- modelos_rostro/: detector YuNet y reconocedor SFace de opencv_zoo (reconocimiento facial).

Solo descarga lo que falta o está incompleto; si todo está, no se conecta a nada. Después SafeVision
funciona sin internet. Uso: python tools\\descargar_modelos.py
"""
from __future__ import annotations

import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# (archivo, URL, tamaño mínimo en bytes). El mínimo descarta descargas cortadas y punteros de Git LFS
# (archivos de ~130 bytes que no sirven como modelo).
MODELOS = [
    ('yolo11n-pose.pt',
     'https://github.com/ultralytics/assets/releases/download/v8.4.0/yolo11n-pose.pt', 5_000_000),
    ('modelos_rostro/face_detection_yunet_2023mar.onnx',
     'https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx',
     200_000),
    ('modelos_rostro/face_recognition_sface_2021dec.onnx',
     'https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx',
     30_000_000),
]


def _valido(path: Path, minimo: int) -> bool:
    return path.exists() and path.stat().st_size >= minimo


def descargar(nombre: str, url: str, minimo: int) -> bool:
    destino = ROOT / nombre
    if _valido(destino, minimo):
        print(f'[OK] {nombre} ya está ({destino.stat().st_size / 1e6:.1f} MB)')
        return True
    destino.parent.mkdir(parents=True, exist_ok=True)
    parcial = destino.with_suffix(destino.suffix + '.part')
    print(f'Descargando {nombre} ...')
    try:
        request = urllib.request.Request(url, headers={'User-Agent': 'SafeVision-instalador'})
        with urllib.request.urlopen(request, timeout=60) as respuesta, open(parcial, 'wb') as archivo:
            while bloque := respuesta.read(1 << 20):
                archivo.write(bloque)
    except OSError as error:
        parcial.unlink(missing_ok=True)
        print(f'[ERROR] No se pudo descargar {nombre}: {error}')
        return False
    if not _valido(parcial, minimo):
        tamano = parcial.stat().st_size
        parcial.unlink(missing_ok=True)
        print(f'[ERROR] {nombre} llegó incompleto ({tamano} bytes). ¿Puntero de Git LFS o descarga cortada?')
        return False
    parcial.replace(destino)
    print(f'[OK] {nombre} ({destino.stat().st_size / 1e6:.1f} MB)')
    return True


def main() -> int:
    resultados = [descargar(*modelo) for modelo in MODELOS]
    if not all(resultados):
        print('Faltan modelos. Revisa la conexión y vuelve a ejecutar: python tools\\descargar_modelos.py')
        return 1
    print('Modelos listos: SafeVision puede usarse sin internet.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
