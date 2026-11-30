"""Reglas aplicadas en cada práctica (tabla lab_practice_rules) enlazadas con sus faltas, y catálogo de
reglas sin duplicados."""
import tests  # noqa: F401  Primero: BD y capturas temporales (nunca las reales), se ejecute como se ejecute.
import unittest
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.core import database
from app.core.security import create_access_token
from app.main import app
from app.modules.ai_vision.models import Camera
from app.modules.reglas_lab import models
from app.modules.reglas_lab.cumplimiento.motor import ViolationEvent
from app.modules.reglas_lab.incidencias.servicio import record_system_fault
from app.modules.reglas_lab.practicas import reglas_practica, sesiones
from tests.ayuda import encargado_con_laboratorio

LAB = '/modules/reglas_lab'


def headers(username, role):
    return {'Authorization': f"Bearer {create_access_token({'sub': username, 'role': role})}"}


def evento(equipment, track=1):
    return ViolationEvent(track, equipment, equipment, 'ALTO', 0.0, 0.0, (0, 0, 10, 10), 0.0, rule_code='X')


class ReglasDePracticaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert 'safevision-tests-' in database.SQLALCHEMY_DATABASE_URL
        cls.client = TestClient(app)
        cls.client.__enter__()
        with database.SessionLocal() as db:
            cam = Camera(name='Mesa RP', laboratory_type='QUIMICA', stream_url='rp-a')
            db.add(cam)
            db.commit()
            cls.cam = cam.id
            cls.lab = encargado_con_laboratorio(db, 'rp_q', 'QUIMICA', camera_ids=[cam.id])
            cls.otro = encargado_con_laboratorio(db, 'rp_f', 'FISICA')
        cls.q = headers('rp_q', 'ENCARGADO_QUIMICA')
        cls.f = headers('rp_f', 'ENCARGADO_FISICA')

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def _configurar(self, reglas):
        respuesta = self.client.put(f'{LAB}/workshops/{self.lab}/configuration', headers=self.q,
                                    json={'camera_ids': [self.cam], 'rules': reglas})
        self.assertEqual(respuesta.status_code, 200, respuesta.text)

    def test_la_practica_guarda_sus_reglas_y_cada_falta_apunta_a_la_que_incumplio(self):
        self._configurar([{'equipment_id': 'guantes', 'rule_code': 'RLQ-2.3', 'severity': 'ALTO'}])
        with database.SessionLocal() as db:
            sesion = sesiones.start_session(db, db.get(models.Workshop, self.lab), None)
            sesion_id = sesion.id
            primera = record_system_fault(db, self.cam, self.lab, evento('guantes'), None).id
        # Cambia la gravedad con la práctica en curso: la regla anterior se cierra y la falta nueva usa la nueva.
        self._configurar([{'equipment_id': 'guantes', 'rule_code': 'RLQ-2.3', 'severity': 'CRÍTICO'},
                          {'equipment_id': 'lentes', 'rule_code': 'RLQ-2.2', 'severity': 'ALTO'}])
        with database.SessionLocal() as db:
            segunda = record_system_fault(db, self.cam, self.lab, evento('guantes', track=2), None,
                                          group_seconds=0).id
            sesiones.end_session(db, self.lab, None)

        reglas = self.client.get(f'{LAB}/sessions/{sesion_id}/rules', headers=self.q).json()
        resumen = [(r['version'], r['equipment_id'], r['severity'], r['until'] is None, r['faults']) for r in reglas]
        self.assertEqual(resumen, [(1, 'guantes', 'ALTO', False, 1),
                                   (2, 'guantes', 'CRÍTICO', True, 1),
                                   (2, 'lentes', 'ALTO', True, 0)])
        with database.SessionLocal() as db:
            self.assertEqual(db.get(models.Incident, primera).practice_rule_id, reglas[0]['id'])
            self.assertEqual(db.get(models.Incident, segunda).practice_rule_id, reglas[1]['id'])
        # Otro laboratorio no ve la práctica.
        self.assertEqual(self.client.get(f'{LAB}/sessions/{sesion_id}/rules', headers=self.f).status_code, 404)

    def test_practicas_anteriores_se_completan_desde_la_copia_json(self):
        inicio = datetime.now(timezone.utc) - timedelta(hours=3)
        with database.SessionLocal() as db:
            sesion = models.PracticeSession(
                code='SES-ANTIGUA-1', workshop_id=self.lab, started_at=inicio, ended_at=inicio + timedelta(hours=1),
                end_reason='FINALIZADA', rules_snapshot=[{'since': inicio.isoformat(), 'rules': [
                    {'equipment_id': 'guantes', 'name': 'Guantes', 'rule_code': 'G-1', 'severity': 'MEDIO',
                     'manual_verification': False}]}])
            db.add(sesion)
            db.flush()
            incidente = models.Incident(code='INC-ANTIGUA-1', workshop_id=self.lab, camera_id=self.cam,
                                        equipment_id='guantes', title='t', description='d', severity='MEDIO',
                                        occurred_at=inicio + timedelta(minutes=5), session_id=sesion.id)
            db.add(incidente)
            db.flush()
            db.add(models.IncidentFault(incident_id=incidente.id, equipment_id='guantes', severity='MEDIO',
                                        detected_at=inicio + timedelta(minutes=5)))
            db.commit()
            reglas_practica.completar_reglas_de_practicas(db)
            reglas_practica.completar_reglas_de_practicas(db)  # una segunda vez no duplica
            filas = db.query(models.PracticeRule).filter_by(session_id=sesion.id).all()
            self.assertEqual([(f.rule_code, f.severity) for f in filas], [('G-1', 'MEDIO')])
            self.assertEqual(db.get(models.Incident, incidente.id).practice_rule_id, filas[0].id)

    def test_el_catalogo_no_admite_reglas_duplicadas(self):
        nueva = {'id': 'careta-rp', 'name': 'Careta facial', 'slot': 'cabeza', 'missing_code': 'ERR-CARETA',
                 'missing_description': 'Sin careta', 'impact': 'ALTO'}
        self.assertEqual(self.client.post(f'{LAB}/equipment', headers=self.q, json=nueva).status_code, 201)
        repetida = self.client.post(f'{LAB}/equipment', headers=self.f,
                                    json={**nueva, 'id': 'careta-2', 'name': '  CARETA  Facial', 'missing_code': 'OTRO'})
        self.assertEqual(repetida.status_code, 409)
        self.assertIn('Careta facial', repetida.json()['detail'])
        mismo_codigo = self.client.post(f'{LAB}/equipment', headers=self.f,
                                        json={**nueva, 'id': 'careta-3', 'name': 'Pantalla', 'missing_code': 'err-careta'})
        self.assertEqual(mismo_codigo.status_code, 409)
        # El catálogo es común a todas las pruebas: sin esta limpieza, la lectura del protocolo de Física
        # (test_protocolo_pdf) asignaría la careta a esta regla si corre después.
        with database.SessionLocal() as db:
            db.query(models.SafetyEquipment).filter_by(id='careta-rp').delete()
            db.commit()


if __name__ == '__main__':
    unittest.main()
