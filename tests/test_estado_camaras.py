"""Cámaras apagadas, desconectadas y editables (2026-11-29): apagar no elimina, se puede volver a encender y
los parámetros se cambian sin recrear la cámara. SQLite temporal, sin YOLO."""
import tests  # noqa: F401  Primero: BD y capturas temporales (nunca las reales), se ejecute como se ejecute.
import unittest
from unittest import mock
from uuid import uuid4

from fastapi.testclient import TestClient

from app.core import database
from app.core.security import create_access_token
from app.main import app
from app.modules.ai_vision.models import Camera
from app.modules.reglas_lab import models
from app.modules.reglas_lab.practicas import monitoreo
from tools.create_admin import create_admin

BASE = '/modules/ai_vision/cameras'


def headers(username, role):
    return {'Authorization': f"Bearer {create_access_token({'sub': username, 'role': role})}"}


class EstadoCamarasTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert 'safevision-tests-' in database.SQLALCHEMY_DATABASE_URL
        cls.client = TestClient(app)
        cls.client.__enter__()
        create_admin('admin_estado_cam', 'admin-pass', 'Admin Estado')
        cls.admin = headers('admin_estado_cam', 'ADMINISTRADOR')
        with database.SessionLocal() as db:
            from tests.ayuda import encargado_con_laboratorio
            cls.taller = encargado_con_laboratorio(db, 'estado_cam_enc', 'QUIMICA')
        cls.encargado = headers('estado_cam_enc', 'ENCARGADO_QUIMICA')

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def _camara(self, url=None, en_taller=True):
        with database.SessionLocal() as db:
            camera = Camera(name=f'Mesa {uuid4().hex[:4]}', laboratory_type='QUIMICA',
                            stream_url=url or f'rtsp://10.0.0.{uuid4().int % 200}/stream')
            db.add(camera)
            db.flush()
            if en_taller:
                db.add(models.WorkshopCamera(workshop_id=self.taller, camera_id=camera.id))
            db.commit()
            return camera.id

    def _listado(self):
        response = self.client.get(BASE, headers=self.admin)
        self.assertEqual(response.status_code, 200, response.text)
        return {item['id']: item for item in response.json()}

    def test_apagar_no_elimina_y_se_puede_encender(self):
        camera_id = self._camara()
        response = self.client.post(f'{BASE}/{camera_id}/apagar', headers=self.encargado)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((response.json()['enabled'], response.json()['estado']), (False, 'apagada'))
        listado = self._listado()
        self.assertIn(camera_id, listado)  # sigue en la lista, apagada
        self.assertEqual(listado[camera_id]['estado'], 'apagada')
        # Apagada no se abre: ni miniatura ni video.
        self.assertEqual(self.client.get(f'/modules/ai_vision/snapshot/{camera_id}', headers=self.admin).status_code, 409)
        response = self.client.post(f'{BASE}/{camera_id}/encender', headers=self.encargado)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()['enabled'])
        self.assertNotEqual(response.json()['estado'], 'apagada')

    def test_la_practica_no_analiza_una_camara_apagada_y_lo_avisa(self):
        camera_id = self._camara()
        self.client.post(f'{BASE}/{camera_id}/apagar', headers=self.admin)
        with database.SessionLocal() as db:
            self.assertNotIn(camera_id, {c.id for c in monitoreo.workshop_cameras(db, self.taller)})
            procesador = mock.Mock()
            procesador.start_monitoring.return_value = True
            resultados = monitoreo.start_workshop(db, self.taller, procesador)
            monitoreo.stop_workshop(db, self.taller, procesador)
        aviso = [r for r in resultados if r['camera_id'] == camera_id]
        self.assertEqual(len(aviso), 1)
        self.assertTrue(aviso[0].get('apagada'))
        self.assertIn('apagada', aviso[0]['detail'])
        self.assertNotIn(camera_id, [c.args[0] for c in procesador.start_monitoring.call_args_list])

    def test_editar_parametros(self):
        camera_id = self._camara()
        response = self.client.patch(f'{BASE}/{camera_id}', headers=self.encargado, json={
            'name': 'Mesa del fondo', 'confidence_threshold': 0.4, 'processing_fps': 5, 'overlay_enabled': False,
            'stream_url': 'rtsp://10.0.0.99/otra', 'username': 'cam', 'password': 'secreta'})
        self.assertEqual(response.status_code, 200, response.text)
        datos = response.json()
        self.assertEqual((datos['name'], datos['confidence_threshold'], datos['processing_fps'], datos['overlay_enabled']),
                         ('Mesa del fondo', 0.4, 5, False))
        self.assertTrue(datos['has_credentials'])
        self.assertNotIn('password', datos)  # la clave nunca vuelve al navegador
        # Clave vacía: se mantiene la anterior.
        self.client.patch(f'{BASE}/{camera_id}', headers=self.encargado, json={'password': ''})
        with database.SessionLocal() as db:
            self.assertEqual(db.get(Camera, camera_id).password, 'secreta')

    def test_validaciones_al_editar(self):
        video = self._camara(url='C:/no/existe/video.mp4')
        response = self.client.patch(f'{BASE}/{video}', headers=self.admin, json={'stream_url': 'rtsp://x/y'})
        self.assertEqual(response.status_code, 400)  # la fuente de un video no se cambia escribiendo una URL
        self.assertEqual(self._listado()[video]['estado'], 'desconectada')  # el archivo no existe
        camara = self._camara()
        response = self.client.patch(f'{BASE}/{camara}', headers=self.encargado, json={'laboratory_type': 'FISICA'})
        self.assertEqual(response.status_code, 403)  # solo el administrador cambia el área
        response = self.client.patch(f'{BASE}/{camara}', headers=self.admin, json={'confidence_threshold': 2})
        self.assertEqual(response.status_code, 422)

    def test_queda_en_la_bitacora(self):
        from app.modules.auth_db.models import ActivityLog
        camera_id = self._camara()
        self.client.post(f'{BASE}/{camera_id}/apagar', headers=self.admin)
        self.client.patch(f'{BASE}/{camera_id}', headers=self.admin, json={'processing_fps': 3})
        with database.SessionLocal() as db:
            acciones = [row.action for row in db.query(ActivityLog).order_by(ActivityLog.id.desc()).limit(5)]
        self.assertIn('APAGAR_CAMARA', acciones)
        self.assertIn('EDITAR_CAMARA', acciones)


if __name__ == '__main__':
    unittest.main()
