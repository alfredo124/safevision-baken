"""Rostros: detección (YuNet), huella (SFace) e identificación por similitud coseno.

Usa los modelos de OpenCV de opencv_zoo, sin entrenar nada:
  modelos_rostro/face_detection_yunet_2023mar.onnx   (cv2.FaceDetectorYN)
  modelos_rostro/face_recognition_sface_2021dec.onnx (cv2.FaceRecognizerSF, huella de 128 valores)

Los modelos se cargan una sola vez, la primera vez que se usan. No se guardan fotos: solo la huella.
Los parámetros (umbral, tamaño mínimo, nitidez, puntaje) están en app/core/config.py.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np

from app.core import config

PROJECT_ROOT = Path(__file__).resolve().parents[3]
CARPETA_MODELOS = PROJECT_ROOT / 'modelos_rostro'
DETECTOR = 'face_detection_yunet_2023mar.onnx'
RECONOCEDOR = 'face_recognition_sface_2021dec.onnx'
DIMENSION = 128


class ModelosNoDisponibles(RuntimeError):
    """Faltan los archivos .onnx (ver README, sección de reconocimiento facial)."""


@dataclass(frozen=True)
class Rostro:
    caja: tuple[float, float, float, float]  # x, y, ancho, alto
    puntos: tuple[tuple[float, float], ...]  # ojos, nariz y comisuras (5 puntos)
    puntaje: float
    fila: np.ndarray  # fila original de YuNet (15 valores), la necesita alignCrop

    @property
    def ancho(self) -> float:
        return self.caja[2]

    def como_dict(self) -> dict:
        return {'caja': [round(v, 1) for v in self.caja], 'puntaje': round(self.puntaje, 3)}


@dataclass(frozen=True)
class Validacion:
    """Resultado de validar una muestra: rostro aceptado o motivo del rechazo (en español).

    En modo de prueba `motivo` es None aunque el filtro normal la rechazara; ese motivo queda en
    `motivo_normal` para revisar después si los filtros están bien calibrados.
    """
    rostro: Rostro | None
    motivo: str | None
    nitidez: float | None = None
    rostros: int = 0
    motivo_normal: str | None = None
    modo_prueba: bool = False
    imagen: tuple[int, int] | None = None  # ancho, alto de la imagen recibida

    @property
    def aceptada(self) -> bool:
        return self.rostro is not None and self.motivo is None

    @property
    def proporcion(self) -> float | None:
        """Ancho del rostro / lado corto de la imagen: cuánto de la imagen ocupa (no depende de la resolución)."""
        return proporcion_rostro(self.rostro, self.imagen) if self.rostro and self.imagen else None

    def diagnostico(self) -> dict:
        """Medidas de la muestra (sin imagen) para calibrar los filtros."""
        return {
            'rostros': self.rostros,
            'imagen': list(self.imagen) if self.imagen else None,
            'ancho_px': round(self.rostro.ancho, 1) if self.rostro else None,
            'proporcion': round(self.proporcion, 3) if self.proporcion is not None else None,
            'puntaje': round(self.rostro.puntaje, 3) if self.rostro else None,
            'nitidez': round(self.nitidez, 1) if self.nitidez is not None else None,
            'motivo_normal': self.motivo_normal,
            'modo_prueba': self.modo_prueba,
        }


def proporcion_rostro(rostro: Rostro, imagen: tuple[int, int]) -> float:
    return rostro.ancho / max(1, min(imagen))


class ServicioRostros:
    def __init__(self, carpeta: Path | None = None):
        self.carpeta = Path(carpeta or CARPETA_MODELOS)
        self._lock = threading.Lock()
        self._detector = None
        self._reconocedor = None

    def _cargar(self):
        """Carga los modelos (una vez). Quien llama debe tener self._lock."""
        if self._detector is not None:
            return
        import cv2

        detector, reconocedor = self.carpeta / DETECTOR, self.carpeta / RECONOCEDOR
        faltan = [p.name for p in (detector, reconocedor) if not p.exists() or p.stat().st_size < 100_000]
        if faltan:
            raise ModelosNoDisponibles(
                f'Faltan los modelos de rostro en {self.carpeta.name}/: {", ".join(faltan)}. '
                'Consulta el README (Reconocimiento facial).')
        self._detector = cv2.FaceDetectorYN.create(str(detector), '', (320, 320), 0.6, 0.3, 50)
        self._reconocedor = cv2.FaceRecognizerSF.create(str(reconocedor), '')

    def disponible(self) -> bool:
        try:
            with self._lock:
                self._cargar()
            return True
        except ModelosNoDisponibles:
            return False

    def detectar_rostros(self, imagen) -> list[Rostro]:
        """Rostros de la imagen (BGR), del más grande al más pequeño."""
        alto, ancho = imagen.shape[:2]
        with self._lock:
            self._cargar()
            self._detector.setInputSize((ancho, alto))
            _, filas = self._detector.detect(imagen)
        rostros = []
        for fila in (filas if filas is not None else []):
            puntos = tuple((float(fila[4 + 2 * i]), float(fila[5 + 2 * i])) for i in range(5))
            rostros.append(Rostro(tuple(float(v) for v in fila[:4]), puntos, float(fila[14]), fila.copy()))
        return sorted(rostros, key=lambda r: r.ancho, reverse=True)

    def _alineado(self, imagen, rostro: Rostro):
        with self._lock:
            self._cargar()
            return self._reconocedor.alignCrop(imagen, rostro.fila)

    def nitidez(self, imagen, rostro: Rostro) -> float:
        """Varianza del laplaciano del rostro alineado a 112x112 (misma escala para todos)."""
        import cv2

        gris = cv2.cvtColor(self._alineado(imagen, rostro), cv2.COLOR_BGR2GRAY)
        return float(cv2.Laplacian(gris, cv2.CV_64F).var())

    def validar_muestra(self, imagen, modo_prueba: bool | None = None) -> Validacion:
        """Acepta un rostro principal grande, nítido y con buen puntaje. Si no, el motivo en español.

        Las caras pequeñas del fondo (más estrechas que `rostro_otro_rostro_ratio` del rostro principal)
        no impiden la muestra. En modo de prueba se acepta el rostro más grande aunque no pase los
        filtros, y el motivo que habría dado el filtro normal queda en `motivo_normal`.
        """
        modo_prueba = config.rostro_modo_prueba() if modo_prueba is None else modo_prueba
        tamano = (int(imagen.shape[1]), int(imagen.shape[0]))
        rostros = self.detectar_rostros(imagen)
        if not rostros:
            return Validacion(None, 'No se detectó ningún rostro. Mire a la cámara con buena luz.',
                              modo_prueba=modo_prueba, imagen=tamano)
        rostro = rostros[0]  # el más grande
        nitidez = self.nitidez(imagen, rostro)
        motivo = self._motivo_rechazo(rostros, nitidez, tamano)
        return Validacion(rostro, None if modo_prueba else motivo, nitidez, len(rostros), motivo, modo_prueba, tamano)

    @staticmethod
    def _motivo_rechazo(rostros: list[Rostro], nitidez: float, imagen: tuple[int, int]) -> str | None:
        """Motivo del filtro normal para el rostro principal (rostros[0]), o None si pasa.

        Los límites miden qué tan fácil es detectar y reconocer a la persona, no la resolución: el tamaño
        es la proporción de la imagen que ocupa el rostro (mínimo: muy lejos; máximo: tan cerca que se
        corta) y la nitidez se mide sobre el rostro alineado a 112x112.
        """
        rostro = rostros[0]
        cercanos = [r for r in rostros[1:] if r.ancho >= config.rostro_otro_rostro_ratio() * rostro.ancho]
        if cercanos:
            return (f'Hay {len(cercanos) + 1} rostros cerca de la cámara. Debe aparecer solo la persona a registrar '
                    '(las personas lejanas del fondo no importan).')
        piso = config.rostro_piso_px()
        if rostro.ancho < piso:
            return (f'El rostro tiene muy poco detalle ({rostro.ancho:.0f} px, mínimo {piso} px) para reconocerlo. '
                    'Acérquese o use una cámara de más resolución.')
        proporcion = proporcion_rostro(rostro, imagen)
        minimo, maximo = config.rostro_proporcion_min(), config.rostro_proporcion_max()
        if proporcion < minimo:
            return (f'El rostro está muy lejos (ocupa el {proporcion:.0%} de la imagen, mínimo {minimo:.0%}). '
                    'Acérquese a la cámara.')
        if proporcion > maximo:
            return (f'El rostro está demasiado cerca (ocupa el {proporcion:.0%} de la imagen, máximo {maximo:.0%}). '
                    'Aléjese un poco.')
        if rostro.puntaje < config.rostro_puntaje_min():
            return 'El rostro no se ve con claridad (puntaje bajo). Mejore la luz o mire más de frente.'
        if nitidez < config.rostro_nitidez_min():
            return 'La imagen está borrosa. Quédese quieto un momento.'
        return None

    def huellas_escaladas(self, imagen, rostro: Rostro, anchos: Iterable[int] | None = None) -> np.ndarray | None:
        """Huellas del mismo rostro reducido a cada ancho (px), como lo vería la cámara desde lejos.

        La imagen se reduce entera y se comprime en JPEG (como la transmisión de la cámara); los puntos del
        rostro se escalan en vez de volver a detectarlo, así la huella es siempre de la misma cara.
        Devuelve una matriz (n, 128) o None si ningún ancho es menor que el rostro original.
        """
        import cv2

        anchos = config.rostro_escalas() if anchos is None else list(anchos)
        filas = []
        for ancho in anchos:
            factor = ancho / max(1.0, rostro.ancho)
            if factor >= 0.9:
                continue  # casi del mismo tamaño que la original: no aporta
            pequena = cv2.resize(imagen, None, fx=factor, fy=factor, interpolation=cv2.INTER_AREA)
            ok, jpeg = cv2.imencode('.jpg', pequena, [cv2.IMWRITE_JPEG_QUALITY, 70])
            if ok:
                pequena = cv2.imdecode(jpeg, cv2.IMREAD_COLOR)
            fila = rostro.fila.copy()
            fila[:14] = fila[:14] * factor
            with self._lock:
                self._cargar()
                alineado = self._reconocedor.alignCrop(pequena, fila)
                vector = self._reconocedor.feature(alineado)
            filas.append(normalizar(np.asarray(vector, dtype=np.float32).reshape(-1)))
        return np.stack(filas) if filas else None

    def huella(self, imagen, rostro: Rostro) -> np.ndarray:
        """Huella de 128 float32 normalizada (norma 1): la similitud coseno es el producto punto."""
        alineado = self._alineado(imagen, rostro)
        with self._lock:
            vector = self._reconocedor.feature(alineado)
        return normalizar(np.asarray(vector, dtype=np.float32).reshape(-1))

    @staticmethod
    def identificar(huella: np.ndarray, candidatos: Iterable[tuple[int, np.ndarray]],
                    umbral: float | None = None, margen: float | None = None) -> tuple[int, float] | None:
        """Persona más parecida y su puntaje, o None si nadie supera el umbral o el margen.

        `candidatos` son pares (persona_id, huella); una persona puede tener varias muestras
        (ver puntajes()).
        """
        return identificar(huella, candidatos, umbral, margen)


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


def crear_reconocedor(candidatos: list[tuple[int, np.ndarray]], servicio: 'ServicioRostros | None' = None,
                      camara=None):
    """Función reconocer(frame, caja_persona, tipo='intento') -> (persona_id, similitud) | None para la práctica.

    Busca el rostro solo en la mitad superior de la caja de la persona (más rápido y sin confundir
    con el rostro de otra persona cercana). Rostros más pequeños que el mínimo no se intentan.
    Con el diagnóstico activo (tools/prueba_rostros.py) cada intento queda en el registro.
    """
    from app.modules.ai_vision import diagnostico_rostros as diag

    servicio = servicio or servicio_rostros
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


servicio_rostros = ServicioRostros()
