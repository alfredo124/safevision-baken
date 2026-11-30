"""Latido del servidor: la hora en que se lo vio funcionando por última vez.

Se guarda cada LATIDO_SEGUNDOS en un archivo junto a la base de datos. Al arrancar sirve para saber cuánto
tiempo estuvo apagado el servidor: si fue un reinicio corto, la práctica en curso se retoma; si estuvo
apagado mucho tiempo, se cierra como interrumpida (ver practicas/reanudacion.py, preparar_reanudacion).
"""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

logger = logging.getLogger(__name__)

LATIDO_SEGUNDOS = 30
_hilo: threading.Thread | None = None


def ruta() -> Path | None:
    """Archivo del latido, en la carpeta de la base SQLite (en las pruebas, la temporal)."""
    from app.core.database import engine
    if engine.url.get_backend_name() != 'sqlite' or not engine.url.database:
        return None
    return Path(engine.url.database).resolve().with_name('servidor_latido.txt')


def leer() -> float | None:
    """Última vez (epoch) que el servidor estaba funcionando, o None si no hay registro."""
    archivo = ruta()
    try:
        return float(archivo.read_text(encoding='utf-8').strip()) if archivo and archivo.is_file() else None
    except (OSError, ValueError):
        return None


def escribir(momento: float | None = None) -> None:
    archivo = ruta()
    if archivo is None:
        return
    try:
        archivo.write_text(str(momento if momento is not None else time.time()), encoding='utf-8')
    except OSError:
        logger.warning('No se pudo guardar el latido del servidor en %s', archivo)


def iniciar() -> None:
    """Escribe el latido ahora y luego cada LATIDO_SEGUNDOS, en segundo plano."""
    global _hilo
    if _hilo is not None and _hilo.is_alive():
        return

    def bucle():
        while True:
            escribir()
            time.sleep(LATIDO_SEGUNDOS)

    _hilo = threading.Thread(target=bucle, daemon=True, name='latido-servidor')
    _hilo.start()
