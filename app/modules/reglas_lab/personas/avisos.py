"""Avisos informativos de identidad durante la práctica (persona PERDIDA o RECUPERADA).

No son faltas de EPP ni crean incidencias: viven en memoria (los últimos MAXIMO) y se anuncian por el
mismo canal de eventos que las alertas (/ws/events, tema 'identidad'); la web los pide a
GET /modules/reglas_lab/personas/avisos con los permisos del usuario.
"""
from __future__ import annotations

import itertools
import threading
from collections import deque
from datetime import datetime, timezone

from app.core import events

MAXIMO = 100
_lock = threading.Lock()
_avisos: deque[dict] = deque(maxlen=MAXIMO)
_ids = itertools.count(1)

TEXTOS = {
    'PERDIDO': '{nombre}: no se la encuentra en la cámara desde hace {segundos:.0f} s.',
    'RECUPERADO': '{nombre} volvió a ser reconocida.',
}


def publicar(workshop_id: int | None, camera_id: int, aviso, busqueda_segundos: float = 15.0) -> dict:
    """Guarda el aviso (cumplimiento/identidad.AvisoIdentidad) y avisa a las pantallas."""
    with _lock:
        registro = {
            'id': next(_ids),
            'workshop_id': workshop_id,
            'camera_id': camera_id,
            'persona_id': aviso.persona_id,
            'nombre': aviso.nombre,
            'tipo': aviso.tipo,
            'texto': TEXTOS.get(aviso.tipo, '{nombre}').format(nombre=aviso.nombre, segundos=busqueda_segundos),
            'created_at': datetime.now(timezone.utc).isoformat(),
        }
        _avisos.append(registro)
    events.notify('identidad')
    return registro


def recientes(workshop_ids: set[int] | None, desde_id: int = 0) -> list[dict]:
    """Avisos de esos laboratorios (None = todos), del más nuevo al más antiguo."""
    with _lock:
        lista = list(_avisos)
    return [a for a in reversed(lista)
            if a['id'] > desde_id and (workshop_ids is None or a['workshop_id'] in workshop_ids)]


def limpiar() -> None:
    with _lock:
        _avisos.clear()
