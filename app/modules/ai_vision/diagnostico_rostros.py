"""Registro de diagnóstico del reconocimiento facial durante una práctica (solo para calibrar).

Se activa sin reiniciar el servidor: tools/prueba_rostros.py escribe en ARCHIVO_ACTIVO la ruta del
registro (.jsonl) y lo borra al terminar. Mientras está activo se guarda, con la hora del PC:
  - intento: cada reconocimiento que hace la práctica (puntajes con y sin perfiles por tamaño, decisión).
  - control: medición extra de las personas ya identificadas (1 por segundo y persona) para ver si el
    nombre asignado sigue siendo el correcto. No cambia ninguna asignación.
  - cuadro: personas seguidas y su identidad (2 veces por segundo y cámara).
No guarda imágenes, solo números.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
CARPETA = PROJECT_ROOT / 'grabaciones' / 'diagnostico_rostros'
ARCHIVO_ACTIVO = CARPETA / 'activo.txt'
# Instrucción en curso de la prueba guiada, para mostrarla en la web (cartel, vibración y voz).
ARCHIVO_FASE = CARPETA / 'fase.json'

_lock = threading.Lock()
_cache: tuple[float, Path | None] = (0.0, None)
_ultimo: dict[tuple, float] = {}  # (tipo, cámara, track) -> última vez registrado (limita el volumen)


def destino() -> Path | None:
    """Ruta del registro activo, o None. Se revisa como mucho una vez por segundo."""
    global _cache
    ahora = time.monotonic()
    if ahora - _cache[0] < 1.0:
        return _cache[1]
    try:
        texto = ARCHIVO_ACTIVO.read_text(encoding='utf-8').strip() if ARCHIVO_ACTIVO.exists() else ''
        ruta = Path(texto) if texto else None
    except OSError:
        ruta = None
    _cache = (ahora, ruta)
    return ruta


def activo() -> bool:
    return destino() is not None


def toca(tipo: str, camara, track, cada: float) -> bool:
    """True si pasó `cada` segundos desde el último registro de ese tipo, cámara y track."""
    clave, ahora = (tipo, camara, track), time.monotonic()
    with _lock:
        if ahora - _ultimo.get(clave, -1e9) < cada:
            return False
        _ultimo[clave] = ahora
        return True


def registrar(evento: dict) -> None:
    ruta = destino()
    if ruta is None:
        return
    linea = json.dumps({'t': round(time.time(), 3), **evento}, ensure_ascii=False, default=_a_json)
    with _lock:
        try:
            with open(ruta, 'a', encoding='utf-8') as archivo:
                archivo.write(linea + '\n')
        except OSError:
            pass


def fase_actual() -> dict:
    """Instrucción de la prueba guiada en curso: {'activa': False} si no hay prueba."""
    if not activo():
        return {'activa': False}
    try:
        datos = json.loads(ARCHIVO_FASE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {'activa': True, 'id': 0, 'texto': 'Prueba de reconocimiento en curso', 'restante': None}
    restante = datos.get('hasta')
    return {**datos, 'activa': True,
            'restante': max(0, round(restante - time.time())) if isinstance(restante, (int, float)) else None}


def _a_json(valor):
    try:
        return float(valor)
    except (TypeError, ValueError):
        return str(valor)
