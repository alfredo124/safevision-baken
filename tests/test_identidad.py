"""Identidad durante la práctica (Fase 2): estados, reasociación y espera entre alertas por persona."""
import tests  # noqa: F401  Primero: BD y capturas temporales (nunca las reales).
import unittest

from app.modules.reglas_lab.cumplimiento.identidad import (
    ConfigIdentidad, EstadoIdentidad, GestorIdentidad, METODO_POSICION, METODO_PROBABLE, METODO_ROSTRO,
)
from app.modules.reglas_lab.cumplimiento.motor import ComplianceEngine, EquipmentRule, FrameObservation, PersonDetection

GLOVES = EquipmentRule('guantes', 'manos', 'gloves', 'ALTO')
A = (100.0, 100.0, 200.0, 400.0)
B = (400.0, 100.0, 500.0, 400.0)
NOMBRES = {1: 'Ana', 2: 'Beto'}


def p(track_id, box=A):
    return PersonDetection(track_id, box, 0.9)


class Reconocedor:
    """Reconoce por la caja: {caja: (persona_id, similitud)}; cuenta los intentos."""
    def __init__(self, caras=None):
        self.caras = dict(caras or {})
        self.intentos = 0

    def __call__(self, frame, box):
        self.intentos += 1
        return self.caras.get(box)


class GestorIdentidadTest(unittest.TestCase):
    def test_ingreso_identifica_y_no_reconoce_cada_cuadro(self):
        rec = Reconocedor({A: (1, 0.7)})
        gestor = GestorIdentidad(rec, NOMBRES)
        for t in range(10):
            r = gestor.update(t * 0.5, [p(5)], frame=object())
        identidad = r.por_track[5]
        self.assertEqual((identidad.estado, identidad.nombre, identidad.metodo), (EstadoIdentidad.IDENTIFICADO, 'Ana', METODO_ROSTRO))
        self.assertEqual(rec.intentos, 1)  # ya identificada: no se vuelve a reconocer

    def test_confirmaciones_antes_de_asignar(self):
        rec = Reconocedor({A: (1, 0.5)})
        gestor = GestorIdentidad(rec, NOMBRES, ConfigIdentidad(confirmaciones=2))
        r = gestor.update(0.0, [p(5)], frame=object())
        self.assertIs(r.por_track[5].estado, EstadoIdentidad.DESCONOCIDO)  # un acierto suelto no basta
        rec.caras[A] = (2, 0.5)
        r = gestor.update(1.0, [p(5)], frame=object())
        self.assertIs(r.por_track[5].estado, EstadoIdentidad.DESCONOCIDO)  # otra persona reinicia la cuenta
        r = gestor.update(2.0, [p(5)], frame=object())
        self.assertEqual(r.por_track[5].nombre, 'Beto')

    def test_rostro_no_quita_el_nombre_a_quien_sigue_visible(self):
        """Ana sigue visible en su track: otro track que el rostro confunda con ella no se queda con su nombre
        (el conflicto hace verificar el track de Ana, y su rostro confirma que es ella)."""
        rec = Reconocedor({A: (1, 0.8)})
        gestor = GestorIdentidad(rec, NOMBRES, ConfigIdentidad(busqueda_segundos=15, buffer_segundos=10))
        gestor.update(0.0, [p(5)], frame=object())
        rec.caras[B] = (1, 0.6)  # el rostro de otra persona se confunde con Ana
        for t in range(1, 6):
            r = gestor.update(float(t), [p(5), p(9, B)], frame=object())
        self.assertEqual(r.por_track[5].nombre, 'Ana')
        self.assertIs(r.por_track[9].estado, EstadoIdentidad.DESCONOCIDO)

    def test_ausente_cede_el_nombre_al_rostro_confirmado(self):
        """Prueba del 2026-11-29: el track de Daniel desapareció en medio del cuadro y su rostro, reconocido 6
        veces en otro track, quedaba bloqueado 35 s. Ahora, con 2 confirmaciones, recibe su nombre."""
        rec = Reconocedor({A: (2, 0.8)})
        gestor = GestorIdentidad(rec, NOMBRES, ConfigIdentidad(confirmaciones=2))
        gestor.update(0.0, [p(5)], frame=object())
        gestor.update(1.0, [p(5)], frame=object())  # Beto en el 5 (2 confirmaciones)
        gestor.update(3.0, [], frame=object())  # su track se pierde en medio del cuadro
        rec.caras[B] = (2, 0.65)
        gestor.update(4.0, [p(9, B)], frame=object())
        r = gestor.update(5.0, [p(9, B)], frame=object())
        self.assertEqual(r.por_track[9].nombre, 'Beto')

    def test_rostro_si_reconoce_a_quien_salio_por_el_borde(self):
        import numpy as np
        frame = np.zeros((480, 640, 3), np.uint8)
        borde = (600.0, 100.0, 640.0, 400.0)
        rec = Reconocedor({borde: (1, 0.8)})
        gestor = GestorIdentidad(rec, NOMBRES, ConfigIdentidad(busqueda_segundos=15, buffer_segundos=10))
        gestor.update(0.0, [p(5, borde)], frame=frame)
        rec.caras[B] = (1, 0.8)
        r = gestor.update(3.0, [p(9, B)], frame=frame)  # salió por la derecha y vuelve con otro track
        self.assertEqual(r.por_track[9].persona_id, 1)

    def test_verificacion_corrige_un_nombre_equivocado(self):
        """El seguimiento reutilizó el track de Ana para Beto (prueba del 2026-11-28): el rostro lo corrige."""
        rec = Reconocedor({A: (1, 0.8)})
        config = ConfigIdentidad(verificar_segundos=3, confirmaciones_correccion=2)
        gestor = GestorIdentidad(rec, NOMBRES, config)
        gestor.update(0.0, [p(5)], frame=object())
        rec.caras[A] = (2, 0.7)  # ahora en el track 5 está Beto
        r = gestor.update(3.0, [p(5)], frame=object())
        self.assertEqual(r.por_track[5].nombre, 'Ana')  # una sola verificación en contra no basta
        r = gestor.update(6.0, [p(5)], frame=object())
        self.assertEqual((r.por_track[5].nombre, r.por_track[5].metodo), ('Beto', METODO_ROSTRO))
        self.assertIs(gestor.estados()[1], EstadoIdentidad.BUSCANDO)

    def test_track_revivido_se_verifica_enseguida(self):
        rec = Reconocedor({A: (1, 0.8)})
        gestor = GestorIdentidad(rec, NOMBRES, ConfigIdentidad(verificar_segundos=3))
        gestor.update(0.0, [p(5)], frame=object())
        gestor.update(2.0, [], frame=object())  # se pierde
        rec.caras[A] = (2, 0.8)  # el seguimiento revive el track 5 con otra persona
        gestor.update(4.0, [p(5)], frame=object())
        r = gestor.update(5.0, [p(5)], frame=object())  # 1 s después, no 3
        self.assertEqual(r.por_track[5].nombre, 'Beto')

    def test_verificacion_intercambia_a_dos_que_se_cruzaron(self):
        rec = Reconocedor({A: (1, 0.8), B: (2, 0.8)})
        gestor = GestorIdentidad(rec, NOMBRES, ConfigIdentidad(verificar_segundos=3, verificaciones_por_segundo=4))
        gestor.update(0.0, [p(5, A), p(6, B)], frame=object())
        rec.caras.update({A: (2, 0.7), B: (1, 0.7)})  # se cruzaron: el track 5 es Beto y el 6 es Ana
        for t in (3.0, 6.0, 9.0):
            r = gestor.update(t, [p(5, A), p(6, B)], frame=object())
        self.assertEqual((r.por_track[5].nombre, r.por_track[6].nombre), ('Beto', 'Ana'))

    def test_verificacion_sin_rostro_mantiene_el_nombre(self):
        rec = Reconocedor({A: (1, 0.8)})
        gestor = GestorIdentidad(rec, NOMBRES, ConfigIdentidad(verificar_segundos=3))
        gestor.update(0.0, [p(5)], frame=object())
        rec.caras.clear()  # de espaldas o lejos
        for t in (3.0, 6.0, 9.0):
            r = gestor.update(t, [p(5)], frame=object())
        self.assertEqual(r.por_track[5].nombre, 'Ana')

    def test_rostro_le_gana_a_un_nombre_supuesto(self):
        """Prueba del 2026-11-28: una persona sentada al fondo recibió por posición el nombre de Beto y luego
        el Beto real, reconocido por su rostro, quedaba sin nombre."""
        mesa = (110.0, 105.0, 210.0, 405.0)
        rec = Reconocedor({A: (2, 0.8)})
        gestor = GestorIdentidad(rec, NOMBRES)
        gestor.update(0.0, [p(5)], frame=object())  # Beto por su rostro en A
        rec.caras.clear()
        gestor.update(2.0, [], frame=object())
        r = gestor.update(3.0, [p(8, mesa)], frame=object())
        self.assertEqual((r.por_track[8].nombre, r.por_track[8].metodo), ('Beto', METODO_POSICION))
        rec.caras[B] = (2, 0.7)  # el Beto real aparece y se le ve el rostro
        r = gestor.update(5.0, [p(8, mesa), p(9, B)], frame=object())
        self.assertEqual((r.por_track[9].nombre, r.por_track[9].metodo), ('Beto', METODO_ROSTRO))
        self.assertIs(r.por_track[8].estado, EstadoIdentidad.DESCONOCIDO)

    def test_lejanos_sin_rostro_no_impiden_verificar(self):
        """Personas al fondo sin rostro reconocible no agotan el cupo: se verifica igual a quien tiene nombre."""
        lejos = [p(t, (300.0 + t * 20, 100.0, 310.0 + t * 20, 130.0)) for t in (20, 21, 22)]
        rec = Reconocedor({A: (1, 0.8)})
        gestor = GestorIdentidad(rec, NOMBRES, ConfigIdentidad(verificar_segundos=3))
        gestor.update(0.0, [p(5)], frame=object())
        rec.caras[A] = (2, 0.8)  # en el track 5 ahora está Beto
        for t in range(1, 10):
            r = gestor.update(float(t), [p(5)] + lejos, frame=object())
        self.assertEqual(r.por_track[5].nombre, 'Beto')

    def test_posicion_exige_tamano_parecido(self):
        rec = Reconocedor({A: (1, 0.8)})
        gestor = GestorIdentidad(rec, NOMBRES)
        gestor.update(0.0, [p(5)], frame=object())  # de pie: 300 px de alto
        rec.caras.clear()
        gestor.update(2.0, [], frame=object())
        sentada = (120.0, 200.0, 200.0, 300.0)  # cerca, pero de 100 px de alto
        r = gestor.update(3.0, [p(8, sentada)], frame=object())
        self.assertIs(r.por_track[8].estado, EstadoIdentidad.DESCONOCIDO)

    def test_nombre_libre_tras_una_correccion_se_asigna_enseguida(self):
        """Prueba del 2026-11-29: en un cruce la verificación le quitó el nombre a Beto (su track era de Ana) y
        luego el Beto real, reconocido 4 veces en otro track, quedó 10 s bloqueado."""
        rec = Reconocedor({A: (2, 0.8)})
        gestor = GestorIdentidad(rec, NOMBRES, ConfigIdentidad(verificar_segundos=3))
        gestor.update(0.0, [p(5)], frame=object())  # Beto en el track 5
        rec.caras[A] = (1, 0.7)  # el seguimiento le pasó el track 5 a Ana
        gestor.update(3.0, [p(5)], frame=object())
        r = gestor.update(6.0, [p(5)], frame=object())
        self.assertEqual(r.por_track[5].nombre, 'Ana')  # corregido
        rec.caras[B] = (2, 0.75)  # Beto aparece en otro track
        gestor.update(7.0, [p(5), p(9, B)], frame=object())
        r = gestor.update(8.0, [p(5), p(9, B)], frame=object())
        self.assertEqual(r.por_track[9].nombre, 'Beto')

    def test_track_en_duda_cede_el_nombre(self):
        """El track que lleva el nombre de Ana ya fue verificado como Beto: Ana, reconocida en otro track, lo recibe."""
        rec = Reconocedor({A: (1, 0.8)})
        gestor = GestorIdentidad(rec, NOMBRES, ConfigIdentidad(verificar_segundos=3))
        gestor.update(0.0, [p(5)], frame=object())  # Ana en el track 5
        rec.caras.update({A: (2, 0.7), B: (1, 0.7)})  # cruce: en el 5 está Beto y Ana aparece en el 9
        gestor.update(3.0, [p(5), p(9, B)], frame=object())  # verificación del 5: dice Beto (1 voto)
        r = gestor.update(4.0, [p(5), p(9, B)], frame=object())
        self.assertEqual(r.por_track[9].nombre, 'Ana')

    def test_sin_eventos_no_se_vuelve_a_comparar_el_rostro(self):
        """Una vez asignado el nombre, sin cruces ni reapariciones no se gasta CPU en verificarlo."""
        rec = Reconocedor({A: (1, 0.8)})
        gestor = GestorIdentidad(rec, NOMBRES)  # verificar_segundos=0: solo por eventos
        for t in range(30):
            r = gestor.update(float(t), [p(5)], frame=object())
        self.assertEqual(r.por_track[5].nombre, 'Ana')
        self.assertEqual(rec.intentos, 1)

    def test_cruce_verifica_al_separarse_y_corrige_el_intercambio(self):
        izq, der = (100.0, 100.0, 200.0, 400.0), (400.0, 100.0, 500.0, 400.0)
        centro_a, centro_b = (240.0, 100.0, 340.0, 400.0), (260.0, 100.0, 360.0, 400.0)
        rec = Reconocedor({izq: (1, 0.8), der: (2, 0.8)})
        gestor = GestorIdentidad(rec, NOMBRES)
        gestor.update(0.0, [p(5, izq), p(6, der)], frame=object())
        intentos = rec.intentos
        for t in (1.0, 2.0):  # se cruzan: cajas solapadas, no se verifica (los rostros se tapan)
            gestor.update(t, [p(5, centro_a), p(6, centro_b)], frame=object())
        self.assertEqual(rec.intentos, intentos)
        # Se separan con los tracks intercambiados: el 5 quedó a la derecha (Beto) y el 6 a la izquierda (Ana).
        for t in (3.0, 4.0, 5.0, 6.0, 7.0):
            r = gestor.update(t, [p(5, der), p(6, izq)], frame=object())
        self.assertEqual((r.por_track[5].nombre, r.por_track[6].nombre), ('Beto', 'Ana'))
        # Ya resuelto: sin más eventos no se sigue comparando.
        intentos = rec.intentos
        for t in (8.0, 9.0, 10.0):
            gestor.update(t, [p(5, der), p(6, izq)], frame=object())
        self.assertEqual(rec.intentos, intentos)

    def test_evento_sin_rostro_visible_mantiene_el_nombre_y_termina(self):
        rec = Reconocedor({A: (1, 0.8)})
        gestor = GestorIdentidad(rec, NOMBRES, ConfigIdentidad(verificacion_intentos=3))
        gestor.update(0.0, [p(5)], frame=object())
        gestor.update(2.0, [], frame=object())
        rec.caras.clear()  # vuelve de espaldas
        for t in range(3, 12):
            r = gestor.update(float(t), [p(5)], frame=object())
        self.assertEqual(r.por_track[5].nombre, 'Ana')
        self.assertEqual(rec.intentos, 1 + 3)  # 3 intentos por la reaparición y nada más

    def test_conflicto_hace_verificar_al_que_lleva_el_nombre(self):
        """Prueba del 2026-11-29: el seguimiento cambió la persona del track 5 sin que las cajas se solaparan
        (sin evento de cruce); el rostro del verdadero Beto en otro track dispara la verificación del 5."""
        rec = Reconocedor({A: (2, 0.8)})
        gestor = GestorIdentidad(rec, NOMBRES)
        gestor.update(0.0, [p(5)], frame=object())  # Beto en el track 5 (por rostro)
        rec.caras.update({A: (1, 0.7), B: (2, 0.75)})  # ahora el 5 es Ana y Beto está en el 9
        for t in range(1, 7):
            r = gestor.update(float(t), [p(5), p(9, B)], frame=object())
        self.assertEqual((r.por_track[5].nombre, r.por_track[9].nombre), ('Ana', 'Beto'))

    def test_desconocido_con_limite_de_intentos(self):
        rec = Reconocedor()
        gestor = GestorIdentidad(rec, NOMBRES, ConfigIdentidad(intentos_por_segundo=2, segundos_entre_intentos=1))
        personas = [p(t, (t * 10.0, 0.0, t * 10.0 + 50, 200.0)) for t in range(1, 6)]
        r = gestor.update(0.0, personas, frame=object())
        self.assertEqual(rec.intentos, 2)  # 5 personas sin identidad, solo 2 intentos por segundo
        self.assertTrue(all(i.estado is EstadoIdentidad.DESCONOCIDO and i.nombre is None for i in r.por_track.values()))

    def test_buscando_perdido_con_aviso_y_recuperacion_por_rostro(self):
        rec = Reconocedor({A: (1, 0.8)})
        gestor = GestorIdentidad(rec, NOMBRES, ConfigIdentidad(busqueda_segundos=15))
        gestor.update(0.0, [p(5)], frame=object())
        gestor.update(3.0, [], frame=object())
        self.assertIs(gestor.estados()[1], EstadoIdentidad.BUSCANDO)
        r = gestor.update(16.0, [], frame=object())
        self.assertIs(gestor.estados()[1], EstadoIdentidad.PERDIDO)
        self.assertEqual([(a.nombre, a.tipo) for a in r.avisos], [('Ana', 'PERDIDO')])
        self.assertEqual(gestor.update(17.0, [], frame=object()).avisos, [])  # se avisa una vez
        r = gestor.update(30.0, [p(9)], frame=object())  # vuelve con otro track y se ve su rostro
        self.assertEqual(r.por_track[9].persona_id, 1)
        self.assertEqual([a.tipo for a in r.avisos], ['RECUPERADO'])

    def test_reasociacion_por_posicion(self):
        rec = Reconocedor({A: (1, 0.8)})
        gestor = GestorIdentidad(rec, NOMBRES)
        gestor.update(0.0, [p(5)], frame=object())
        rec.caras.clear()  # de espaldas: ya no se ve el rostro
        gestor.update(2.0, [], frame=object())
        cerca = (110.0, 105.0, 210.0, 405.0)
        r = gestor.update(3.0, [p(8, cerca), p(9, B)], frame=object())
        self.assertEqual((r.por_track[8].persona_id, r.por_track[8].metodo), (1, METODO_POSICION))
        self.assertIs(r.por_track[9].estado, EstadoIdentidad.DESCONOCIDO)

    def test_reasociacion_probable_por_descarte(self):
        """Desactivada por defecto (prueba del 2026-11-28: dio el nombre a otra persona); se puede activar."""
        for activa, esperado in ((False, (None, None)), (True, (1, METODO_PROBABLE))):
            rec = Reconocedor({A: (1, 0.8)})
            gestor = GestorIdentidad(rec, NOMBRES, ConfigIdentidad(probable=activa))
            gestor.update(0.0, [p(5)], frame=object())
            rec.caras.clear()
            gestor.update(2.0, [], frame=object())
            r = gestor.update(3.0, [p(8, B)], frame=object())  # lejos, pero es el único track nuevo
            self.assertEqual((r.por_track[8].persona_id, r.por_track[8].metodo), esperado)

    def test_posicion_solo_poco_despues_de_perderla(self):
        rec = Reconocedor({A: (1, 0.8)})
        gestor = GestorIdentidad(rec, NOMBRES)
        gestor.update(0.0, [p(5)], frame=object())
        rec.caras.clear()
        gestor.update(2.0, [], frame=object())
        cerca = (110.0, 105.0, 210.0, 405.0)
        r = gestor.update(8.0, [p(8, cerca)], frame=object())  # 8 s después: ya no es un corte del seguimiento
        self.assertIs(r.por_track[8].estado, EstadoIdentidad.DESCONOCIDO)

    def test_quien_salio_por_el_costado_no_deja_su_nombre(self):
        """Prueba del 2026-11-28: Daniel salió por la izquierda y quien entró por ahí recibió su nombre."""
        import numpy as np
        frame = np.zeros((1280, 720, 3), np.uint8)
        izquierda = (0.0, 523.0, 202.0, 1110.0)
        rec = Reconocedor({izquierda: (2, 0.7)})
        gestor = GestorIdentidad(rec, NOMBRES)
        gestor.update(0.0, [p(22, izquierda)], frame=frame)
        rec.caras.clear()
        gestor.update(1.5, [], frame=frame)
        r = gestor.update(2.5, [p(36, (10.0, 540.0, 200.0, 1100.0))], frame=frame)  # alguien entra por el mismo lado
        self.assertIs(r.por_track[36].estado, EstadoIdentidad.DESCONOCIDO)

    def test_no_se_reasocia_a_un_track_que_ya_existia(self):
        rec = Reconocedor({A: (1, 0.8)})
        gestor = GestorIdentidad(rec, NOMBRES)
        gestor.update(0.0, [p(5), p(7, B)], frame=object())  # 7: visitante desde el inicio
        rec.caras.clear()
        gestor.update(2.0, [p(7, B)], frame=object())
        r = gestor.update(3.0, [p(7, B)], frame=object())
        self.assertIs(r.por_track[7].estado, EstadoIdentidad.DESCONOCIDO)

    def test_no_asigna_una_persona_a_dos_tracks_visibles(self):
        rec = Reconocedor({A: (1, 0.8), B: (1, 0.5)})
        gestor = GestorIdentidad(rec, NOMBRES)
        r = gestor.update(0.0, [p(5, A), p(6, B)], frame=object())
        identificados = [i for i in r.por_track.values() if i.persona_id == 1]
        self.assertEqual(len(identificados), 1)


def correr(engine, desde, hasta, track_id, persona_id=None, box=A, paso=0.5):
    eventos, t = [], desde
    identities = {track_id: persona_id} if persona_id is not None else None
    while t < hasta:
        eventos += engine.update(FrameObservation(t, [PersonDetection(track_id, box, 0.9)], [], (640, 480)), identities).events
        t += paso
    return eventos


class EsperaPorPersonaTest(unittest.TestCase):
    def test_identificada_con_otro_track_no_repite_la_alerta(self):
        engine = ComplianceEngine([GLOVES])
        primera = correr(engine, 0, 20, track_id=5, persona_id=1)
        self.assertEqual(len(primera), 1)
        self.assertEqual(primera[0].persona_id, 1)
        # Se pierde y vuelve con otro track_id, en otro lugar (la caja no coincide), misma falta.
        segunda = correr(engine, 25, 50, track_id=9, persona_id=1, box=B)
        self.assertEqual(segunda, [])

    def test_desconocida_con_otro_track_y_otra_caja_si_alerta(self):
        engine = ComplianceEngine([GLOVES])
        self.assertEqual(len(correr(engine, 0, 20, track_id=5)), 1)
        # Sin identidad no hay forma de saber que es la misma persona: se mantiene el criterio por track/caja.
        self.assertEqual(len(correr(engine, 25, 50, track_id=9, box=B)), 1)

    def test_dos_identificadas_en_la_misma_zona_alertan_cada_una(self):
        engine = ComplianceEngine([GLOVES])
        self.assertEqual(len(correr(engine, 0, 20, track_id=5, persona_id=1)), 1)
        # Otra persona identificada en la misma posición (caja igual): no la bloquea la caja de la primera.
        self.assertEqual(len(correr(engine, 25, 50, track_id=9, persona_id=2)), 1)

    def test_desconocida_misma_caja_sigue_bloqueada(self):
        engine = ComplianceEngine([GLOVES])
        self.assertEqual(len(correr(engine, 0, 20, track_id=5)), 1)
        self.assertEqual(correr(engine, 25, 50, track_id=9), [])  # caja casi igual: misma persona

    def test_al_identificarse_conserva_la_memoria_del_track(self):
        engine = ComplianceEngine([GLOVES])
        eventos = correr(engine, 0, 20, track_id=5)  # alerta como desconocida
        self.assertEqual(len(eventos), 1)
        # Se reconoce su rostro en el mismo track: la falta ya avisada no se repite.
        self.assertEqual(correr(engine, 20, 40, track_id=5, persona_id=1), [])


class TrackerYOverlayTest(unittest.TestCase):
    def test_track_buffer_en_segundos(self):
        from app.modules.ai_vision.detectors import track_buffer_frames, tracker_config
        self.assertEqual(track_buffer_frames(10, 4), 40)
        self.assertEqual(track_buffer_frames(10, 0.5), 30)  # nunca menos que el original
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {'SAFEVISION_TRACK_BUFFER_S': '20', 'SAFEVISION_TRACKER': 'bytetrack'}):
            path = tracker_config(3)
        with open(path, encoding='utf-8') as archivo:
            texto = archivo.read()
        self.assertIn('track_buffer: 60', texto)
        self.assertIn('tracker_type: bytetrack', texto)
        with mock.patch.dict(os.environ, {'SAFEVISION_TRACKER': 'botsort'}):
            with open(tracker_config(3), encoding='utf-8') as archivo:
                texto = archivo.read()
        self.assertIn('tracker_type: botsort', texto)
        self.assertIn('with_reid: True', texto)
        self.assertIn('track_buffer: 30', texto)
        with mock.patch.dict(os.environ):
            os.environ.pop('SAFEVISION_TRACKER', None)
            with open(tracker_config(3), encoding='utf-8') as archivo:
                self.assertIn('tracker_type: botsort', archivo.read())  # predeterminado desde el 2026-11-29

    def test_personas_con_su_propio_tamano_de_analisis(self):
        """Prueba del 2026-11-29: a 480 px se perdían las personas sentadas al fondo; la pose usa 640 y el EPP 480."""
        import numpy as np
        from app.modules.ai_vision.detectors import DetectorPipeline
        usados = {}

        class Pose:
            def track(self, frame, conf, imgsz):
                usados['personas'] = imgsz
                return []

        class Epp:
            def detect(self, frame, conf, imgsz):
                usados['epp'] = imgsz
                return []

        DetectorPipeline(Epp(), Pose(), 480, person_imgsz=640).analyze(np.zeros((360, 640, 3), np.uint8), 0.0, 0.25)
        self.assertEqual(usados, {'personas': 640, 'epp': 480})
        import os
        from unittest import mock
        from app.core import config
        self.assertEqual(config.personas_imgsz(), 640)
        with mock.patch.dict(os.environ, {'SAFEVISION_IMGSZ_PERSONAS': '810'}):
            self.assertEqual(config.personas_imgsz(), 800)  # múltiplo de 32

    def test_vista_reducida_y_analisis_completo(self):
        """2026-11-29: el análisis usa el cuadro completo y al navegador va una imagen reducida."""
        import os
        import numpy as np
        from unittest import mock
        from app.modules.ai_vision import video_files
        from app.modules.ai_vision.services import vista_reducida
        grande = np.zeros((1080, 1920, 3), np.uint8)
        self.assertEqual(vista_reducida(grande).shape[:2], (360, 640))
        pequena = np.zeros((360, 640, 3), np.uint8)
        self.assertIs(vista_reducida(pequena), pequena)  # ya es chica: sin copiar
        with mock.patch.dict(os.environ, {'SAFEVISION_VISTA_MAX_LADO': '0'}):
            self.assertIs(vista_reducida(grande), grande)  # 0 = sin reducir
        self.assertEqual(video_files.max_side(), 1280)  # los videos subidos se analizan a 1280

    def test_overlay_con_nombre_y_sin_identificar(self):
        from app.modules.reglas_lab.cumplimiento.identidad import Identidad
        from app.modules.reglas_lab.cumplimiento.overlay import build_overlay_message
        engine = ComplianceEngine([GLOVES])
        obs = FrameObservation(0.0, [p(5, A), p(6, B)], [], (640, 480))
        result = engine.update(obs, {5: 1})
        ids = {5: Identidad(5, EstadoIdentidad.IDENTIFICADO, 1, 'Ana', METODO_ROSTRO, 0.7),
               6: Identidad(6, EstadoIdentidad.DESCONOCIDO)}
        people = {x['track_id']: x for x in build_overlay_message(1, 1, 0.0, obs, result, [GLOVES], ids)['people']}
        self.assertEqual((people[5]['persona_name'], people[5]['identity']), ('Ana', 'IDENTIFICADO'))
        self.assertEqual((people[6]['persona_name'], people[6]['identity']), (None, 'DESCONOCIDO'))
        sin = build_overlay_message(1, 1, 0.0, obs, result, [GLOVES])['people'][0]
        self.assertIsNone(sin['identity'])  # práctica sin reconocimiento facial

    def test_avisos_filtrados_por_laboratorio(self):
        from app.modules.reglas_lab.cumplimiento.identidad import AvisoIdentidad
        from app.modules.reglas_lab.personas import avisos
        avisos.limpiar()
        avisos.publicar(1, 10, AvisoIdentidad(1, 'Ana', 'PERDIDO', 0.0))
        avisos.publicar(2, 20, AvisoIdentidad(2, 'Beto', 'PERDIDO', 0.0))
        self.assertEqual([a['nombre'] for a in avisos.recientes({1})], ['Ana'])
        self.assertEqual(len(avisos.recientes(None)), 2)
        self.assertIn('15 s', avisos.recientes({1})[0]['texto'])


if __name__ == '__main__':
    unittest.main()
