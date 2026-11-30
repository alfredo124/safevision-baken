"""Las fechas se guardan en UTC, pero los códigos de práctica y reporte (SES-, RPT-) llevan la fecha local: en
Perú (UTC-5) las 20:00 del 29 ya son el 30 en UTC (revisado el 2026-11-29). Las incidencias usan desde entonces
un número correlativo (INC-00123), sin fecha."""
import tests  # noqa: F401  Primero: BD y capturas temporales (nunca las reales), se ejecute como se ejecute.
import unittest
from app.modules.reglas_lab.incidencias.servicio import codigo_incidencia


class FechasLocalesTest(unittest.TestCase):
    def test_codigo_de_alerta_correlativo(self):
        self.assertEqual(codigo_incidencia(123), 'INC-00123')
        self.assertEqual(codigo_incidencia(123456), 'INC-123456')


if __name__ == '__main__':
    unittest.main()
