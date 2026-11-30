"""Identidad de las personas seguidas durante una práctica (reconocimiento facial).

Cada track_id de ByteTrack puede quedar asociado a una persona registrada. Estados de una persona
registrada que ya se vio en la práctica:

- IDENTIFICADO: su track está en el cuadro.
- BUSCANDO: su track desapareció hace menos de `busqueda_segundos`.
- PERDIDO: pasaron `busqueda_segundos` sin encontrarla (se emite un aviso informativo, no una falta).

Un track sin persona asociada es DESCONOCIDO (visitante, supervisor o quien no pasó por el ingreso).
Se sigue evaluando igual en cumplimiento de EPP.

No se reconoce en cada cuadro: solo tracks sin identidad, como mucho `intentos_por_segundo` veces por
segundo en total y una vez cada `segundos_entre_intentos` por track.

El nombre va pegado al seguimiento de la pose: mientras una persona no haya salido de la cámara, el
reconocimiento facial no puede dar su nombre a otro track (aunque su track falte un momento por una
oclusión o un cruce). Se considera que salió si su track se perdió tocando un costado de la imagen o si
lleva más de `buffer_segundos` sin verse (el seguimiento ya no lo recuperará).

Cuando aparece un track nuevo y hay personas BUSCANDO o PERDIDAS, se intenta reasociar en este orden:
1. rostro (si se ve y se reconoce), 2. posición (aparece cerca de donde se perdió una persona
buscada), 3. probable (exactamente una persona buscada y un track nuevo). El método queda guardado.

Este módulo no depende de OpenCV ni de la base: el reconocimiento se inyecta como función.

Archivos: tipos.py (estados, avisos, resultado), configuracion.py (ConfigIdentidad) y gestor.py (GestorIdentidad).
"""
from .configuracion import ConfigIdentidad
from .gestor import GestorIdentidad
from .tipos import (
    METODO_POSICION, METODO_PROBABLE, METODO_ROSTRO, AvisoIdentidad, EstadoIdentidad, Identidad, Reconocedor,
    ResultadoIdentidad,
)

__all__ = [
    'AvisoIdentidad', 'ConfigIdentidad', 'EstadoIdentidad', 'GestorIdentidad', 'Identidad', 'METODO_POSICION',
    'METODO_PROBABLE', 'METODO_ROSTRO', 'Reconocedor', 'ResultadoIdentidad',
]
