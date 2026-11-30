"""ServicioRostros: modelos de OpenCV (YuNet detecta, SFace calcula la huella de 128 valores), cargados
una sola vez, y validación de cada rostro (tamaño, nitidez, proporción). `servicio_rostros` es la instancia única."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np

from app.core import config
from app.core.config import PROJECT_ROOT

from .comparacion import identificar, normalizar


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
servicio_rostros = ServicioRostros()
