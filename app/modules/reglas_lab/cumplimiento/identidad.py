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
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Mapping, Sequence

from app.modules.reglas_lab.cumplimiento.motor import Box, PersonDetection


class EstadoIdentidad(str, Enum):
    IDENTIFICADO = 'IDENTIFICADO'
    BUSCANDO = 'BUSCANDO'
    PERDIDO = 'PERDIDO'
    DESCONOCIDO = 'DESCONOCIDO'


METODO_ROSTRO = 'rostro'
METODO_POSICION = 'posicion'
METODO_PROBABLE = 'probable'

# reconocer(frame, caja de la persona) -> (persona_id, similitud) o None (sin rostro visible o sin coincidencia)
Reconocedor = Callable[[object, Box], 'tuple[int, float] | None']


@dataclass(frozen=True)
class ConfigIdentidad:
    busqueda_segundos: float = 15.0
    # Un track que falta menos de esto (un cuadro sin detección) no pasa a BUSCANDO.
    gracia_segundos: float = 1.0
    intentos_por_segundo: float = 2.0
    segundos_entre_intentos: float = 1.0
    # Reasociación por posición: distancia entre centros, relativa a la altura de la persona perdida.
    distancia_posicion: float = 0.6
    # Solo poco después de perderla: es un corte del seguimiento y la persona reaparece donde estaba.
    posicion_segundos: float = 5.0
    # Descarte ("probable"): el único track nuevo es la persona buscada. Desactivado: en la prueba del
    # 2026-11-28 dio el nombre a otra persona (quien se perdió seguía en la sala, oculta).
    probable: bool = False
    # Verificación por eventos: una vez asignado, el nombre no se vuelve a comparar salvo tras un evento
    # que puede confundir al seguimiento: dos cajas que se cruzan (al separarse), un track que reaparece o
    # un nombre dado sin rostro (posición). Entonces se mira el rostro cada `verificacion_intervalo` s hasta
    # confirmarlo o corregirlo, como mucho `verificacion_intentos` veces (sin rostro visible se mantiene).
    # Si `confirmaciones_correccion` veces seguidas dice con seguridad que es otra persona, se corrige; si dos
    # personas se intercambiaron los tracks al cruzarse, se intercambian los nombres.
    verificacion_intervalo: float = 1.0
    verificacion_intentos: int = 10
    # Cruce: dos cajas se solapan en al menos esta fracción del área de la menor.
    cruce_solape: float = 0.2
    # Además, verificación periódica cada tantos segundos (0 = solo por eventos).
    verificar_segundos: float = 0.0
    # Cupo propio de la verificación (no lo agotan las personas lejanas sin rostro reconocible).
    verificaciones_por_segundo: float = 1.0
    # Espera creciente con un track que no muestra un rostro reconocible: se duplica hasta este máximo.
    espera_max_segundos: float = 8.0
    confirmaciones_correccion: int = 2
    # Reconocimientos seguidos de la misma persona en un track antes de asignarla (un acierto suelto
    # con un rostro pequeño o borroso no basta). Otra persona reinicia la cuenta.
    confirmaciones: int = 1
    # Salida de la cámara: el track se perdió a menos de esta fracción del borde, o falta hace más de
    # buffer_segundos (lo que el seguimiento conserva un track perdido).
    borde: float = 0.04
    buffer_segundos: float = 10.0


@dataclass(frozen=True)
class Identidad:
    """Identidad de un track en este cuadro (lo que se dibuja y lo que lleva la alerta)."""
    track_id: int
    estado: EstadoIdentidad
    persona_id: int | None = None
    nombre: str | None = None
    metodo: str | None = None
    similitud: float | None = None


@dataclass(frozen=True)
class AvisoIdentidad:
    """Aviso informativo para el encargado (no es una falta de EPP ni crea una incidencia)."""
    persona_id: int
    nombre: str
    tipo: str  # PERDIDO | RECUPERADO
    timestamp: float


@dataclass
class _Persona:
    persona_id: int
    estado: EstadoIdentidad
    track_id: int | None
    ultima_vez: float
    ultima_caja: Box
    metodo: str
    similitud: float | None
    perdida_avisada: bool = False


@dataclass
class _Track:
    primera_vez: float
    ultima_vez: float
    ultimo_intento: float | None = None
    candidato: int | None = None  # persona reconocida en este track, aún sin confirmar
    votos: int = 0
    ultima_verificacion: float | None = None
    contra: int | None = None  # otra persona que dice el rostro en las verificaciones (sin confirmar)
    contra_votos: int = 0
    pendiente: str | None = None  # evento que pide verificar su rostro (cruce, reaparicion, suposicion)
    pendiente_intentos: int = 0
    en_cruce: bool = False  # su caja se solapa ahora con la de otra persona
    espera: float = 0.0  # segundos entre intentos con este track (crece si nunca muestra un rostro)


@dataclass
class ResultadoIdentidad:
    por_track: dict[int, Identidad]
    avisos: list[AvisoIdentidad] = field(default_factory=list)

    def personas(self) -> dict[int, int]:
        """{track_id: persona_id} de los tracks identificados (para el motor de cumplimiento)."""
        return {t: i.persona_id for t, i in self.por_track.items() if i.persona_id is not None}


def _diagnostico(evento: dict) -> None:
    """Registro de diagnóstico de rostros (solo si tools/prueba_rostros.py lo activó)."""
    try:
        from app.modules.ai_vision import diagnostico_rostros as diag
        if diag.activo():
            diag.registrar(evento)
    except Exception:  # noqa: BLE001  el diagnóstico nunca afecta a la práctica
        pass


def _centro(box: Box) -> tuple[float, float]:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


class GestorIdentidad:
    """Uno por cámara en práctica. Llamar a update() con cada cuadro analizado."""

    def __init__(self, reconocer: Reconocedor, nombres: Mapping[int, str], config: ConfigIdentidad | None = None):
        self.reconocer = reconocer
        self.nombres = dict(nombres)
        self.config = config or ConfigIdentidad()
        self._personas: dict[int, _Persona] = {}
        self._tracks: dict[int, _Track] = {}
        self._por_track: dict[int, int] = {}  # track_id -> persona_id
        self._intentos: list[float] = []  # instantes de los intentos de reconocimiento recientes
        self._verificaciones: list[float] = []  # instantes de las verificaciones recientes (cupo aparte)
        self._tamano: tuple[int, int] | None = None  # ancho, alto del cuadro (para saber si salió por el borde)

    # --- estado visible -------------------------------------------------------------------------

    def estados(self) -> dict[int, EstadoIdentidad]:
        return {pid: p.estado for pid, p in self._personas.items()}

    def _identidad(self, track_id: int) -> Identidad:
        persona_id = self._por_track.get(track_id)
        if persona_id is None:
            return Identidad(track_id, EstadoIdentidad.DESCONOCIDO)
        persona = self._personas[persona_id]
        return Identidad(track_id, EstadoIdentidad.IDENTIFICADO, persona_id, self.nombres.get(persona_id),
                         persona.metodo, persona.similitud)

    # --- cuadro ---------------------------------------------------------------------------------

    def update(self, timestamp: float, persons: Sequence[PersonDetection], frame=None) -> ResultadoIdentidad:
        config = self.config
        avisos: list[AvisoIdentidad] = []
        presentes = {p.track_id: p for p in persons}
        if frame is not None and hasattr(frame, 'shape'):
            self._tamano = (int(frame.shape[1]), int(frame.shape[0]))

        # 1. Tracks vistos y personas cuyo track sigue en el cuadro.
        for track_id in presentes:
            track = self._tracks.setdefault(track_id, _Track(timestamp, timestamp))
            track.ultima_vez = timestamp
            persona_id = self._por_track.get(track_id)
            if persona_id is not None:
                persona = self._personas[persona_id]
                if persona.estado is not EstadoIdentidad.IDENTIFICADO:
                    avisos += self._recuperar(persona, timestamp)
                    # El seguimiento revivió el track tras perderlo: puede ser otra persona con el mismo
                    # número (prueba del 2026-11-28). Evento: se verifica su rostro.
                    self._marcar(track_id, 'reaparicion')
                persona.ultima_vez = timestamp
                persona.ultima_caja = presentes[track_id].box

        # 2. Personas cuyo track ya no está: BUSCANDO y, pasado el plazo, PERDIDO.
        for persona in self._personas.values():
            if persona.track_id in presentes:
                continue
            ausente = timestamp - persona.ultima_vez
            if persona.estado is EstadoIdentidad.IDENTIFICADO and ausente > config.gracia_segundos:
                persona.estado = EstadoIdentidad.BUSCANDO
            if persona.estado is EstadoIdentidad.BUSCANDO and ausente > config.busqueda_segundos:
                persona.estado = EstadoIdentidad.PERDIDO
                if not persona.perdida_avisada:
                    persona.perdida_avisada = True
                    avisos.append(AvisoIdentidad(persona.persona_id, self._nombre(persona.persona_id), 'PERDIDO', timestamp))

        # Evento de cruce: cuando dos cajas que se solapaban se separan, se verifica a quien tiene nombre.
        self._detectar_cruces(persons)

        # 3. Tracks sin identidad: reconocimiento (con límite) y reasociación.
        sin_identidad = [p for p in persons if p.track_id not in self._por_track]
        for person in sorted(sin_identidad, key=lambda p: self._tracks[p.track_id].ultimo_intento or -1.0):
            if not self._puede_intentar(person.track_id, timestamp) or frame is None:
                continue
            self._tracks[person.track_id].ultimo_intento = timestamp
            self._intentos.append(timestamp)
            match = self.reconocer(frame, person.box)
            track = self._tracks[person.track_id]
            if match is None:
                # Sin rostro reconocible (lejos, de espaldas): se espera cada vez más antes de reintentar.
                track.espera = min(config.espera_max_segundos, max(config.segundos_entre_intentos, track.espera * 2))
                continue
            track.espera = 0.0
            persona_id, similitud = match
            track.votos = track.votos + 1 if track.candidato == persona_id else 1
            track.candidato = persona_id
            if track.votos < config.confirmaciones:
                continue
            actual = self._personas.get(persona_id)
            if actual is not None and actual.track_id != person.track_id and not self._cede(actual, presentes, timestamp):
                # Sigue en la cámara con otro track: el rostro no le quita el nombre a quien la pose sigue,
                # pero el conflicto es un evento: se verifica el track que lo lleva (prueba del 2026-11-29: el
                # seguimiento cambió de persona sin solaparse las cajas y Daniel quedó 20 s sin nombre).
                _diagnostico({'ev': 'conflicto', 'track': person.track_id, 'persona': persona_id,
                              'track_actual': actual.track_id, 'estado': actual.estado.value,
                              'similitud': round(similitud, 3)})
                self._marcar_conflicto(actual.track_id, presentes)
                track.candidato, track.votos = None, 0
                continue
            avisos += self._asignar(person, persona_id, METODO_ROSTRO, similitud, timestamp)

        # Verificación de los que ya tienen nombre, solo tras un evento (o periódica si está activada).
        if frame is not None:
            avisos += self._verificar(persons, presentes, frame, timestamp)

        # Reasociación sin rostro de personas buscadas con tracks nuevos.
        avisos += self._reasociar(persons, timestamp)

        self._olvidar_tracks(timestamp)
        return ResultadoIdentidad({t: self._identidad(t) for t in presentes}, avisos)

    # --- piezas ---------------------------------------------------------------------------------

    def _nombre(self, persona_id: int) -> str:
        return self.nombres.get(persona_id) or f'Persona {persona_id}'

    def _puede_intentar(self, track_id: int, now: float) -> bool:
        config = self.config
        self._intentos = [t for t in self._intentos if now - t < 1.0]
        if len(self._intentos) >= config.intentos_por_segundo:
            return False
        track = self._tracks[track_id]
        ultimo = track.ultimo_intento
        return ultimo is None or now - ultimo >= max(config.segundos_entre_intentos, track.espera)

    def _marcar(self, track_id: int, motivo: str) -> None:
        """Evento que pide verificar el rostro del track (si lleva nombre)."""
        track = self._tracks.get(track_id)
        if track is None:
            return
        track.pendiente, track.pendiente_intentos, track.ultima_verificacion = motivo, 0, None
        _diagnostico({'ev': 'evento', 'tipo': motivo, 'track': track_id, 'persona': self._por_track.get(track_id)})

    def _marcar_conflicto(self, track_id: int | None, presentes: Mapping[int, PersonDetection]) -> None:
        """Evento de conflicto: el rostro reconoció en otro track a quien lleva este track; se verifica este."""
        track = self._tracks.get(track_id) if track_id in presentes else None
        if track is not None and track.pendiente is None:
            self._marcar(track_id, 'conflicto')

    def _detectar_cruces(self, persons: Sequence[PersonDetection]) -> None:
        """Marca el fin de un cruce: cajas que se solapaban y ya no (entonces los rostros vuelven a verse)."""
        def solape(a: Box, b: Box) -> float:
            ancho = min(a[2], b[2]) - max(a[0], b[0])
            alto = min(a[3], b[3]) - max(a[1], b[1])
            if ancho <= 0 or alto <= 0:
                return 0.0
            menor = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
            return ancho * alto / max(1.0, menor)

        cruzando: set[int] = set()
        for i, a in enumerate(persons):
            for b in persons[i + 1:]:
                if solape(a.box, b.box) >= self.config.cruce_solape:
                    cruzando.update((a.track_id, b.track_id))
        for person in persons:
            track = self._tracks[person.track_id]
            if track.en_cruce and person.track_id not in cruzando and person.track_id in self._por_track:
                self._marcar(person.track_id, 'cruce')
            track.en_cruce = person.track_id in cruzando

    def _verificar(self, persons: Sequence[PersonDetection], presentes: Mapping[int, PersonDetection], frame,
                   now: float) -> list[AvisoIdentidad]:
        """El rostro confirma o corrige el nombre que lleva un track tras un evento (la pose da la continuidad)."""
        config = self.config
        avisos: list[AvisoIdentidad] = []
        necesarios = max(1, config.confirmaciones_correccion)
        con_nombre = [p for p in persons if p.track_id in self._por_track]
        for person in sorted(con_nombre, key=lambda p: self._tracks[p.track_id].ultima_verificacion or -1.0):
            track = self._tracks[person.track_id]
            if track.pendiente is not None:
                if track.en_cruce:
                    continue  # todavía cruzándose: los rostros se tapan, se espera a que se separen
                intervalo = config.verificacion_intervalo
            elif config.verificar_segundos > 0:
                intervalo = config.verificar_segundos
            else:
                continue  # sin evento: el nombre se mantiene sin volver a comparar
            if track.ultima_verificacion is not None and now - track.ultima_verificacion < intervalo:
                continue
            self._verificaciones = [t for t in self._verificaciones if now - t < 1.0]
            if len(self._verificaciones) >= config.verificaciones_por_segundo:
                break
            track.ultima_verificacion = now
            self._verificaciones.append(now)
            match = self.reconocer(frame, person.box)
            if track.pendiente is not None:
                track.pendiente_intentos += 1
                if match is None and track.pendiente_intentos >= config.verificacion_intentos:
                    _diagnostico({'ev': 'evento', 'tipo': 'sin_rostro', 'track': person.track_id,
                                  'persona': self._por_track.get(person.track_id), 'motivo': track.pendiente})
                    track.pendiente = None  # nunca se le vio el rostro: se mantiene el nombre
            if match is None:
                continue  # sin rostro visible o sin seguridad: no hay evidencia, se mantiene
            otro, similitud = match
            actual_id = self._por_track.get(person.track_id)
            if actual_id is None:
                continue  # se corrigió en esta misma vuelta (intercambio)
            actual = self._personas[actual_id]
            if otro == actual_id:
                track.contra, track.contra_votos = None, 0
                actual.metodo, actual.similitud = METODO_ROSTRO, similitud
                if track.pendiente is not None:
                    _diagnostico({'ev': 'evento', 'tipo': 'confirmado', 'track': person.track_id,
                                  'persona': actual_id, 'motivo': track.pendiente})
                    track.pendiente = None
                continue
            track.contra_votos = track.contra_votos + 1 if track.contra == otro else 1
            track.contra = otro
            if track.contra_votos < necesarios:
                continue
            otra = self._personas.get(otro)
            if (otra is not None and otra.track_id in presentes and otra.track_id != person.track_id
                    and otra.metodo == METODO_ROSTRO):
                track_otra = self._tracks.get(otra.track_id)
                if track_otra is not None and track_otra.contra == actual_id and track_otra.contra_votos >= necesarios:
                    tracks = [person.track_id, otra.track_id]
                    self._intercambiar(*tracks, now)
                    _diagnostico({'ev': 'correccion', 'tipo': 'intercambio', 'tracks': tracks})
                else:
                    _diagnostico({'ev': 'conflicto', 'track': person.track_id, 'persona': otro,
                                  'track_actual': otra.track_id, 'estado': otra.estado.value,
                                  'similitud': round(similitud, 3), 'verificacion': True})
                    self._marcar_conflicto(otra.track_id, presentes)
                continue
            if otra is not None and otra.track_id != person.track_id and not self._cede(otra, presentes, now):
                _diagnostico({'ev': 'conflicto', 'track': person.track_id, 'persona': otro,
                              'track_actual': otra.track_id, 'estado': otra.estado.value,
                              'similitud': round(similitud, 3), 'verificacion': True})
                self._marcar_conflicto(otra.track_id, presentes)
                continue
            # El track lleva el nombre equivocado: pasa a quien dice el rostro y la anterior queda buscada.
            del self._por_track[person.track_id]
            actual.track_id, actual.estado = None, EstadoIdentidad.BUSCANDO
            track.contra, track.contra_votos, track.pendiente = None, 0, None
            _diagnostico({'ev': 'correccion', 'tipo': 'nombre', 'track': person.track_id,
                          'antes': actual_id, 'ahora': otro, 'similitud': round(similitud, 3)})
            avisos += self._asignar(person, otro, METODO_ROSTRO, similitud, now)
        return avisos

    def _intercambiar(self, track_a: int, track_b: int, now: float) -> None:
        """Dos personas que se cruzaron y el seguimiento les cambió los tracks: se cambian los nombres."""
        id_a, id_b = self._por_track[track_a], self._por_track[track_b]
        self._por_track[track_a], self._por_track[track_b] = id_b, id_a
        for persona_id, track_id in ((id_a, track_b), (id_b, track_a)):
            persona = self._personas[persona_id]
            persona.track_id, persona.metodo, persona.ultima_vez = track_id, METODO_ROSTRO, now
            persona.estado = EstadoIdentidad.IDENTIFICADO
        for track_id in (track_a, track_b):
            track = self._tracks[track_id]
            track.contra, track.contra_votos, track.pendiente = None, 0, None

    def _cede(self, persona: _Persona, presentes: Mapping[int, PersonDetection], now: float) -> bool:
        """True si el rostro reconocido en otro track puede llevarse el nombre de esta persona: salió de la
        cámara, o su track actual lo tiene por suposición (posición o probable), no por su rostro. Si cede
        estando a la vista, su track queda sin nombre (prueba del 2026-11-28: una persona sentada al fondo
        recibió por posición el nombre de Daniel y luego bloqueaba al Daniel real)."""
        if persona.track_id is None or self._por_track.get(persona.track_id) != persona.persona_id:
            return True  # ningún track lleva su nombre (p. ej. se lo quitó una corrección): no hay a quién quitárselo
        if self._salio(persona, presentes, now):
            return True
        if persona.track_id not in presentes and persona.estado is not EstadoIdentidad.IDENTIFICADO:
            # Su track no está en el cuadro (no se la puede verificar) y el rostro confirmado la ve en otro track:
            # no puede estar en dos sitios. Si su track viejo reaparece, es un evento y se verifica (prueba del
            # 2026-11-29: Daniel quedó 35 s sin nombre porque su nombre lo retenía un track desaparecido).
            del self._por_track[persona.track_id]
            _diagnostico({'ev': 'correccion', 'tipo': 'ausente_cede', 'persona': persona.persona_id,
                          'track': persona.track_id})
            persona.track_id = None
            return True
        track = self._tracks.get(persona.track_id)
        # Su track ya está en duda: la verificación de su rostro dijo que es otra persona (cruce, prueba del
        # 2026-11-29). El nombre pasa a quien el rostro reconoce; ese track recibirá el suyo al verificarse.
        en_duda = track is not None and track.contra is not None and track.contra != persona.persona_id
        if persona.metodo == METODO_ROSTRO and not en_duda:
            return False
        del self._por_track[persona.track_id]
        _diagnostico({'ev': 'correccion', 'tipo': 'en_duda_cede' if en_duda else 'suposicion_cede',
                      'persona': persona.persona_id, 'track': persona.track_id, 'metodo': persona.metodo})
        persona.track_id = None
        persona.estado = EstadoIdentidad.BUSCANDO
        return True

    def _salio(self, persona: _Persona, presentes: Mapping[int, PersonDetection], now: float) -> bool:
        """True si la persona salió de la cámara (su nombre puede darse a otro track por su rostro)."""
        if persona.track_id in presentes or persona.estado is EstadoIdentidad.IDENTIFICADO:
            return False  # se la ve, o falta hace menos de la gracia (un cuadro sin detección)
        if persona.estado is EstadoIdentidad.PERDIDO or now - persona.ultima_vez > self.config.buffer_segundos:
            return True
        if self._tamano is None:
            return False
        # Solo los costados: abajo la caja toca el borde siempre que la persona está cerca de la cámara, y
        # una caja casi tan ancha como la imagen es alguien pegado a la cámara, no alguien que sale.
        ancho, _ = self._tamano
        x1, _, x2, _ = persona.ultima_caja
        if x2 - x1 > 0.6 * ancho:
            return False
        margen = self.config.borde * ancho
        return x1 <= margen or x2 >= ancho - margen

    def _asignar(self, person: PersonDetection, persona_id: int, metodo: str, similitud: float | None,
                 now: float) -> list[AvisoIdentidad]:
        persona = self._personas.get(persona_id)
        avisos: list[AvisoIdentidad] = []
        if persona is None:
            persona = _Persona(persona_id, EstadoIdentidad.IDENTIFICADO, person.track_id, now, person.box, metodo, similitud)
            self._personas[persona_id] = persona
        else:
            if persona.track_id is not None and self._por_track.get(persona.track_id) == persona_id:
                del self._por_track[persona.track_id]
            if persona.estado is not EstadoIdentidad.IDENTIFICADO:
                avisos += self._recuperar(persona, now)
            persona.track_id, persona.metodo, persona.similitud = person.track_id, metodo, similitud
            persona.ultima_vez, persona.ultima_caja = now, person.box
        persona.estado = EstadoIdentidad.IDENTIFICADO
        self._por_track[person.track_id] = persona_id
        if metodo != METODO_ROSTRO and person.track_id in self._tracks:
            # Nombre supuesto (sin rostro): evento, se confirma con su rostro.
            self._marcar(person.track_id, 'suposicion')
        return avisos

    def _recuperar(self, persona: _Persona, now: float) -> list[AvisoIdentidad]:
        aviso = []
        if persona.perdida_avisada:
            aviso.append(AvisoIdentidad(persona.persona_id, self._nombre(persona.persona_id), 'RECUPERADO', now))
        persona.estado = EstadoIdentidad.IDENTIFICADO
        persona.perdida_avisada = False
        return aviso

    def _reasociar(self, persons: Sequence[PersonDetection], now: float) -> list[AvisoIdentidad]:
        """Posición y luego descarte, solo con tracks que aparecieron después de perder a la persona.

        Sin rostro solo se recupera a quien NO salió de la cámara (se perdió en medio de la imagen por un
        cruce u oclusión): si salió por el borde, quien entre después puede ser cualquiera y solo su rostro
        le devuelve el nombre (prueba del 2026-11-28: el nombre de una persona que salió pasó a otra).
        """
        presentes = {p.track_id: p for p in persons}
        buscadas = [p for p in self._personas.values()
                    if p.estado is not EstadoIdentidad.IDENTIFICADO and not self._salio(p, presentes, now)]
        if not buscadas:
            return []
        avisos: list[AvisoIdentidad] = []
        libres = {p.track_id: p for p in persons if p.track_id not in self._por_track}

        def nuevos_para(persona: _Persona) -> list[PersonDetection]:
            # Solo tracks que aparecieron DESPUÉS de la última vez que se la vio (no los que convivían con ella).
            return [p for t, p in libres.items() if self._tracks[t].primera_vez > persona.ultima_vez]

        # Posición: el track nuevo más cercano a donde se perdió (en BUSCANDO; un PERDIDO ya se alejó).
        for persona in sorted(buscadas, key=lambda p: p.ultima_vez, reverse=True):
            if persona.estado is not EstadoIdentidad.BUSCANDO or now - persona.ultima_vez > self.config.posicion_segundos:
                continue
            altura = max(1.0, persona.ultima_caja[3] - persona.ultima_caja[1])
            cx, cy = _centro(persona.ultima_caja)
            cercanos = []
            for person in nuevos_para(persona):
                px, py = _centro(person.box)
                distancia = ((px - cx) ** 2 + (py - cy) ** 2) ** 0.5 / altura
                escala = max(1.0, person.box[3] - person.box[1]) / altura
                # Tamaño parecido: una persona sentada al fondo no hereda el nombre de quien estaba de pie.
                if distancia <= self.config.distancia_posicion and 0.6 <= escala <= 1.6:
                    cercanos.append((distancia, person))
            if cercanos:
                _, person = min(cercanos, key=lambda item: item[0])
                avisos += self._asignar(person, persona.persona_id, METODO_POSICION, None, now)
                libres.pop(person.track_id, None)

        # Descarte: exactamente una persona buscada (que no salió) y un track nuevo que además es la única
        # persona sin nombre en el cuadro (con otras personas sin identificar, cualquiera podría ser ella).
        buscadas = [p for p in self._personas.values()
                    if p.estado is EstadoIdentidad.BUSCANDO and not self._salio(p, presentes, now)]
        if self.config.probable and len(buscadas) == 1 and len(libres) == 1:
            nuevos = nuevos_para(buscadas[0])
            if len(nuevos) == 1:
                avisos += self._asignar(nuevos[0], buscadas[0].persona_id, METODO_PROBABLE, None, now)
        return avisos

    def _olvidar_tracks(self, now: float) -> None:
        """Tracks no vistos en mucho tiempo (ByteTrack ya no los devolverá)."""
        limite = max(60.0, self.config.busqueda_segundos * 4)
        for track_id in [t for t, track in self._tracks.items() if now - track.ultima_vez > limite]:
            del self._tracks[track_id]
            persona_id = self._por_track.pop(track_id, None)
            if persona_id is not None and self._personas[persona_id].track_id == track_id:
                self._personas[persona_id].track_id = None
