"""Comparar huellas: similitud coseno, decidir entre candidatas (umbral y margen) y la función que
reconoce a las personas durante la práctica."""

from __future__ import annotations

from typing import TYPE_CHECKING, Iterable

import numpy as np

from app.core import config

if TYPE_CHECKING:  # solo para la anotación: modelos.py importa este archivo
    from .modelos import ServicioRostros


def normalizar(vector: np.ndarray) -> np.ndarray:
    norma = float(np.linalg.norm(vector))
    return (vector / norma).astype(np.float32) if norma > 0 else vector.astype(np.float32)


def similitud(a: np.ndarray, b: np.ndarray) -> float:
    """Similitud coseno. Si `b` es una matriz (muestra original + reducidas), la mejor de sus filas."""
    if b.ndim == 2:
        return float(np.max(b @ normalizar(a) / np.maximum(np.linalg.norm(b, axis=1), 1e-12)))
    return float(np.dot(normalizar(a), normalizar(b)))


def puntajes(huella: np.ndarray, candidatos: Iterable[tuple[int, np.ndarray]]) -> list[tuple[int, float]]:
    """Puntaje de cada persona, de la más parecida a la menos.

    El puntaje es la media de sus `rostro_mejores_muestras` muestras más parecidas (no solo la mejor):
    así una sola muestra atípica (otra luz, otra distancia) no hace que esa persona "gane" con todos.
    """
    por_persona: dict[int, list[float]] = {}
    for persona_id, otra in candidatos:
        por_persona.setdefault(persona_id, []).append(similitud(huella, otra))
    k = max(1, config.rostro_mejores_muestras())
    lista = [(pid, float(np.mean(sorted(valores, reverse=True)[:k]))) for pid, valores in por_persona.items()]
    return sorted(lista, key=lambda item: item[1], reverse=True)


def decidir(lista: list[tuple[int, float]], umbral: float | None = None,
            margen: float | None = None) -> tuple[int, float] | None:
    """La primera persona de `puntajes()` si supera el umbral y le saca `margen` a la segunda; si no, None.

    El margen evita asignar a alguien cuando el rostro se parece casi igual a dos personas registradas
    (típico con rostros pequeños o borrosos, cuyas huellas se parecen a todas).
    """
    umbral = config.rostro_umbral() if umbral is None else umbral
    margen = config.rostro_margen() if margen is None else margen
    if not lista or lista[0][1] < umbral:
        return None
    if len(lista) > 1 and lista[0][1] - lista[1][1] < margen:
        return None
    return lista[0]


def identificar(huella: np.ndarray, candidatos: Iterable[tuple[int, np.ndarray]],
                umbral: float | None = None, margen: float | None = None) -> tuple[int, float] | None:
    return decidir(puntajes(huella, candidatos), umbral, margen)


def crear_reconocedor(candidatos: list[tuple[int, np.ndarray]], servicio: 'ServicioRostros | None' = None,
                      camara=None):
    """Función reconocer(frame, caja_persona, tipo='intento') -> (persona_id, similitud) | None para la práctica.

    Busca el rostro solo en la mitad superior de la caja de la persona (más rápido y sin confundir
    con el rostro de otra persona cercana). Rostros más pequeños que el mínimo no se intentan.
    Con el diagnóstico activo (tools/prueba_rostros.py) cada intento queda en el registro.
    """
    from app.modules.ai_vision.rostros import diagnostico as diag

    # Se lee del paquete al usarla: así las pruebas pueden reemplazar rostros.servicio_rostros.
    from app.modules.ai_vision import rostros
    servicio = servicio or rostros.servicio_rostros
    # Solo las muestras originales (fila 0 de cada matriz), para comparar en el diagnóstico.
    originales = [(pid, h[0] if h.ndim == 2 else h) for pid, h in candidatos]

    def reconocer(frame, caja, tipo='intento'):
        registro = diag.activo()
        evento = {'ev': tipo, 'camara': camara, 'caja': [round(float(v)) for v in caja]}
        alto, ancho = frame.shape[:2]
        x1, y1, x2, y2 = caja
        margen = 0.15 * (x2 - x1)
        cx1, cy1 = max(0, int(x1 - margen)), max(0, int(y1 - 0.05 * (y2 - y1)))
        cx2, cy2 = min(ancho, int(x2 + margen)), min(alto, int(y1 + 0.55 * (y2 - y1)))
        if cx2 - cx1 < 20 or cy2 - cy1 < 20:
            return None
        recorte = np.ascontiguousarray(frame[cy1:cy2, cx1:cx2])
        lista = servicio.detectar_rostros(recorte)
        if not lista or lista[0].ancho < config.rostro_tamano_min():
            if registro:
                extra = {}
                if lista and lista[0].ancho >= 40:
                    # Solo diagnóstico: a quién se parecería un rostro pequeño (no se usa para poner nombres),
                    # para decidir con datos si se puede bajar el mínimo.
                    pequeno = puntajes(servicio.huella(recorte, lista[0]), candidatos)
                    extra = {'ranking_pequeno': [[pid, round(v, 3)] for pid, v in pequeno[:3]],
                             'decision_pequeno': (decidir(pequeno) or [None])[0]}
                diag.registrar({**evento, 'resultado': 'sin_rostro' if not lista else 'rostro_pequeno',
                                'ancho_px': round(lista[0].ancho, 1) if lista else None, **extra})
            return None
        huella = servicio.huella(recorte, lista[0])
        ranking = puntajes(huella, candidatos)
        decision = decidir(ranking)
        if registro:
            sin = puntajes(huella, originales)
            diag.registrar({**evento, 'resultado': 'reconocido' if decision else 'sin_identificar',
                            'ancho_px': round(lista[0].ancho, 1), 'puntaje_det': round(lista[0].puntaje, 3),
                            'nitidez': round(servicio.nitidez(recorte, lista[0]), 1),
                            'ranking': [[pid, round(v, 3)] for pid, v in ranking[:3]],
                            'ranking_sin_escalas': [[pid, round(v, 3)] for pid, v in sin[:3]],
                            'decision_sin_escalas': (decidir(sin) or [None])[0],
                            'decision': decision[0] if decision else None})
        return decision

    return reconocer
