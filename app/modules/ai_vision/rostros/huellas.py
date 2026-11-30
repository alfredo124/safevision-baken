"""Huellas guardadas en la base: de y hacia bytes, varias escalas por muestra, e imagen recibida del
navegador."""

from __future__ import annotations

import numpy as np

from app.core import config

from .modelos import DIMENSION


def a_bytes(huella: np.ndarray) -> bytes:
    return np.asarray(huella, dtype=np.float32).reshape(DIMENSION).tobytes()


def desde_bytes(datos: bytes) -> np.ndarray:
    return np.frombuffer(datos, dtype=np.float32).copy()


def escalas_a_bytes(matriz: np.ndarray | None) -> bytes | None:
    return None if matriz is None else np.asarray(matriz, dtype=np.float32).reshape(-1, DIMENSION).tobytes()


def huella_muestra(embedding: bytes, escalas: bytes | None, usar_escalas: bool | None = None) -> np.ndarray:
    """Huella con la que se compara una muestra: la original o, con escalas, la matriz original + reducidas."""
    original = desde_bytes(embedding)
    usar_escalas = config.rostro_usar_escalas() if usar_escalas is None else usar_escalas
    if not usar_escalas or not escalas:
        return original
    return np.vstack([original.reshape(1, DIMENSION), desde_bytes(escalas).reshape(-1, DIMENSION)])


def decodificar_imagen(datos: bytes):
    """JPEG/PNG -> imagen BGR, o None si no es una imagen."""
    import cv2

    if not datos:
        return None
    return cv2.imdecode(np.frombuffer(datos, dtype=np.uint8), cv2.IMREAD_COLOR)
