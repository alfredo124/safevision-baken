"""Personas por laboratorio, participantes de cada práctica, verificación manual y catálogo editable."""
import tests  # noqa: F401  Primero: BD y capturas temporales (nunca las reales), se ejecute como se ejecute.
import unittest

from fastapi.testclient import TestClient

from app.core import database
from app.core.security import create_access_token
from app.main import app
from app.modules.ai_vision.models import Camera
from app.modules.reglas_lab import models
from app.modules.reglas_lab.practicas import participantes, sesiones
from tests.ayuda import encargado_con_laboratorio

LAB = '/modules/reglas_lab'


def headers(username, role):
    return {'Authorization': f"Bearer {create_access_token({'sub': username, 'role': role})}"}


class ParticipantesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert 'safevision-tests-' in database.SQLALCHEMY_DATABASE_URL
        cls.client = TestClient(app)
        cls.client.__enter__()
        from tools.create_admin import create_admin
        create_admin('admin_part', 'admin-pass', 'Admin Part')
        with database.SessionLocal() as db:
            cam = Camera(name='Mesa Part', laboratory_type='QUIMICA', stream_url='part-a')
            db.add(cam)
            db.commit()
            cls.cam = cam.id
            cls.lab_a = encargado_con_laboratorio(db, 'part_a', 'QUIMICA', camera_ids=[cam.id])
            cls.lab_b = encargado_con_laboratorio(db, 'part_b', 'QUIMICA')
        cls.a = headers('part_a', 'ENCARGADO_QUIMICA')
        cls.b = headers('part_b', 'ENCARGADO_QUIMICA')
        cls.admin = headers('admin_part', 'ADMINISTRADOR')
        crear = lambda nombre, codigo: cls.client.post(f'{LAB}/personas', headers=cls.a, json={
            'nombres': nombre, 'codigo': codigo, 'tipo': 'ESTUDIANTE', 'consentimiento': True, 'is_active': True}).json()['id']
        cls.ana, cls.luis = crear('Ana Part', 'P-001'), crear('Luis Part', 'P-002')

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def test_una_persona_se_registra_una_vez_y_se_agrega_a_otro_laboratorio(self):
        self.assertEqual(self.client.get(f'{LAB}/personas', headers=self.b).json(), [])
        encontradas = self.client.get(f'{LAB}/personas/buscar?q=ana part', headers=self.b).json()
        self.assertEqual([p['id'] for p in encontradas], [self.ana])
        self.assertEqual(self.client.post(f'{LAB}/personas/{self.ana}/laboratorios/{self.lab_b}', headers=self.b).status_code, 200)
        lista = self.client.get(f'{LAB}/personas', headers=self.b).json()
        self.assertEqual([p['nombres'] for p in lista], ['Ana Part'])
        self.assertEqual({l['id'] for l in lista[0]['laboratorios']}, {self.lab_a, self.lab_b})
        # No se agrega a un laboratorio ajeno ni se quita del laboratorio donde se registró.
        self.assertEqual(self.client.post(f'{LAB}/personas/{self.luis}/laboratorios/{self.lab_a}', headers=self.b).status_code, 403)
        self.assertEqual(self.client.delete(f'{LAB}/personas/{self.ana}/laboratorios/{self.lab_a}', headers=self.a).status_code, 409)

    def test_participantes_de_la_practica_y_verificacion_manual(self):
        # Casco: la cámara no lo detecta (lo revisa el encargado).
        self.client.put(f'{LAB}/workshops/{self.lab_a}/configuration', headers=self.a, json={
            'camera_ids': [self.cam], 'rules': [{'equipment_id': 'casco', 'rule_code': None, 'severity': None}]})
        inicio = self.client.post(f'{LAB}/workshops/{self.lab_a}/monitoring/start', headers=self.a,
                                  json={'persona_ids': [self.ana]})
        self.assertEqual(inicio.status_code, 200, inicio.text)
        sesion = inicio.json()['session']['id']
        self.assertEqual(inicio.json()['session']['participantes'], 1)
        with database.SessionLocal() as db:
            self.assertEqual(participantes.candidatos_identidad(db, self.lab_a), {self.ana})  # solo los listados

        # Llega Luis tarde; alguien que no es del laboratorio no se puede listar.
        lista = self.client.post(f'{LAB}/sessions/{sesion}/participantes', headers=self.a, json={'persona_ids': [self.luis]}).json()
        self.assertEqual([(p['nombres'], p['al_iniciar']) for p in lista], [('Ana Part', True), ('Luis Part', False)])
        with database.SessionLocal() as db:
            ajena = models.Persona(nombres='Ajena Part', tipo='ESTUDIANTE', workshop_id=self.lab_b, consentimiento=True)
            db.add(ajena)
            db.commit()
            ajena_id = ajena.id
        self.assertEqual(self.client.post(f'{LAB}/sessions/{sesion}/participantes', headers=self.a,
                                          json={'persona_ids': [ajena_id]}).status_code, 400)

        # Verificación manual: todos cumplen, y luego Luis no cumple -> incidencia confirmada enlazada.
        verificar = lambda datos: self.client.post(f'{LAB}/sessions/{sesion}/verificaciones', headers=self.a,
                                                   json={'equipment_id': 'casco', **datos})
        self.assertEqual(verificar({'cumple': True}).status_code, 201)
        self.assertEqual(verificar({'cumple': False}).status_code, 400)  # falta indicar quién
        falta = verificar({'cumple': False, 'persona_id': self.luis, 'observacion': 'Sin casco en la grúa'})
        self.assertEqual(falta.status_code, 201, falta.text)
        with database.SessionLocal() as db:
            incidente = db.query(models.Incident).filter_by(code=falta.json()['incident_code']).one()
            self.assertEqual((incidente.status, incidente.persona_nombre, incidente.session_id),
                             ('CONFIRMADA', 'Luis Part', sesion))
            regla = db.get(models.PracticeRule, incidente.practice_rule_id)
            self.assertEqual(regla.equipment_id, 'casco')
        revisadas = self.client.get(f'{LAB}/sessions/{sesion}/verificaciones', headers=self.a).json()
        self.assertEqual([v['cumple'] for v in revisadas[0]['verificaciones']], [True, False])
        # Luis tiene una alerta: ya no se puede quitar de la práctica.
        self.assertEqual(self.client.delete(f'{LAB}/sessions/{sesion}/participantes/{self.luis}', headers=self.a).status_code, 409)
        self.client.post(f'{LAB}/workshops/{self.lab_a}/monitoring/stop', headers=self.a)
        self.assertEqual(verificar({'cumple': True}).status_code, 409)  # práctica terminada
        participantes_finales = self.client.get(f'{LAB}/sessions/{sesion}/participantes', headers=self.a).json()
        self.assertEqual({p['nombres']: p['alertas'] for p in participantes_finales}, {'Ana Part': 0, 'Luis Part': 1})

    def test_catalogo_editable_solo_por_el_administrador(self):
        self.assertEqual(self.client.patch(f'{LAB}/equipment/botas', headers=self.a, json={'impact': 'ALTO'}).status_code, 403)
        editada = self.client.patch(f'{LAB}/equipment/botas', headers=self.admin,
                                    json={'missing_description': 'Ingresar sin botas de seguridad'})
        self.assertEqual(editada.status_code, 200, editada.text)
        self.assertEqual(self.client.patch(f'{LAB}/equipment/botas', headers=self.admin,
                                           json={'name': 'casco de seguridad'}).status_code, 409)  # repetida
        # En uso en un laboratorio: no se desactiva.
        self.client.put(f'{LAB}/workshops/{self.lab_b}/configuration', headers=self.b, json={
            'camera_ids': [], 'rules': [{'equipment_id': 'arnes', 'rule_code': 'ERR-EPP-04', 'severity': None}]})
        en_uso = self.client.patch(f'{LAB}/equipment/arnes', headers=self.admin, json={'is_active': False})
        self.assertEqual(en_uso.status_code, 409)
        self.assertIn('Laboratorio de part_b', en_uso.json()['detail'])
        # El código igual al del catálogo se guarda vacío: sigue al catálogo si este se corrige.
        with database.SessionLocal() as db:
            regla = db.query(models.WorkshopEquipmentRule).filter_by(workshop_id=self.lab_b, equipment_id='arnes').one()
            self.assertIsNone(regla.rule_code)
            self.assertIsNotNone(sesiones)


if __name__ == '__main__':
    unittest.main()
