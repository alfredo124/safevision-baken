"""Notificaciones por Telegram. Ninguna prueba llama a Telegram: se simulan las llamadas HTTP."""
import tests  # noqa: F401  Primero: BD y capturas temporales (nunca las reales), se ejecute como se ejecute.
import io
import json
import os
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from unittest import mock

from fastapi.testclient import TestClient

from app.core import config, database
from app.modules.reglas_lab import notificaciones
from app.modules.reglas_lab.notificaciones import envios, telegram
from app.core.security import create_access_token
from app.main import app
from app.modules.ai_vision.models import Camera
from app.modules.auth_db.models import ActivityLog
from app.modules.reglas_lab import models
from app.modules.reglas_lab.cumplimiento.motor import ViolationEvent
from app.modules.reglas_lab.incidencias.servicio import record_system_fault
from tests.ayuda import encargado_con_laboratorio

LAB = '/modules/reglas_lab'
ACTIVO = {'TELEGRAM_ACTIVO': 'true', 'TELEGRAM_BOT_TOKEN': '123:ABC', 'TELEGRAM_CHAT_ADMIN': '999'}


def headers(username, role):
    return {'Authorization': f"Bearer {create_access_token({'sub': username, 'role': role})}"}


def evento(equipo, track, x=0):
    return ViolationEvent(track, equipo, equipo, 'ALTO', 0.0, 0.0, (x, 0, x + 10, 10), 0.0, rule_code='R')


class Enviados:
    """Sustituye a la llamada HTTP: guarda lo que se habría enviado."""

    def __init__(self, respuestas=None):
        self.llamadas = []
        self.respuestas = list(respuestas or [])

    def __call__(self, token, chat_id, texto):
        self.llamadas.append((token, chat_id, texto))
        return self.respuestas.pop(0) if self.respuestas else (True, None)


class ConfiguracionTest(unittest.TestCase):
    def test_lee_el_env_sin_pisar_lo_definido(self):
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = os.path.join(carpeta, '.env')
            with open(ruta, 'w', encoding='utf-8') as archivo:
                archivo.write('# comentario\nTG_PRUEBA_A="con comillas"\nexport TG_PRUEBA_B=valor # nota\n'
                              'TG_PRUEBA_C=del env\nlinea sin igual\n')
            with mock.patch.dict(os.environ, {'TG_PRUEBA_C': 'del sistema'}):
                self.assertEqual(config.cargar_env(ruta), 2)
                self.assertEqual(os.environ['TG_PRUEBA_A'], 'con comillas')
                self.assertEqual(os.environ['TG_PRUEBA_B'], 'valor')
                self.assertEqual(os.environ['TG_PRUEBA_C'], 'del sistema')
            for nombre in ('TG_PRUEBA_A', 'TG_PRUEBA_B'):
                os.environ.pop(nombre, None)

    def test_apagado_o_sin_token_no_envia_nada(self):
        enviados = Enviados()
        with mock.patch.object(telegram.cliente, '_post', enviados):
            with mock.patch.dict(os.environ, {'TELEGRAM_ACTIVO': 'false', 'TELEGRAM_BOT_TOKEN': '1:A'}):
                self.assertFalse(notificaciones.enviar_telegram('123', 'hola'))
            with mock.patch.dict(os.environ, {'TELEGRAM_ACTIVO': 'true', 'TELEGRAM_BOT_TOKEN': ''}):
                self.assertFalse(config.telegram_activo())
                self.assertFalse(notificaciones.enviar_telegram('123', 'hola'))
        self.assertEqual(enviados.llamadas, [])


class EnvioHttpTest(unittest.TestCase):
    """_post con urlopen simulado: URL, timeout de 5 s y errores legibles, sin excepciones."""

    def test_envio_correcto(self):
        respuesta = mock.MagicMock()
        respuesta.__enter__.return_value.read.return_value = json.dumps({'ok': True}).encode()
        with mock.patch('urllib.request.urlopen', return_value=respuesta) as urlopen:
            self.assertEqual(telegram.cliente._post('123:ABC', '-100', 'hola'), (True, None))
        pedido, = urlopen.call_args.args
        self.assertEqual(pedido.full_url, 'https://api.telegram.org/bot123:ABC/sendMessage')
        self.assertIn(b'chat_id=-100', pedido.data)
        self.assertEqual(urlopen.call_args.kwargs['timeout'], 5)

    def test_errores_sin_excepciones(self):
        error = urllib.error.HTTPError('u', 400, 'Bad Request', {},
                                       io.BytesIO(json.dumps({'description': 'Bad Request: chat not found'}).encode()))
        with mock.patch('urllib.request.urlopen', side_effect=error):
            self.assertEqual(telegram.cliente._post('t', 'x', 'hola'), (False, 'HTTP 400: Bad Request: chat not found'))
        with mock.patch('urllib.request.urlopen', side_effect=TimeoutError('timed out')):
            ok, detalle = telegram.cliente._post('t', 'x', 'hola')
            self.assertFalse(ok)
            self.assertIn('timed out', detalle)

    def test_reintenta_una_vez_y_registra(self):
        with mock.patch.dict(os.environ, ACTIVO), mock.patch.object(telegram.time, 'sleep'):
            enviados = Enviados([(False, 'timeout'), (True, None)])
            with mock.patch.object(telegram.cliente, '_post', enviados):
                self.assertEqual(notificaciones.enviar_ahora('55', 'hola'), (True, None))
            self.assertEqual(len(enviados.llamadas), 2)
            enviados = Enviados([(False, 'uno'), (False, 'dos')])
            with mock.patch.object(telegram.cliente, '_post', enviados), self.assertLogs(envios.logger, 'WARNING'):
                self.assertEqual(notificaciones.enviar_ahora('55', 'hola'), (False, 'dos'))
        with database.SessionLocal() as db:
            ultima = db.query(models.Notificacion).order_by(models.Notificacion.id.desc()).first()
            self.assertEqual((ultima.enviado, ultima.intentos, ultima.error), (False, 2, 'dos'))


class AvisosTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert 'safevision-tests-' in database.SQLALCHEMY_DATABASE_URL
        cls.client = TestClient(app)
        cls.client.__enter__()
        from tools.create_admin import create_admin
        create_admin('admin_tg', 'admin-pass', 'Admin TG')
        with database.SessionLocal() as db:
            cam = Camera(name='Mesa 2', laboratory_type='QUIMICA', stream_url='tg-a')
            db.add(cam)
            db.commit()
            cls.cam = cam.id
            cls.lab = encargado_con_laboratorio(db, 'tg_q', 'QUIMICA', camera_ids=[cam.id])
            db.get(models.Workshop, cls.lab).telegram_chat_id = '-100123'
            db.commit()
        cls.admin = headers('admin_tg', 'ADMINISTRADOR')
        cls.encargado = headers('tg_q', 'ENCARGADO_QUIMICA')

    @classmethod
    def tearDownClass(cls):
        notificaciones.cancelar_pendientes()
        cls.client.__exit__(None, None, None)

    def setUp(self):
        notificaciones.cancelar_pendientes()

    def _enviar_alertas(self, eventos):
        enviados = Enviados()
        with mock.patch.dict(os.environ, ACTIVO), mock.patch.object(telegram.cliente, '_post', enviados):
            with database.SessionLocal() as db:
                codigos = [record_system_fault(db, self.cam, self.lab, e, None, group_seconds=0).code for e in eventos]
            notificaciones.vaciar_laboratorio(self.lab)  # sin esperar los 30 s de agrupación
            notificaciones.esperar_envios()
        return codigos, enviados.llamadas

    def test_alertas_seguidas_van_en_un_solo_mensaje(self):
        codigos, llamadas = self._enviar_alertas([evento('guantes', 1), evento('lentes', 2, x=500)])
        self.assertTrue(all(c.startswith('INC-') and c[4:].isdigit() for c in codigos), codigos)
        self.assertEqual(len(llamadas), 1)
        token, chat, texto = llamadas[0]
        self.assertEqual((token, chat), ('123:ABC', '-100123'))
        self.assertIn('2 alertas nuevas', texto)
        for codigo in codigos:
            self.assertIn(codigo, texto)

    def test_texto_de_una_alerta_sin_nombre_por_defecto(self):
        with database.SessionLocal() as db:
            incidente = record_system_fault(db, self.cam, self.lab, evento('guantes', 7), None, group_seconds=0)
            # Se suma otra falta de la misma persona: el mensaje se arma al enviarse e incluye ambas.
            record_system_fault(db, self.cam, self.lab, evento('lentes', 7), None)
            incidente = db.get(models.Incident, incidente.id)
            incidente.persona_nombre = 'Robin F'
            db.commit()
            texto = notificaciones.texto_alertas(db, [incidente])
            self.assertIn(f'⚠️ {incidente.code} · Laboratorio de tg_q · Mesa 2', texto)
            self.assertIn('Faltan: Guantes', texto)
            self.assertIn('Lentes', texto)
            self.assertIn('Gravedad: ALTO', texto)
            self.assertIn('Valide la alerta en SafeVision.', texto)
            self.assertNotIn('Robin', texto)
            with mock.patch.dict(os.environ, {'TELEGRAM_INCLUIR_NOMBRE': 'true'}):
                self.assertIn('Persona: Robin F', notificaciones.texto_alertas(db, [incidente]))

    def test_alerta_sin_validar_se_avisa_una_vez_al_administrador(self):
        ahora = datetime.now(timezone.utc)
        with database.SessionLocal() as db:
            reciente = models.Incident(code='INC-TG-ESC', workshop_id=self.lab, camera_id=self.cam, workshop_name='Lab',
                                       title='t', description='d', severity='ALTO', occurred_at=ahora - timedelta(minutes=2))
            vieja = models.Incident(code='INC-TG-VIEJA', workshop_id=self.lab, camera_id=self.cam, title='t',
                                    description='d', severity='ALTO', occurred_at=ahora - timedelta(minutes=6))
            db.add_all([reciente, vieja])
            db.commit()
            enviados = Enviados()
            with mock.patch.dict(os.environ, ACTIVO), mock.patch.object(telegram.cliente, '_post', enviados):
                avisadas = notificaciones.revisar_sin_validar(db, ahora)
                self.assertIn('INC-TG-ESC', avisadas)
                self.assertNotIn('INC-TG-VIEJA', avisadas)  # más de 5 min: antigua, ya no se avisa
                self.assertEqual(notificaciones.revisar_sin_validar(db, ahora), [])  # una sola vez
                notificaciones.esperar_envios()
            self.assertEqual(enviados.llamadas[0][1], '999')
            self.assertIn('INC-TG-ESC', enviados.llamadas[0][2])
            self.assertIn('sin validar', enviados.llamadas[0][2])
            # Apagado: no avisa ni marca.
            otra = models.Incident(code='INC-TG-ESC2', workshop_id=self.lab, camera_id=self.cam, title='t',
                                   description='d', severity='ALTO', occurred_at=ahora - timedelta(minutes=2))
            db.add(otra)
            db.commit()
            self.assertEqual(notificaciones.revisar_sin_validar(db, ahora), [])
            self.assertIsNone(db.get(models.Incident, otra.id).telegram_escalado_en)

    def test_sin_validar_llega_en_privado_a_administradores_y_al_encargado_de_su_laboratorio(self):
        from app.modules.auth_db.models import User
        ahora = datetime.now(timezone.utc)
        url = '/modules/auth_db/users'
        # El ID de Telegram de una persona es solo numérico (el bot no puede escribir por @usuario).
        self.assertEqual(self.client.patch(f'{url}/tg_q', headers=self.admin,
                                           json={'telegram_chat_id': '@ana'}).status_code, 422)
        respuesta = self.client.patch(f'{url}/tg_q', headers=self.admin, json={'telegram_chat_id': '11111'})
        self.assertEqual(respuesta.json()['telegram_chat_id'], '11111')
        self.client.patch(f'{url}/admin_tg', headers=self.admin, json={'telegram_chat_id': '999'})  # = .env
        with database.SessionLocal() as db:
            otro = encargado_con_laboratorio(db, 'tg_f', 'FISICA')
            db.query(User).filter_by(username='tg_f').one().telegram_chat_id = '22222'
            db.add_all([models.Incident(code='INC-TG-Q', workshop_id=self.lab, camera_id=self.cam, title='t',
                                        description='d', severity='ALTO', occurred_at=ahora - timedelta(minutes=2)),
                        models.Incident(code='INC-TG-F', workshop_id=otro, camera_id=self.cam, title='t', description='d',
                                        severity='ALTO', occurred_at=ahora - timedelta(minutes=2))])
            db.commit()
            enviados = Enviados()
            with mock.patch.dict(os.environ, ACTIVO), mock.patch.object(telegram.cliente, '_post', enviados):
                avisadas = notificaciones.revisar_sin_validar(db, ahora)
                notificaciones.esperar_envios()
                estado = self.client.get(f'{LAB}/notificaciones', headers=self.admin).json()
            self.assertEqual(set(avisadas) & {'INC-TG-Q', 'INC-TG-F'}, {'INC-TG-Q', 'INC-TG-F'})
            por_chat = {chat: texto for _token, chat, texto in enviados.llamadas}
            self.assertEqual(len(enviados.llamadas), 3)  # el .env y el administrador son el mismo chat: uno solo
            self.assertIn('INC-TG-Q', por_chat['999'])
            self.assertIn('INC-TG-F', por_chat['999'])
            self.assertIn('INC-TG-Q', por_chat['11111'])
            self.assertNotIn('INC-TG-F', por_chat['11111'])  # el encargado solo recibe las de su laboratorio
            self.assertIn('INC-TG-F', por_chat['22222'])
            self.assertNotIn('INC-TG-Q', por_chat['22222'])
            self.assertIn({'chat_id': '11111', 'nombre': 'tg_q', 'workshop_id': self.lab,
                           'workshop_name': 'Laboratorio de tg_q'}, estado['personas'])
            for usuario in db.query(User).filter(User.username.in_(['tg_q', 'tg_f', 'admin_tg'])):
                usuario.telegram_chat_id = None
            db.commit()

    def test_prueba_al_telegram_de_un_usuario(self):
        from app.modules.auth_db.models import User
        with database.SessionLocal() as db:
            usuario = db.query(User).filter_by(username='tg_q').one()
            usuario.telegram_chat_id = None
            db.commit()
            url = f'{LAB}/usuarios/{usuario.id}/telegram/prueba'
        self.assertEqual(self.client.post(url, headers=self.admin).status_code, 400)  # sin ID guardado
        self.client.patch('/modules/auth_db/users/tg_q', headers=self.admin, json={'telegram_chat_id': '33333'})
        self.assertEqual(self.client.post(url, headers=self.encargado).status_code, 403)
        with mock.patch.dict(os.environ, {'TELEGRAM_BOT_TOKEN': '1:A'}), mock.patch.object(telegram.time, 'sleep'),                 mock.patch.object(telegram.cliente, '_post', Enviados([(False, "Forbidden: bot can't initiate conversation with a user")] * 2)):
            datos = self.client.post(url, headers=self.admin).json()
        self.assertFalse(datos['ok'])
        self.assertIn('pulsar Iniciar', datos['error'])
        self.client.patch('/modules/auth_db/users/tg_q', headers=self.admin, json={'telegram_chat_id': None})

    def test_aviso_de_practica(self):
        enviados = Enviados()
        with mock.patch.dict(os.environ, ACTIVO), mock.patch.object(telegram.cliente, '_post', enviados):
            notificaciones.aviso_practica(self.lab, True, 'SES-X', 'Ana')
            notificaciones.esperar_envios()
        self.assertEqual(len(enviados.llamadas), 1)
        self.assertIn('Práctica iniciada', enviados.llamadas[0][2])

    def test_pantalla_de_notificaciones_solo_administrador(self):
        url = f'{LAB}/workshops/{self.lab}/telegram'
        self.assertEqual(self.client.put(url, headers=self.encargado, json={'chat_id': '-1'}).status_code, 403)
        self.assertEqual(self.client.put(url, headers=self.admin, json={'chat_id': 'abc'}).status_code, 400)
        self.assertEqual(self.client.put(url, headers=self.admin, json={'chat_id': '-1009876'}).status_code, 200)
        with database.SessionLocal() as db:
            registro = db.query(ActivityLog).filter_by(action='CHAT_TELEGRAM').order_by(ActivityLog.id.desc()).first()
            self.assertIn('-100123 -> -1009876', registro.description)
        # Prueba: sin token, error claro; con token, dice si llegó o el error de Telegram.
        self.assertEqual(self.client.post(f'{url}/prueba', headers=self.admin).status_code, 400)
        with mock.patch.dict(os.environ, {'TELEGRAM_BOT_TOKEN': '1:A', 'TELEGRAM_ACTIVO': 'false'}):
            with mock.patch.object(telegram.cliente, '_post', Enviados()):
                datos = self.client.post(f'{url}/prueba', headers=self.admin).json()
                self.assertTrue(datos['ok'])
                self.assertIn('TELEGRAM_ACTIVO', datos['aviso'])
            with mock.patch.object(telegram.cliente, '_post', Enviados([(False, 'chat not found')] * 2)), \
                    mock.patch.object(telegram.time, 'sleep'):
                datos = self.client.post(f'{url}/prueba', headers=self.admin).json()
                self.assertFalse(datos['ok'])
                self.assertTrue(datos['error'].startswith('chat not found'))
                self.assertIn('agregado al grupo', datos['error'])  # pista de qué revisar
            estado = self.client.get(f'{LAB}/notificaciones', headers=self.admin).json()
        self.assertTrue(estado['token_configurado'])
        self.assertNotIn('1:A', json.dumps(estado))  # el token nunca se devuelve
        self.assertEqual(estado['recientes'][0]['tipo'], 'PRUEBA')
        self.assertEqual(self.client.get(f'{LAB}/notificaciones', headers=self.encargado).status_code, 403)
        self.client.put(url, headers=self.admin, json={'chat_id': '-100123'})


if __name__ == '__main__':
    unittest.main()
