"""Parámetros del reconocimiento facial (SAFEVISION_ROSTRO_*): umbral, margen, tamaño mínimo, nitidez,
muestras y tiempos de búsqueda."""

import os

from .entorno import env_float, env_int


def rostro_umbral() -> float:
    """Similitud coseno mínima para dar por reconocida a una persona (SFace). OpenCV propone 0.363 para
    fotos de calidad, pero con la cámara del laboratorio las muestras de dos personas distintas llegaron a
    0.41 entre sí y casi todos salían como la misma persona (medido el 2026-11-28); por eso 0.45.
    Subirlo da menos confusiones y más "Sin identificar". SAFEVISION_ROSTRO_UMBRAL."""
    return env_float('SAFEVISION_ROSTRO_UMBRAL', 0.45)


def rostro_margen() -> float:
    """Diferencia mínima entre la persona más parecida y la segunda. Si el rostro se parece casi igual a
    dos personas, queda "Sin identificar" en vez de adivinar. SAFEVISION_ROSTRO_MARGEN."""
    return env_float('SAFEVISION_ROSTRO_MARGEN', 0.06)


def rostro_mejores_muestras() -> int:
    """Cuántas de las muestras más parecidas de cada persona se promedian para su puntaje (1 = solo la
    mejor). Con 2, una muestra atípica no decide sola. SAFEVISION_ROSTRO_MEJORES."""
    return env_int('SAFEVISION_ROSTRO_MEJORES', 2)


def rostro_verificar_segundos() -> float:
    """Durante la práctica: verificación periódica del rostro de quien ya tiene nombre, cada tantos segundos.
    0 (por defecto) = solo tras un evento (cruce, reaparición o nombre supuesto), que gasta mucho menos: en
    las pruebas del 2026-11-28/29, fuera de esos eventos el rostro siempre confirmó el mismo nombre.
    SAFEVISION_ROSTRO_VERIFICAR_S."""
    return env_float('SAFEVISION_ROSTRO_VERIFICAR_S', 0.0)


def rostro_escalas() -> list[int]:
    """Registro: anchos de rostro (px) a los que se reduce cada muestra para guardar huellas extra, como si
    la persona estuviera lejos de la cámara. Solo se usan los menores que el rostro original. Vacío = no
    se generan. SAFEVISION_ROSTRO_ESCALAS=96,64,48,32 (hasta el mínimo de la práctica)"""
    valores = []
    for parte in os.environ.get('SAFEVISION_ROSTRO_ESCALAS', '96,64,48,32').split(','):
        try:
            if int(parte) >= 16:
                valores.append(int(parte))
        except ValueError:
            pass
    return sorted(set(valores), reverse=True)


def rostro_usar_escalas() -> bool:
    """Comparar también con las huellas reducidas de cada muestra (si las tiene). 0 = solo la original,
    para comparar si ayudan. SAFEVISION_ROSTRO_USAR_ESCALAS."""
    return os.environ.get('SAFEVISION_ROSTRO_USAR_ESCALAS', '1').strip().lower() not in ('0', 'false', 'no')


def rostro_confirmaciones() -> int:
    """Durante la práctica: reconocimientos seguidos de la misma persona en un track antes de asignarle el
    nombre (cada intento es ~1 s). 1 = asigna con el primero. SAFEVISION_ROSTRO_CONFIRMACIONES."""
    return env_int('SAFEVISION_ROSTRO_CONFIRMACIONES', 2)


def rostro_tamano_min() -> int:
    """Durante la práctica y en "Probar": ancho mínimo del rostro en píxeles para intentar reconocerlo
    (SFace necesita detalle suficiente). El registro de muestras usa la proporción, no los píxeles.
    Medido el 2026-11-28 con el video de la rutina guiada (Robin y Daniel, 640x360): 42-69 px 204/206
    aciertos, 30-39 px 93 % de aciertos, 20-29 px 40 %; ningún nombre equivocado en ningún tamaño (el resto
    queda sin identificar). Antes era 80 y descartaba rostros que se reconocen bien. SAFEVISION_ROSTRO_MIN_PX."""
    return env_int('SAFEVISION_ROSTRO_MIN_PX', 32)


def rostro_piso_px() -> int:
    """Registro: piso de seguridad en píxeles. No juzga la calidad: el reconocedor reduce el rostro a
    112x112 y por debajo de esto no queda detalle para reconocer (p. ej. 10 % de una cámara 320x240 = 24 px).
    SAFEVISION_ROSTRO_PISO_PX."""
    return env_int('SAFEVISION_ROSTRO_PISO_PX', 40)


def rostro_proporcion_min() -> float:
    """Registro: ancho mínimo del rostro como proporción del lado corto de la imagen (persona muy lejos).
    No depende de la resolución de la cámara. SAFEVISION_ROSTRO_PROPORCION_MIN."""
    return env_float('SAFEVISION_ROSTRO_PROPORCION_MIN', 0.10)


def rostro_proporcion_max() -> float:
    """Registro: ancho máximo del rostro como proporción del lado corto de la imagen. Muy cerca, el rostro
    se corta y el detector pierde confianza (medido el 2026-11-26: rostro a ~460 px, puntaje 0.76-0.82).
    SAFEVISION_ROSTRO_PROPORCION_MAX."""
    return env_float('SAFEVISION_ROSTRO_PROPORCION_MAX', 0.70)


def rostro_puntaje_min() -> float:
    """Facilidad de detección: confianza mínima del detector YuNet (0-1) para aceptar una muestra.
    0.70 desde el 2026-11-26 (antes 0.85): 5 muestras buenas del celular (reconocidas con similitud 0.94)
    daban 0.76-0.82. SAFEVISION_ROSTRO_PUNTAJE."""
    return env_float('SAFEVISION_ROSTRO_PUNTAJE', 0.70)


def rostro_nitidez_min() -> float:
    """Varianza mínima del laplaciano del rostro alineado (112x112): menos = borroso.
    SAFEVISION_ROSTRO_NITIDEZ."""
    return env_float('SAFEVISION_ROSTRO_NITIDEZ', 40.0)


def rostro_modo_prueba() -> bool:
    """Modo de prueba del registro: acepta cualquier muestra con al menos un rostro (el más grande) y
    guarda qué habría dicho el filtro normal, para calibrarlo después. SAFEVISION_ROSTRO_MODO_PRUEBA=1."""
    return os.environ.get('SAFEVISION_ROSTRO_MODO_PRUEBA', '0').strip().lower() in ('1', 'true', 'si', 'sí')


def rostro_otro_rostro_ratio() -> float:
    """Otro rostro en la imagen solo impide la muestra si su ancho es al menos esta proporción del rostro
    principal (alguien al lado). Las caras pequeñas del fondo se ignoran. SAFEVISION_ROSTRO_OTRO_RATIO."""
    return env_float('SAFEVISION_ROSTRO_OTRO_RATIO', 0.6)


def rostro_muestras() -> int:
    """Muestras de rostro por persona que pide el registro. SAFEVISION_ROSTRO_MUESTRAS."""
    return env_int('SAFEVISION_ROSTRO_MUESTRAS', 5)


def rostro_busqueda_segundos() -> float:
    """Durante la práctica: segundos en BUSCANDO antes de pasar a PERDIDO. SAFEVISION_ROSTRO_BUSQUEDA_S."""
    return env_float('SAFEVISION_ROSTRO_BUSQUEDA_S', 15.0)
