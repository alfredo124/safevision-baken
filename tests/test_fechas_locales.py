"""Las fechas se guardan en UTC, pero los códigos (INC-, SES-, RPT-) llevan la fecha local: en Perú (UTC-5) una
alerta de las 20:00 del 29 ya es del 30 en UTC, y el código decía 30 (revisado el 2026-11-29)."""
import tests  # noqa: F401  Primero: BD y capturas temporales (nunca las reales), se ejecute como se ejecute.
import unittest
from datetime import datetime, timezone

from app.modules.reglas_lab.incidencias.servicio import new_incident_code


class FechasLocalesTest(unittest.TestCase):
    def test_codigo_de_alerta_con_la_fecha_local(self):
        momento = datetime(2026, 11, 30, 1, 0, tzinfo=timezone.utc)  # 29/11 20:00 en Perú
        codigo = new_incident_code(momento)
        self.assertTrue(codigo.startswith(f'INC-{momento.astimezone():%Y%m%d}-'), codigo)
        if momento.astimezone().utcoffset().total_seconds() == -5 * 3600:  # en un equipo con hora de Perú
            self.assertTrue(codigo.startswith('INC-20261129-'), codigo)


if __name__ == '__main__':
    unittest.main()
