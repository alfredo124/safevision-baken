"""Registro de personas y muestras de rostro (Fase 1 del reconocimiento facial).

Las rutas se prueban con un servicio de rostros falso (no hay fotos de rostros en el repositorio);
identificar() y la conversión de huellas se prueban con vectores sintéticos.
"""
import tests  # noqa: F401  Primero: BD y capturas temporales (nunca las reales).
import io
import os
import unittest
from unittest import mock

import cv2
import numpy as np
from fastapi.testclient import TestClient

from app.core import database
from app.core.security import create_access_token
from app.main import app
from app.modules.ai_vision import rostros
from app.modules.auth_db.models import ActivityLog, UserRole
from app.modules.reglas_lab import models
from tests.ayuda import encargado_con_laboratorio
from tools.create_admin import create_admin

BASE = '/modules/reglas_lab/personas'


def _token(username: str, role: UserRole) -> dict:
    return {'Authorization': f"Bearer {create_access_token({'sub': username, 'role': role.value})}"}


def _vector(semilla: int) -> np.ndarray:
    return rostros.normalizar(np.random.default_rng(semilla).normal(size=128).astype(np.float32))


def _jpeg(valor: int) -> bytes:
    """Imagen de prueba: el servicio falso lee el color del primer píxel para saber "quién" es."""
    imagen = np.full((200, 200, 3), valor, dtype=np.uint8)
    return cv2.imencode('.jpg', imagen)[1].tobytes()


class ServicioFalso:
    """valor 0 -> sin rostro; 50 -> borrosa; otro -> rostro cuya huella depende del valor."""
    ROSTRO = rostros.Rostro((10, 10, 120, 120), ((0, 0),) * 5, 0.95, np.zeros(15, np.float32))

    def disponible(self):
        return True

    def _valor(self, imagen):
        return int(round(float(imagen[0, 0, 0]) / 10) * 10)

    def validar_muestra(self, imagen):
        valor = self._valor(imagen)
        if valor == 0:
            return rostros.Validacion(None, 'No se detectó ningún rostro. Mire a la cámara con buena luz.')
        if valor == 50:
            return rostros.Validacion(None, 'La imagen está borrosa. Quédese quieto un momento.', 3.0)
        return rostros.Validacion(self.ROSTRO, None, 200.0)

    def detectar_rostros(self, imagen):
        return [] if self._valor(imagen) == 0 else [self.ROSTRO]

    def huella(self, imagen, rostro):
        return _vector(self._valor(imagen))

    def huellas_escaladas(self, imagen, rostro):
        return None  # sin perfiles por tamaño (los prueba IdentificarTest)


class PersonasTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert 'safevision-tests-' in database.SQLALCHEMY_DATABASE_URL
        cls.client = TestClient(app)
        cls.client.__enter__()
        create_admin('admin_personas', 'admin-pass', 'Admin Personas')
        with database.SessionLocal() as db:
            cls.lab_a = encargado_con_laboratorio(db, 'enc_personas_a', 'QUIMICA')
            cls.lab_b = encargado_con_laboratorio(db, 'enc_personas_b', 'FISICA')
        cls.admin = _token('admin_personas', UserRole.ADMINISTRADOR)
        cls.enc_a = _token('enc_personas_a', UserRole.ENCARGADO_QUIMICA)
        cls.enc_b = _token('enc_personas_b', UserRole.ENCARGADO_FISICA)
        cls.patch = mock.patch.object(rostros, 'servicio_rostros', ServicioFalso())
        cls.patch.start()

    @classmethod
    def tearDownClass(cls):
        cls.patch.stop()
        cls.client.__exit__(None, None, None)

    def _crear(self, headers, **datos):
        cuerpo = {'nombres': 'Ana Pérez', 'tipo': 'ESTUDIANTE', 'consentimiento': True, **datos}
        response = self.client.post(BASE, json=cuerpo, headers=headers)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def _subir(self, persona_id, valor, headers):
        return self.client.post(f'{BASE}/{persona_id}/rostros', headers=headers,
                                files={'imagen': ('m.jpg', io.BytesIO(_jpeg(valor)), 'image/jpeg')})

    def test_encargado_crea_en_su_laboratorio_y_no_ve_las_de_otro(self):
        persona = self._crear(self.enc_a, nombres='Luis Encargado A', workshop_id=self.lab_b)
        self.assertEqual(persona['workshop_id'], self.lab_a)  # se ignora el laboratorio pedido
        ids_b = {p['id'] for p in self.client.get(BASE, headers=self.enc_b).json()}
        self.assertNotIn(persona['id'], ids_b)
        self.assertEqual(self.client.delete(f"{BASE}/{persona['id']}", headers=self.enc_b).status_code, 403)
        ids_admin = {p['id'] for p in self.client.get(BASE, headers=self.admin).json()}
        self.assertIn(persona['id'], ids_admin)

    def test_persona_sin_laboratorio_solo_admin(self):
        persona = self._crear(self.admin, nombres='Visitante general', tipo='VISITANTE')
        self.assertIsNone(persona['workshop_id'])
        self.assertEqual(self._subir(persona['id'], 100, self.enc_a).status_code, 403)

    def test_codigo_duplicado(self):
        self._crear(self.admin, nombres='Código uno', codigo='U2026-001')
        response = self.client.post(BASE, json={'nombres': 'Código dos', 'codigo': 'U2026-001'}, headers=self.admin)
        self.assertEqual(response.status_code, 409)

    def test_sin_consentimiento_no_se_captura(self):
        persona = self._crear(self.admin, nombres='Sin consentimiento', consentimiento=False)
        response = self._subir(persona['id'], 100, self.admin)
        self.assertEqual(response.status_code, 403)
        self.assertIn('consentimiento', response.json()['detail'])

    def test_muestras_aceptadas_y_rechazadas_con_motivo(self):
        persona = self._crear(self.admin, nombres='Muestras')
        rechazo = self._subir(persona['id'], 0, self.admin).json()
        self.assertFalse(rechazo['aceptada'])
        self.assertIn('ningún rostro', rechazo['motivo'])
        borrosa = self._subir(persona['id'], 50, self.admin).json()
        self.assertIn('borrosa', borrosa['motivo'])
        ok = self._subir(persona['id'], 100, self.admin).json()
        self.assertTrue(ok['aceptada'])
        self.assertEqual(ok['muestras'], 1)
        with database.SessionLocal() as db:
            fila = db.query(models.PersonaRostro).filter_by(persona_id=persona['id']).one()
            self.assertEqual(len(fila.embedding), 128 * 4)  # solo la huella, sin foto
            self.assertEqual(fila.origen, 'navegador')
            self.assertTrue(db.query(ActivityLog).filter_by(action='AGREGAR_ROSTRO', module_affected='personas').count())

    def test_probar_reconoce_a_la_persona_correcta(self):
        ana = self._crear(self.admin, nombres='Ana Prueba')
        beto = self._crear(self.admin, nombres='Beto Prueba')
        self._subir(ana['id'], 120, self.admin)
        self._subir(beto['id'], 200, self.admin)
        response = self.client.post(f'{BASE}/probar', headers=self.admin,
                                    files={'imagen': ('p.jpg', io.BytesIO(_jpeg(200)), 'image/jpeg')}).json()
        self.assertTrue(response['reconocido'])
        self.assertEqual(response['persona']['nombres'], 'Beto Prueba')
        self.assertGreater(response['similitud'], 0.99)
        # Un rostro no registrado (huella al azar) no supera el umbral.
        nadie = self.client.post(f'{BASE}/probar', headers=self.admin,
                                 files={'imagen': ('p.jpg', io.BytesIO(_jpeg(240)), 'image/jpeg')}).json()
        self.assertFalse(nadie['reconocido'])
        self.assertIsNone(nadie['persona'])

    def test_retirar_consentimiento_desactivar_y_eliminar_borran_huellas(self):
        for cambio in ({'consentimiento': False}, {'is_active': False}):
            persona = self._crear(self.admin, nombres=f'Borrar {cambio}')
            self._subir(persona['id'], 100, self.admin)
            cuerpo = {'nombres': persona['nombres'], 'tipo': 'ESTUDIANTE', 'consentimiento': True, **cambio}
            response = self.client.put(f"{BASE}/{persona['id']}", json=cuerpo, headers=self.admin)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['muestras'], 0)
        persona = self._crear(self.admin, nombres='Eliminar')
        self._subir(persona['id'], 100, self.admin)
        self.assertEqual(self.client.delete(f"{BASE}/{persona['id']}", headers=self.admin).status_code, 200)
        with database.SessionLocal() as db:
            self.assertEqual(db.query(models.PersonaRostro).filter_by(persona_id=persona['id']).count(), 0)
            self.assertIsNone(db.get(models.Persona, persona['id']))

    def test_cada_intento_queda_registrado_con_su_contexto(self):
        persona = self._crear(self.admin, nombres='Contexto')
        self._subir(persona['id'], 0, self.admin)     # sin rostro: rechazada
        self._subir(persona['id'], 100, self.admin)   # aceptada
        self.client.post(f'{BASE}/probar', headers=self.admin,
                         files={'imagen': ('p.jpg', io.BytesIO(_jpeg(100)), 'image/jpeg')})
        filas = self.client.get(f"{BASE}/capturas?persona_id={persona['id']}", headers=self.admin).json()
        self.assertEqual([(f['tipo'], f['aceptada']) for f in filas], [('MUESTRA', True), ('MUESTRA', False)])
        aceptada, rechazada = filas
        self.assertIsNotNone(aceptada['rostro_id'])
        self.assertEqual((aceptada['imagen_ancho'], aceptada['imagen_alto'], aceptada['origen']), (200, 200, 'NAVEGADOR'))
        self.assertIn('ningún rostro', rechazada['motivo'])
        self.assertIn('proporcion_min', aceptada['parametros'])
        pruebas = [f for f in self.client.get(f'{BASE}/capturas', headers=self.admin).json() if f['tipo'] == 'PRUEBA']
        self.assertTrue(pruebas and pruebas[0]['similitud'] is not None)
        # Solo el administrador ve el registro de capturas.
        self.assertEqual(self.client.get(f'{BASE}/capturas', headers=self.enc_a).status_code, 403)

    def test_borrar_rostros(self):
        persona = self._crear(self.admin, nombres='Borrar rostros')
        self._subir(persona['id'], 100, self.admin)
        self._subir(persona['id'], 110, self.admin)
        response = self.client.delete(f"{BASE}/{persona['id']}/rostros", headers=self.admin)
        self.assertEqual(response.json()['borradas'], 2)

    def test_imagen_invalida(self):
        persona = self._crear(self.admin, nombres='Imagen inválida')
        response = self.client.post(f"{BASE}/{persona['id']}/rostros", headers=self.admin,
                                    files={'imagen': ('x.jpg', io.BytesIO(b'no es imagen'), 'image/jpeg')})
        self.assertEqual(response.status_code, 400)


class IdentificarTest(unittest.TestCase):
    def test_mejor_muestra_por_persona_y_umbral(self):
        a, b = _vector(1), _vector(2)
        consulta = rostros.normalizar(a + 0.3 * _vector(3))
        resultado = rostros.identificar(consulta, [(7, b), (5, a), (7, _vector(4))], umbral=0.363)
        self.assertEqual(resultado[0], 5)
        self.assertGreater(resultado[1], 0.9)
        self.assertIsNone(rostros.identificar(_vector(9), [(5, a), (7, b)], umbral=0.363))
        self.assertIsNone(rostros.identificar(a, [], umbral=0.363))

    def test_margen_entre_dos_personas_parecidas(self):
        """Si el rostro se parece casi igual a dos personas, no se asigna a ninguna (2026-11-28: casi
        todos salían como la misma persona)."""
        a, b = _vector(1), _vector(2)
        consulta = rostros.normalizar(a + b)  # a medio camino entre las dos
        self.assertIsNone(rostros.identificar(consulta, [(5, a), (7, b)], umbral=0.3, margen=0.06))
        self.assertIsNotNone(rostros.identificar(consulta, [(5, a), (7, b)], umbral=0.3, margen=0.0))

    def test_una_muestra_atipica_no_decide_sola(self):
        a, b = _vector(1), _vector(2)
        consulta = rostros.normalizar(a + 0.2 * _vector(3))
        # Persona 7: una muestra casi igual a la consulta y otras dos muy distintas.
        candidatos = [(5, a), (5, a), (7, consulta), (7, b), (7, _vector(4))]
        with mock.patch.dict(os.environ, {'SAFEVISION_ROSTRO_MEJORES': '1'}):  # solo la mejor muestra
            self.assertEqual(rostros.identificar(consulta, candidatos, umbral=0.3, margen=0.0)[0], 7)
        with mock.patch.dict(os.environ, {'SAFEVISION_ROSTRO_MEJORES': '2'}):  # media de las 2 mejores
            self.assertEqual(rostros.identificar(consulta, candidatos, umbral=0.3, margen=0.0)[0], 5)

    def test_huella_en_bytes_ida_y_vuelta(self):
        vector = _vector(11)
        self.assertTrue(np.allclose(rostros.desde_bytes(rostros.a_bytes(vector)), vector))

    def test_umbral_configurable(self):
        with mock.patch.dict(os.environ, {'SAFEVISION_ROSTRO_UMBRAL': '0.5'}):
            from app.core import config
            self.assertEqual(config.rostro_umbral(), 0.5)

    def test_modelos_reales_si_estan(self):
        servicio = rostros.ServicioRostros()
        if not servicio.disponible():
            self.skipTest('modelos_rostro/ no está en este equipo')
        validacion = servicio.validar_muestra(np.zeros((240, 320, 3), np.uint8))
        self.assertFalse(validacion.aceptada)
        self.assertIn('ningún rostro', validacion.motivo)

    def test_perfiles_por_tamano(self):
        """Cada muestra guarda huellas reducidas; se compara con la mejor fila (original o reducida)."""
        original, reducida = _vector(1), _vector(2)
        matriz = rostros.huella_muestra(rostros.a_bytes(original), rostros.escalas_a_bytes(np.stack([reducida])))
        self.assertEqual(matriz.shape, (2, rostros.DIMENSION))
        self.assertAlmostEqual(rostros.similitud(reducida, matriz), 1.0, places=5)
        solo = rostros.huella_muestra(rostros.a_bytes(original), rostros.escalas_a_bytes(np.stack([reducida])), usar_escalas=False)
        self.assertEqual(solo.shape, (rostros.DIMENSION,))
        self.assertEqual(rostros.huella_muestra(rostros.a_bytes(original), None).shape, (rostros.DIMENSION,))
        with mock.patch.dict(os.environ, {'SAFEVISION_ROSTRO_ESCALAS': '80, x,120,8'}):
            from app.core import config
            self.assertEqual(config.rostro_escalas(), [120, 80])

    def test_diagnostico_registra_cada_intento(self):
        import json
        import tempfile
        from pathlib import Path
        from app.modules.ai_vision import diagnostico_rostros as diag

        class Servicio:
            def detectar_rostros(self, imagen):
                return [rostros.Rostro((0, 0, 120, 120), ((0, 0),) * 5, 0.9, np.zeros(15, np.float32))]

            def huella(self, imagen, rostro):
                return _vector(1)

            def nitidez(self, imagen, rostro):
                return 100.0

        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / 'r.jsonl'
            reconocer = rostros.crear_reconocedor([(5, np.vstack([_vector(1), _vector(2)])), (6, _vector(3))],
                                                  servicio=Servicio(), camara=7)
            frame = np.zeros((400, 400, 3), np.uint8)
            with mock.patch.object(diag, 'destino', lambda: None):
                self.assertEqual(reconocer(frame, (0, 0, 200, 400))[0], 5)
                self.assertFalse(ruta.exists())  # sin diagnóstico activo no se escribe nada
            with mock.patch.object(diag, 'destino', lambda: ruta):
                reconocer(frame, (0, 0, 200, 400), tipo='control')
            evento = json.loads(ruta.read_text(encoding='utf-8'))
            self.assertEqual((evento['ev'], evento['camara'], evento['decision'], evento['decision_sin_escalas']),
                             ('control', 7, 5, 5))

    def test_perfiles_por_tamano_con_modelos_reales(self):
        servicio = rostros.ServicioRostros()
        if not servicio.disponible():
            self.skipTest('modelos_rostro/ no está en este equipo')
        imagen = np.random.default_rng(0).integers(0, 255, (480, 640, 3), dtype=np.uint8)
        fila = np.array([200, 100, 200, 200, 260, 170, 340, 170, 300, 210, 270, 250, 330, 250, 0.9], np.float32)
        rostro = rostros.Rostro((200, 100, 200, 200), ((260, 170),) * 5, 0.9, fila)
        matriz = servicio.huellas_escaladas(imagen, rostro, [180, 120, 80])
        self.assertEqual(matriz.shape, (2, rostros.DIMENSION))  # 180 px es casi el original (200): se omite
        self.assertIsNone(servicio.huellas_escaladas(imagen, rostro, [190, 400]))

    def _servicio_con(self, anchos, nitidez=200.0, puntaje=0.95):
        servicio = rostros.ServicioRostros(carpeta='no-se-usa')
        lista = [rostros.Rostro((0, 0, a, a), ((0, 0),) * 5, puntaje, np.zeros(15, np.float32)) for a in anchos]
        servicio.detectar_rostros = lambda imagen: lista
        servicio.nitidez = lambda imagen, rostro: nitidez
        return servicio

    HD = np.zeros((720, 1280, 3), np.uint8)  # lado corto 720
    VGA = np.zeros((480, 640, 3), np.uint8)  # lado corto 480

    def test_caras_pequenas_del_fondo_no_impiden_la_muestra(self):
        validacion = self._servicio_con([200, 40, 35, 30]).validar_muestra(self.HD, modo_prueba=False)
        self.assertTrue(validacion.aceptada, validacion.motivo)
        self.assertEqual(validacion.rostros, 4)

    def test_otra_persona_cerca_si_impide_la_muestra(self):
        validacion = self._servicio_con([200, 150]).validar_muestra(self.HD, modo_prueba=False)
        self.assertFalse(validacion.aceptada)
        self.assertIn('2 rostros cerca', validacion.motivo)

    def test_limites_por_proporcion_y_no_por_resolucion(self):
        # El mismo encuadre (rostro = 30 % del lado corto) se acepta en HD y en VGA.
        self.assertTrue(self._servicio_con([216]).validar_muestra(self.HD, modo_prueba=False).aceptada)
        self.assertTrue(self._servicio_con([144]).validar_muestra(self.VGA, modo_prueba=False).aceptada)
        lejos = self._servicio_con([50]).validar_muestra(self.HD, modo_prueba=False)  # 7 %
        self.assertIn('muy lejos', lejos.motivo)
        cerca = self._servicio_con([600]).validar_muestra(self.HD, modo_prueba=False)  # 83 %
        self.assertIn('demasiado cerca', cerca.motivo)
        self.assertAlmostEqual(cerca.diagnostico()['proporcion'], 0.833, places=3)

    def test_piso_de_detalle_en_camara_de_baja_resolucion(self):
        baja = np.zeros((240, 320, 3), np.uint8)
        # 30 px = 12 % de la imagen: pasa la proporción, pero no tiene detalle para reconocer.
        validacion = self._servicio_con([30]).validar_muestra(baja, modo_prueba=False)
        self.assertIn('poco detalle', validacion.motivo)
        self.assertTrue(self._servicio_con([60]).validar_muestra(baja, modo_prueba=False).aceptada)

    def test_puntaje_como_facilidad_de_deteccion(self):
        # Las muestras reales del celular (2026-11-26) daban 0.76-0.82: ahora pasan; 0.6 no.
        self.assertTrue(self._servicio_con([300], puntaje=0.76).validar_muestra(self.HD, modo_prueba=False).aceptada)
        self.assertIn('puntaje bajo', self._servicio_con([300], puntaje=0.6).validar_muestra(self.HD, modo_prueba=False).motivo)

    def test_modo_prueba_acepta_y_guarda_el_motivo_normal(self):
        validacion = self._servicio_con([50], nitidez=5.0).validar_muestra(self.HD, modo_prueba=True)
        self.assertTrue(validacion.aceptada)
        self.assertIn('muy lejos', validacion.motivo_normal)
        self.assertEqual(validacion.diagnostico()['ancho_px'], 50)
        self.assertEqual(validacion.diagnostico()['imagen'], [1280, 720])
        self.assertTrue(validacion.diagnostico()['modo_prueba'])
        # Sin ningún rostro no hay huella posible, ni siquiera en modo de prueba.
        self.assertFalse(self._servicio_con([]).validar_muestra(self.HD, modo_prueba=True).aceptada)

    def test_modo_prueba_por_variable_de_entorno(self):
        with mock.patch.dict(os.environ, {'SAFEVISION_ROSTRO_MODO_PRUEBA': '1'}):
            self.assertTrue(self._servicio_con([50]).validar_muestra(self.HD).aceptada)
        with mock.patch.dict(os.environ, {'SAFEVISION_ROSTRO_MODO_PRUEBA': '0'}):
            self.assertFalse(self._servicio_con([50]).validar_muestra(self.HD).aceptada)

    def test_sin_modelos_error_claro(self):
        servicio = rostros.ServicioRostros(carpeta='no-existe')
        with self.assertRaises(rostros.ModelosNoDisponibles):
            servicio.detectar_rostros(np.zeros((10, 10, 3), np.uint8))


if __name__ == '__main__':
    unittest.main()
