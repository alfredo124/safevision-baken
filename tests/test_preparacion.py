"""Preparación del análisis al arrancar: se hace una sola vez aunque se pida desde dos lugares a la vez."""
import tests  # noqa: F401  Primero: BD temporal (nunca la real).
import threading
import time
import unittest
from unittest import mock

from app.modules.ai_vision import performance, rostros
from app.modules.ai_vision.services import VideoStreamProcessor


class DetectorFalso:
    def __init__(self):
        self.copias = []

    def ensure_copies(self, k):
        self.copias.append(k)


class PreparacionTest(unittest.TestCase):
    def test_se_prepara_una_vez_aunque_se_pida_a_la_vez(self):
        procesador = VideoStreamProcessor()
        procesador._equipment_detector = DetectorFalso()
        mediciones = []

        def plan(_fabrica, prepare=None):
            time.sleep(0.2)  # la medición tarda: la segunda llamada llega mientras tanto
            mediciones.append('plan')
            return {'analysis_slots': 2}

        with mock.patch.object(procesador, '_crear_pipeline', return_value=object()), \
                mock.patch.object(performance, 'measure', side_effect=lambda _p: mediciones.append('medir')), \
                mock.patch.object(performance, 'plan_analysis', side_effect=plan), \
                mock.patch.object(rostros.servicio_rostros, 'disponible', return_value=True):
            self.assertFalse(procesador.estado_preparacion()['listo'])
            hilos = [threading.Thread(target=procesador.preparar) for _ in range(2)]
            for hilo in hilos:
                hilo.start()
            for hilo in hilos:
                hilo.join(5)
            procesador._new_pipeline()  # ya preparado: no vuelve a medir

        self.assertEqual(mediciones, ['medir', 'plan'])
        estado = procesador.estado_preparacion()
        self.assertTrue(estado['listo'])
        self.assertIsNone(estado['etapa'])
        self.assertEqual(procesador.turns.slots, 2)

    def test_un_error_se_informa_y_se_reintenta_despues(self):
        procesador = VideoStreamProcessor()
        procesador._equipment_detector = DetectorFalso()
        with mock.patch.object(procesador, '_crear_pipeline', side_effect=RuntimeError('sin modelo')):
            with self.assertRaises(RuntimeError):
                procesador.preparar()
        estado = procesador.estado_preparacion()
        self.assertFalse(estado['listo'])
        self.assertIn('sin modelo', estado['error'])


if __name__ == '__main__':
    unittest.main()
