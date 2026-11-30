"""Fase 3 del reconocimiento facial: asignar o corregir a mano la persona de una alerta, filtrar el historial
por persona y "Faltas por persona" en el reporte SST sin romper la verificación de reportes ya emitidos."""
import tests  # noqa: F401  Primero: BD y capturas temporales (nunca las reales), se ejecute como se ejecute.
import unittest
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.core import database
from app.core.security import create_access_token
from app.main import app
from app.modules.ai_vision.models import Camera
from app.modules.reglas_lab import models
from tests.ayuda import encargado_con_laboratorio

LAB = '/modules/reglas_lab'
DIA = datetime(2026, 4, 20, 15, 0, tzinfo=timezone.utc)


def headers(username, role):
    return {'Authorization': f"Bearer {create_access_token({'sub': username, 'role': role})}"}


def periodo(**extra):
    return {'start': (DIA - timedelta(days=1)).isoformat(), 'end': (DIA + timedelta(days=1)).isoformat(), **extra}


class PersonaEnIncidenciasTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert 'safevision-tests-' in database.SQLALCHEMY_DATABASE_URL
        cls.client = TestClient(app)
        cls.client.__enter__()
        from tools.create_admin import create_admin
        create_admin('admin_fase3', 'admin-pass', 'Admin Fase3')
        with database.SessionLocal() as db:
            cam_a = Camera(name='Mesa F3 A', laboratory_type='QUIMICA', stream_url='f3-a')
            cam_b = Camera(name='Mesa F3 B', laboratory_type='FISICA', stream_url='f3-b')
            db.add_all([cam_a, cam_b])
            db.commit()
            cls.lab_a = encargado_con_laboratorio(db, 'f3_a', 'QUIMICA', camera_ids=[cam_a.id])
            cls.lab_b = encargado_con_laboratorio(db, 'f3_b', 'FISICA', camera_ids=[cam_b.id])
            robin = models.Persona(nombres='Robin F3', workshop_id=cls.lab_a, consentimiento=True)
            daniel = models.Persona(nombres='Daniel F3', workshop_id=cls.lab_a, consentimiento=True)
            ajena = models.Persona(nombres='Ajena F3', workshop_id=cls.lab_b, consentimiento=True)
            db.add_all([robin, daniel, ajena])
            db.flush()
            cls.robin, cls.daniel, cls.ajena = robin.id, daniel.id, ajena.id

            def alerta(code, status, minutos, persona=None, metodo=None, severidad='ALTO'):
                incident = models.Incident(
                    code=code, workshop_id=cls.lab_a, camera_id=cam_a.id, title='Falta EPP', description='x',
                    severity=severidad, status=status, occurred_at=DIA + timedelta(minutes=minutos),
                    persona_id=persona.id if persona else None, persona_nombre=persona.nombres if persona else None,
                    identidad_metodo=metodo,
                )
                db.add(incident)
                db.flush()
                db.add(models.IncidentFault(incident_id=incident.id, equipment_id='guantes', severity=severidad))
                return incident.id

            cls.inc_robin = alerta('F3-1', 'CONFIRMADA', 0, robin, 'rostro')
            cls.inc_robin2 = alerta('F3-2', 'PENDIENTE', 5, robin, 'rostro', 'CRÍTICO')
            cls.inc_mal = alerta('F3-3', 'PENDIENTE', 10, daniel, 'posicion')  # el sistema se equivocó
            cls.inc_sin = alerta('F3-4', 'DESCARTADA', 15)
            db.commit()
        cls.admin = headers('admin_fase3', 'ADMINISTRADOR')
        cls.a = headers('f3_a', 'ENCARGADO_QUIMICA')
        cls.b = headers('f3_b', 'ENCARGADO_FISICA')

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def _asignar(self, incident_id, persona_id, who=None):
        return self.client.put(f'{LAB}/incidents/{incident_id}/persona', json={'persona_id': persona_id},
                               headers=who or self.a)

    def _incidencias(self, **params):
        response = self.client.get(f'{LAB}/incidents', params=periodo(**params), headers=self.a)
        self.assertEqual(response.status_code, 200, response.text)
        return {row['code'] for row in response.json()}

    def _reporte(self):
        response = self.client.get(f'{LAB}/report', params=periodo(workshop_id=self.lab_a), headers=self.admin)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_corregir_la_persona_queda_manual_y_en_la_bitacora(self):
        with database.SessionLocal() as db:
            incident_id = db.query(models.Incident.id).filter_by(code='F3-3').scalar()
        respuesta = self._asignar(incident_id, self.robin)
        self.assertEqual(respuesta.status_code, 200, respuesta.text)
        datos = respuesta.json()
        self.assertEqual((datos['persona_id'], datos['persona_nombre'], datos['identidad_metodo']),
                         (self.robin, 'Robin F3', 'manual'))
        self.assertIsNone(datos['similitud'])
        fila = self.client.get('/modules/auth_db/activity', params={'module': 'incidencias'},
                               headers=self.admin).json()[0]
        self.assertEqual(fila['action'], 'ASIGNAR_PERSONA')
        self.assertIn('Daniel F3 (por posición) -> Robin F3', fila['description'])

        # Quitar el nombre: vuelve a "sin identificar".
        datos = self._asignar(incident_id, None).json()
        self.assertEqual((datos['persona_id'], datos['persona_nombre'], datos['identidad_metodo']), (None, None, None))
        # Deja la alerta como estaba para las demás pruebas.
        with database.SessionLocal() as db:
            incident = db.get(models.Incident, incident_id)
            incident.persona_id, incident.persona_nombre, incident.identidad_metodo = self.daniel, 'Daniel F3', 'posicion'
            db.commit()

    def test_solo_personas_y_alertas_visibles_para_el_encargado(self):
        # Persona de otro laboratorio: no se puede asignar.
        self.assertEqual(self._asignar(self.inc_sin, self.ajena).status_code, 404)
        self.assertEqual(self._asignar(self.inc_sin, 999999).status_code, 404)
        # Encargado de otro laboratorio: no puede tocar esta alerta.
        self.assertEqual(self._asignar(self.inc_sin, self.ajena, who=self.b).status_code, 403)

    def test_filtrar_historial_por_persona(self):
        self.assertEqual(self._incidencias(persona_id=self.robin), {'F3-1', 'F3-2'})
        self.assertEqual(self._incidencias(sin_identificar=True), {'F3-4'})
        self.assertEqual(self._incidencias(), {'F3-1', 'F3-2', 'F3-3', 'F3-4'})

    def test_reporte_con_faltas_por_persona(self):
        data = self._reporte()
        personas = {row['name']: row for row in data['personas']}
        robin = personas['Robin F3']
        self.assertEqual((robin['alerts'], robin['confirmed'], robin['pending'], robin['faults']), (2, 1, 1, 2))
        self.assertEqual(robin['faults_by_severity'], {'CRÍTICO': 1, 'ALTO': 1, 'MEDIO': 0})
        self.assertEqual(data['personas'][0]['name'], 'Robin F3')  # más confirmadas primero
        self.assertEqual(data['personas'][-1]['name'], 'Sin identificar')  # siempre al final
        fila = next(row for row in data['incidents'] if row['code'] == 'F3-3')
        self.assertEqual((fila['persona_nombre'], fila['identidad_metodo']), ('Daniel F3', 'posicion'))
        self.assertEqual(data["fingerprint_version"], 3)

    def test_reportes_emitidos_antes_siguen_verificando(self):
        """Un reporte emitido antes de existir las personas (huella versión 1) se verifica sin ellas: agregar
        la sección no lo hace "fallar". Uno nuevo (versión 2) sí detecta que se cambió la persona."""
        datos = {**periodo(), 'workshop_id': self.lab_a, 'responsible': 'Comité SST'}
        nuevo = self.client.post(f'{LAB}/reports', json=datos, headers=self.a).json()
        antiguo = self.client.post(f'{LAB}/reports', json=datos, headers=self.a).json()
        with database.SessionLocal() as db:
            fila = db.query(models.IssuedReport).filter_by(code=antiguo['report_id']).one()
            fila.fingerprint, fila.fingerprint_version = antiguo['fingerprints_by_version']['1'], None
            db.commit()

        def coincide(codigo):
            return self.client.get(f'{LAB}/reports/{codigo}/verify', headers=self.a).json()['matches']

        self.assertTrue(coincide(nuevo['report_id']))
        self.assertTrue(coincide(antiguo['report_id']))

        with database.SessionLocal() as db:
            incident_id = db.query(models.Incident.id).filter_by(code='F3-4').scalar()
        self._asignar(incident_id, self.daniel)
        try:
            self.assertFalse(coincide(nuevo['report_id']), 'La persona es parte del reporte nuevo')
            self.assertTrue(coincide(antiguo['report_id']), 'El antiguo no mostraba personas')
        finally:
            self._asignar(incident_id, None)


if __name__ == '__main__':
    unittest.main()
