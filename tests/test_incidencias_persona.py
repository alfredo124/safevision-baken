"""Fase 3: la alerta guarda qué persona cometió la falta y agrupa por persona identificada."""
import tests  # noqa: F401  Primero: BD y capturas temporales (nunca las reales).
import tempfile
import unittest

from fastapi.testclient import TestClient

from app.core import database
from app.core.security import create_access_token
from app.main import app
from app.modules.ai_vision.models import Camera
from app.modules.reglas_lab import models
from app.modules.reglas_lab.cumplimiento.motor import ViolationEvent
from app.modules.reglas_lab.incidencias.servicio import record_system_fault

BOX = (100.0, 100.0, 200.0, 400.0)
FAR = (400.0, 100.0, 500.0, 400.0)


def event(equipment_id, track_id=1, box=BOX, persona_id=None, nombre=None, metodo=None, similitud=None):
    return ViolationEvent(track_id, equipment_id, equipment_id, 'ALTO', 10.0, 2.0, box, 0.0, rule_code='R',
                          persona_id=persona_id, persona_nombre=nombre, identidad_metodo=metodo, similitud=similitud)


class IncidenciaPersonaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert 'safevision-tests-' in database.SQLALCHEMY_DATABASE_URL
        cls.client = TestClient(app)
        cls.client.__enter__()
        from tools.create_admin import create_admin
        create_admin('admin_inc_persona', 'admin-pass', 'Admin')
        cls.admin = {'Authorization': f"Bearer {create_access_token({'sub': 'admin_inc_persona', 'role': 'ADMINISTRADOR'})}"}

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def setUp(self):
        with database.SessionLocal() as db:
            camera = Camera(name='Cam persona', laboratory_type='QUIMICA', stream_url=tempfile.mktemp())
            workshop = models.Workshop(name=f'Química persona {tempfile.mktemp()[-6:]}', laboratory_type='QUIMICA')
            db.add_all([camera, workshop])
            db.commit()
            self.camera_id, self.workshop_id = camera.id, workshop.id

    def _record(self, ev):
        with database.SessionLocal() as db:
            return record_system_fault(db, self.camera_id, self.workshop_id, ev, (640, 480)).id

    def test_guarda_persona_metodo_y_similitud(self):
        incident_id = self._record(event('guantes', persona_id=7, nombre='Ana', metodo='rostro', similitud=0.71234))
        respuesta = self.client.get(f'/modules/reglas_lab/incidents?workshop_id={self.workshop_id}', headers=self.admin)
        self.assertEqual(respuesta.status_code, 200, respuesta.text)
        datos = next(item for item in respuesta.json() if item['id'] == incident_id)
        self.assertEqual((datos['persona_id'], datos['persona_nombre'], datos['identidad_metodo'], datos['similitud']),
                         (7, 'Ana', 'rostro', 0.712))

    def test_misma_persona_con_otro_track_y_lugar_se_agrupa(self):
        primera = self._record(event('guantes', track_id=1, box=BOX, persona_id=7, nombre='Ana', metodo='rostro'))
        segunda = self._record(event('lentes', track_id=9, box=FAR, persona_id=7, nombre='Ana', metodo='posicion'))
        self.assertEqual(primera, segunda)

    def test_dos_personas_en_la_misma_caja_no_se_agrupan(self):
        primera = self._record(event('guantes', track_id=1, persona_id=7, nombre='Ana'))
        segunda = self._record(event('lentes', track_id=2, persona_id=8, nombre='Beto'))
        self.assertNotEqual(primera, segunda)

    def test_sin_identificar_sigue_por_track_y_caja(self):
        primera = self._record(event('guantes', track_id=1))
        self.assertEqual(primera, self._record(event('lentes', track_id=1, box=FAR)))
        with database.SessionLocal() as db:
            self.assertIsNone(db.get(models.Incident, primera).persona_id)

    def test_se_completa_la_persona_si_se_reconoce_despues(self):
        primera = self._record(event('guantes', track_id=1))
        segunda = self._record(event('lentes', track_id=1, persona_id=7, nombre='Ana', metodo='rostro', similitud=0.6))
        self.assertEqual(primera, segunda)
        with database.SessionLocal() as db:
            self.assertEqual(db.get(models.Incident, primera).persona_nombre, 'Ana')


if __name__ == '__main__':
    unittest.main()
