"""ComplianceEngine: convierte las detecciones de cada cuadro en estados por persona y en alertas.
Ver el recorrido completo en motor/__init__.py."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Iterable, Mapping, Sequence

from .configuracion import ComplianceConfig
from .geometria import association_cost, box_coverage, iou, point_box_distance, torso_box, visible_points
from .tipos import (
    Box, ComplianceResult, ComplianceState, DETAIL_COAT_OPEN, DETAIL_GOGGLES_OFF, EquipmentDetection,
    EquipmentRule, FACE_KEYPOINTS, FrameObservation, PersonDetection, PersonEquipmentStatus, SHOULDER_KEYPOINTS,
    SLOT_BODY, SLOT_HANDS, SLOT_HEAD, Sample, ViolationEvent, WRIST_KEYPOINTS,
)


@dataclass
class _RuleTrack:
    """Memoria del motor para UNA persona y UN EPP."""
    samples: deque[tuple[float, Sample]] = field(default_factory=deque)  # (instante, muestra) en la ventana
    state: ComplianceState = ComplianceState.NOT_VERIFIABLE  # decisión vigente (con histéresis)
    violation_started_at: float | None = None  # cuándo pasó a INCUMPLE
    alerted: bool = False  # ya se emitió la alerta de este INCUMPLE
    alert_detail: str | None = None  # detalle de la última alerta emitida
    verified_span: float = 0.0  # segundos entre la primera y la última muestra verificada
    verified_count: int = 0  # muestras verificadas (no UNKNOWN) en la ventana


@dataclass
class _PersonTrack:
    """Memoria de una persona: cuándo se la vio por última vez y su _RuleTrack por EPP."""
    last_seen: float
    rules: dict[str, _RuleTrack] = field(default_factory=dict)


class ComplianceEngine:
    """Mantiene el estado de una cámara. Crear una instancia por cámara.

    Uso: engine = ComplianceEngine(reglas); en cada cuadro, result = engine.update(observacion).
    Las reglas sin `model_class` (botas, vestimenta) no se pueden comprobar con el modelo: se
    muestran como NO_VERIFICABLE y nunca generan alertas (verificación manual del encargado).
    """

    def __init__(self, rules: Iterable[EquipmentRule], config: ComplianceConfig | None = None):
        all_rules = list(rules)
        self.config = config or ComplianceConfig()
        self.rules = [rule for rule in all_rules if rule.model_class]
        # El modelo no puede comprobarlas: nunca generan una infracción.
        self.unsupported_rules = [rule for rule in all_rules if not rule.model_class]
        # Memoria de cada persona. Clave: el track_id (int) si no está identificada, o ('persona', id) si
        # lo está: así una persona que recupera su identidad con otro track_id conserva su ventana, su
        # estado y si ya se avisó la falta.
        self._people: dict[object, _PersonTrack] = {}
        # Alertas recientes por EPP: (instante, track_id, caja, persona_id). Evita repetir la alerta de una persona.
        self._recent_events: dict[str, list[tuple[float, int, Box, int | None]]] = {}
        self._last_timestamp: float | None = None

    def _memory_key(self, track_id: int, persona_id: int | None) -> object:
        """Clave de memoria; al identificarse una persona su memoria de track pasa a la de persona."""
        if persona_id is None:
            return track_id
        key = ('persona', persona_id)
        if key not in self._people and track_id in self._people:
            self._people[key] = self._people.pop(track_id)
        return key

    def update(self, frame: FrameObservation, identities: Mapping[int, int] | None = None) -> ComplianceResult:
        """Procesa un cuadro: muestra por persona y regla -> ventana -> estado -> posible alerta.

        `identities` ({track_id: persona_id}) son las personas reconocidas en este cuadro. Para ellas la
        memoria y la espera entre alertas van por persona; para las demás, por track_id.
        """
        if self._last_timestamp is not None and frame.timestamp < self._last_timestamp:
            raise ValueError('Los timestamps de una cámara no pueden retroceder')
        self._last_timestamp = frame.timestamp
        config = self.config
        identities = identities or {}

        # Paso 2: muestras del cuadro. Las personas con pose y sin pose se evalúan por separado.
        persons = [p for p in frame.persons if p.confidence >= config.min_person_confidence]
        present = self._assign_equipment([p for p in persons if p.keypoints is None], frame.equipment)
        pose_samples = self._pose_samples([p for p in persons if p.keypoints is not None], frame.equipment)

        statuses: list[PersonEquipmentStatus] = []
        events: list[ViolationEvent] = []
        for person in persons:
            persona_id = identities.get(person.track_id)
            key = self._memory_key(person.track_id, persona_id)
            track = self._people.setdefault(key, _PersonTrack(last_seen=frame.timestamp))
            track.last_seen = frame.timestamp
            for rule in self.rules:
                rule_track = track.rules.setdefault(rule.equipment_id, _RuleTrack())
                if person.keypoints is not None:
                    sample = pose_samples[(person.track_id, rule.equipment_id)]
                elif not self._slot_visible(person, rule.slot, frame.frame_size):
                    sample = Sample.UNKNOWN
                elif (person.track_id, rule.equipment_id) in present:
                    sample = Sample.PRESENT
                else:
                    sample = Sample.ABSENT
                ratio = self._advance(rule_track, frame.timestamp, sample)  # paso 3: ventana y estado
                display, progress = self._display_state(rule_track, ratio)
                severity = detail = None
                if display is ComplianceState.VIOLATION:
                    detail = self._violation_detail(rule_track, rule)
                    severity = self.config.misplaced_severity if detail else rule.severity
                statuses.append(PersonEquipmentStatus(
                    person.track_id, rule.equipment_id, display, ratio, progress, severity, detail,
                ))
                event = self._maybe_emit(person, rule, rule_track, frame.timestamp, ratio, persona_id)  # paso 4: alerta
                if event:
                    events.append(event)
            for rule in self.unsupported_rules:
                statuses.append(PersonEquipmentStatus(
                    person.track_id, rule.equipment_id, ComplianceState.NOT_VERIFIABLE, None,
                ))

        self._forget_stale(frame.timestamp)
        return ComplianceResult(frame.timestamp, tuple(statuses), tuple(events))

    def _assign_equipment(
        self, persons: Sequence[PersonDetection], equipment: Sequence[EquipmentDetection],
    ) -> set[tuple[int, str]]:
        """Sin pose: pares (persona, EPP) en que el EPP detectado cae en la zona de esa persona."""
        present: set[tuple[int, str]] = set()
        for rule in self.rules:
            for item in equipment:
                if item.name != rule.model_class or item.confidence < self.config.min_equipment_confidence:
                    continue
                # Cada objeto se asigna solo a la persona más compatible, para no
                # dar por cumplido a alguien con el EPP de quien está a su lado.
                candidates = [
                    (cost, person.track_id)
                    for person in persons
                    if (cost := association_cost(item.box, person.box, rule.slot)) is not None
                ]
                if candidates:
                    present.add((min(candidates)[1], rule.equipment_id))
        return present

    def _visible_parts(self, person: PersonDetection, slot: str) -> dict:
        """Partes del cuerpo visibles para una zona: {nombre: punto o caja}. Vacío = no verificable."""
        config = self.config
        min_conf = config.min_keypoint_confidence
        if person.box[3] - person.box[1] < config.min_person_height_px:
            return {}
        if person.visible_slots is not None and slot not in person.visible_slots:
            return {}
        if config.require_shoulder and not visible_points(person, SHOULDER_KEYPOINTS, min_conf):
            # Solo manos o solo cara (primer plano): no se sabe de quién son ni si la persona está
            # en el encuadre; el modelo de pose llega a inventar una cara sobre unas manos.
            return {}
        if slot in SLOT_HANDS:
            return visible_points(person, WRIST_KEYPOINTS, min_conf)
        if slot in SLOT_HEAD:
            face = visible_points(person, FACE_KEYPOINTS, min_conf)
            if not face:
                return {}
            xs, ys = [p[0] for p in face.values()], [p[1] for p in face.values()]
            return {'cara': (sum(xs) / len(xs), sum(ys) / len(ys))}
        if slot in SLOT_BODY:
            torso = torso_box(person, min_conf, config.coat_upper_torso_ratio)
            return {'torso': torso} if torso else {}
        return {}  # Zona sin soporte de pose (por ejemplo pies): no se evalúa.

    def _pose_samples(
        self, persons: Sequence[PersonDetection], equipment: Sequence[EquipmentDetection],
    ) -> dict[tuple[int, str], Sample]:
        """Evalúa cada regla con puntos clave: zona visible primero, luego EPP cerca de ella.

        Guantes: cada muñeca visible se evalúa por separado; basta una muñeca
        visible sin guante para que la muestra sea AUSENTE.

        Para cada regla:
        1. `parts`: partes visibles de cada persona (muñecas, cara o torso).
        2. Cada EPP detectado se asigna a la persona con la parte más cercana: va a `covered`
           (bien puesto) o a `partial` (bata abierta, lentes fuera de los ojos).
        3. La muestra sale de comparar las partes visibles con las cubiertas.
        """
        config = self.config
        heights = {p.track_id: max(1.0, p.box[3] - p.box[1]) for p in persons}
        light = {p.track_id: p.torso_light for p in persons}
        samples: dict[tuple[int, str], Sample] = {}
        for rule in self.rules:
            parts = {person.track_id: self._visible_parts(person, rule.slot) for person in persons}
            covered: dict[int, set] = {track_id: set() for track_id in parts}
            partial: dict[int, set] = {track_id: set() for track_id in parts}
            for item in equipment:
                if item.name != rule.model_class or item.confidence < config.min_equipment_confidence:
                    continue
                # Cada objeto va solo a la persona más compatible; dentro de ella
                # cubre todas las partes que alcance (por ejemplo, dos manos juntas).
                best: tuple[float, int, set] | None = None
                misplaced: tuple[float, int] | None = None  # lentes cerca, pero no en los ojos
                closed = True
                for track_id, person_parts in parts.items():
                    matched, best_cost = set(), None
                    for name, part in person_parts.items():
                        if rule.slot in SLOT_BODY:
                            coverage = box_coverage(part, item.box)
                            ok, cost = coverage >= config.coat_open_min_coverage, 1.0 - coverage
                            if light[track_id] is not None and light[track_id] < config.coat_min_light:
                                ok = False  # torso oscuro: el modelo confundió la ropa con una bata
                        else:
                            limit = (config.glove_max_wrist_distance if rule.slot in SLOT_HANDS
                                     else config.goggles_max_face_distance)
                            cost = point_box_distance(part, item.box) / heights[track_id]
                            ok = cost <= limit
                        if ok:
                            matched.add(name)
                            best_cost = cost if best_cost is None else min(best_cost, cost)
                    if matched and (best is None or best_cost < best[0]):
                        best = (best_cost, track_id, matched)
                    elif not matched and rule.slot in SLOT_HEAD and person_parts:
                        cost = min(point_box_distance(part, item.box) for part in person_parts.values()) / heights[track_id]
                        if cost <= config.goggles_misplaced_max_distance and (misplaced is None or cost < misplaced[0]):
                            misplaced = (cost, track_id)
                if not best and misplaced:
                    partial[misplaced[1]] |= set(parts[misplaced[1]])
                if best:
                    if rule.slot in SLOT_BODY:
                        # Cerrada: cubre casi todo el torso y el torso es claro (con el color) o, sin
                        # dato de color, la confianza es alta. Si no, abierta.
                        covers = 1.0 - best[0] >= config.min_coat_torso_coverage
                        torso_light = light[best[1]]
                        closed = covers and (torso_light >= config.coat_closed_min_light if torso_light is not None
                                             else item.confidence >= config.coat_closed_min_confidence)
                    (covered if closed else partial)[best[1]] |= best[2]

            # Muestra de cada persona para esta regla.
            for track_id, person_parts in parts.items():
                if not person_parts:
                    sample = Sample.UNKNOWN
                elif set(person_parts) <= covered[track_id]:
                    sample = Sample.PRESENT
                elif set(person_parts) <= covered[track_id] | partial[track_id]:
                    sample = Sample.PARTIAL
                elif (rule.slot in SLOT_BODY and light[track_id] is not None
                      and light[track_id] >= config.coat_min_light):
                    # Bata no detectada, pero el torso es claro: puede ser una bata que el modelo no vio
                    # (tapada por las manos, de lado). No es prueba de que falte. Sin bata, el torso
                    # medido nunca pasó de 0.04 en los videos del equipo.
                    sample = Sample.UNKNOWN
                else:
                    sample = Sample.ABSENT
                samples[(track_id, rule.equipment_id)] = sample
        return samples

    def _slot_visible(self, person: PersonDetection, slot: str, frame_size: tuple[int, int] | None) -> bool:
        """Sin pose: si la zona puede estar en el cuadro (persona grande y no cortada por el borde)."""
        x1, y1, x2, _ = person.box
        if person.box[3] - y1 < self.config.min_person_height_px:
            return False
        if person.visible_slots is not None and slot not in person.visible_slots:
            return False
        margin = self.config.edge_margin_px
        if slot in SLOT_HEAD and y1 <= margin:
            return False
        if frame_size and slot in SLOT_HANDS and (x1 <= margin or x2 >= frame_size[0] - margin):
            return False
        return True

    def _advance(self, track: _RuleTrack, now: float, sample: Sample) -> float | None:
        """Añade la muestra, descarta las que salen de la ventana y actualiza el estado.

        Devuelve la proporción de muestras verificadas con el EPP bien puesto (None si no hay
        ninguna verificada). PARTIAL cuenta como "no presente" para esta proporción.
        """
        config = self.config
        track.samples.append((now, sample))
        while track.samples and now - track.samples[0][0] > config.window_seconds:
            track.samples.popleft()

        verified = [item for item in track.samples if item[1] is not Sample.UNKNOWN]
        if not verified:
            self._set_state(track, ComplianceState.NOT_VERIFIABLE, now)
            return None

        ratio = sum(item[1] is Sample.PRESENT for item in verified) / len(verified)
        track.verified_span = verified[-1][0] - verified[0][0]
        track.verified_count = len(verified)
        enough = (
            len(verified) >= config.min_verified_samples
            and verified[-1][0] - verified[0][0] >= config.min_verified_seconds
        )
        if enough:
            if ratio <= config.violation_max_present_ratio:
                self._set_state(track, ComplianceState.VIOLATION, now)
            elif ratio >= config.compliant_min_present_ratio:
                self._set_state(track, ComplianceState.COMPLIANT, now)
            # Entre ambos umbrales se conserva el estado anterior (histéresis).
        return ratio

    def _display_state(self, track: _RuleTrack, ratio: float | None) -> tuple[ComplianceState, float]:
        """Estado para mostrar. No altera la decisión del motor (histéresis y alertas)."""
        config = self.config
        if track.state is ComplianceState.VIOLATION:
            return ComplianceState.VIOLATION, 1.0
        if ratio is None:
            return ComplianceState.NOT_VERIFIABLE, 0.0
        if ratio < config.compliant_min_present_ratio:
            # 100 % solo cuando se cumplen tiempo, muestras y proporción a la vez.
            by_time = min(1.0, track.verified_span / config.min_verified_seconds,
                          track.verified_count / config.min_verified_samples)
            span = config.compliant_min_present_ratio - config.violation_max_present_ratio
            by_ratio = min(1.0, max(0.0, (config.compliant_min_present_ratio - ratio) / span))
            return ComplianceState.AT_RISK, round(min(by_time, by_ratio), 2)
        if track.state is ComplianceState.COMPLIANT:
            return ComplianceState.COMPLIANT, 0.0
        return ComplianceState.NOT_VERIFIABLE, 0.0  # EPP presente, aún sin tiempo suficiente

    @staticmethod
    def _set_state(track: _RuleTrack, state: ComplianceState, now: float) -> None:
        """Cambia el estado; al entrar en INCUMPLE se anota el inicio y se permite una alerta nueva."""
        if state is track.state:
            return
        track.state = state
        if state is ComplianceState.VIOLATION:
            track.violation_started_at = now
            track.alerted = False
        else:
            track.violation_started_at = None

    def _maybe_emit(
        self, person: PersonDetection, rule: EquipmentRule, track: _RuleTrack, now: float, ratio: float | None,
        persona_id: int | None = None,
    ) -> ViolationEvent | None:
        """Alerta para un INCUMPLE todavía no avisado, o None.

        No se avisa dos veces el mismo INCUMPLE, salvo que pase de leve a grave. Tampoco se avisa
        si en `cooldown_seconds` ya hubo una alerta de ese EPP para la misma persona:
        - identificada: la misma persona_id (aunque tenga otro track_id);
        - sin identificar: el mismo track_id o una caja casi igual (el seguimiento a veces cambia el
          número de una persona). La caja no se usa entre dos personas identificadas distintas.
        """
        if track.state is not ComplianceState.VIOLATION:
            return None
        detail = self._violation_detail(track, rule)
        # Una falta leve (bata abierta) que pasa a grave (se quita la bata) se avisa otra vez.
        escalated = track.alerted and track.alert_detail is not None and detail is None
        if track.alerted and not escalated:
            return None
        recent = [
            entry for entry in self._recent_events.get(rule.equipment_id, [])
            if now - entry[0] < self.config.cooldown_seconds
        ]
        self._recent_events[rule.equipment_id] = recent
        # Un cambio de track_id no debe duplicar la alerta de la misma persona.
        def same_person(entry) -> bool:
            if persona_id is not None and entry[3] is not None:
                return entry[3] == persona_id  # dos identificadas: solo cuenta quién es
            return entry[1] == person.track_id or iou(entry[2], person.box) >= self.config.same_person_iou

        if not escalated and any(same_person(entry) for entry in recent):
            return None
        track.alerted = True
        track.alert_detail = detail
        recent.append((now, person.track_id, person.box, persona_id))
        return ViolationEvent(
            track_id=person.track_id,
            equipment_id=rule.equipment_id,
            model_class=rule.model_class or '',
            severity=self.config.misplaced_severity if detail else rule.severity,
            timestamp=now,
            started_at=track.violation_started_at or now,
            person_box=person.box,
            present_ratio=ratio if ratio is not None else 0.0,
            rule_code=rule.rule_code,
            detail=detail,
            persona_id=persona_id,
        )

    def _violation_detail(self, track: _RuleTrack, rule: EquipmentRule) -> str | None:
        """Detalle de "mal puesto" si casi todas las muestras sin el EPP correcto lo vieron mal puesto."""
        missing = [s for _, s in track.samples if s in (Sample.ABSENT, Sample.PARTIAL)]
        if not missing:
            return None
        share = sum(s is Sample.PARTIAL for s in missing) / len(missing)
        if share < self.config.misplaced_min_ratio:
            return None
        return DETAIL_COAT_OPEN if rule.slot in SLOT_BODY else DETAIL_GOGGLES_OFF if rule.slot in SLOT_HEAD else None

    def _forget_stale(self, now: float) -> None:
        """Olvida a las personas que no aparecen desde hace `track_ttl_seconds`. A una persona
        identificada se la recuerda `cooldown_seconds`: puede volver con otro track_id."""
        def ttl(key) -> float:
            return max(self.config.track_ttl_seconds, self.config.cooldown_seconds) if isinstance(key, tuple) \
                else self.config.track_ttl_seconds
        stale = [
            track_id for track_id, track in self._people.items()
            if now - track.last_seen > ttl(track_id)
        ]
        for track_id in stale:
            del self._people[track_id]
