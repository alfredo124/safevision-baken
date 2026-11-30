"""Cargar el protocolo del laboratorio en PDF: propone las reglas de EPP sin guardar nada."""
import tests  # noqa: F401  Primero: BD y capturas temporales (nunca las reales), se ejecute como se ejecute.
import unittest
from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.core import database
from app.core.security import create_access_token
from app.main import app
from app.modules.reglas_lab import models
from tests.ayuda import encargado_con_laboratorio

LAB = '/modules/reglas_lab'
EJEMPLO = Path(__file__).resolve().parents[2] / 'Reglamento del Laboratorio de Química.pdf'


def headers(username, role):
    return {'Authorization': f"Bearer {create_access_token({'sub': username, 'role': role})}"}


def pdf_con_texto(lineas: list[str]) -> bytes:
    """PDF mínimo de una página con esas líneas (Helvetica, WinAnsi: admite tildes)."""
    def escapar(texto):
        return texto.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')
    contenido = 'BT /F1 11 Tf 14 TL 50 800 Td ' + ' '.join(f'({escapar(l)}) Tj T*' for l in lineas) + ' ET'
    contenido = contenido.encode('cp1252')
    objetos = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>',
        b'<< /Length ' + str(len(contenido)).encode() + b' >>\nstream\n' + contenido + b'\nendstream',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>',
    ]
    salida, posiciones = bytearray(b'%PDF-1.4\n'), []
    for numero, objeto in enumerate(objetos, start=1):
        posiciones.append(len(salida))
        salida += f'{numero} 0 obj\n'.encode() + objeto + b'\nendobj\n'
    inicio_xref = len(salida)
    salida += f'xref\n0 {len(objetos) + 1}\n0000000000 65535 f \n'.encode()
    salida += b''.join(f'{p:010d} 00000 n \n'.encode() for p in posiciones)
    salida += f'trailer\n<< /Size {len(objetos) + 1} /Root 1 0 R >>\nstartxref\n{inicio_xref}\n%%EOF\n'.encode()
    return bytes(salida)


PROTOCOLO_FISICA = [
    'Protocolo de Seguridad del Taller de Física',
    'Versión: 2.0',
    '1. Normas generales',
    'No se permite comer dentro del taller.',
    '3. Equipo de Protección Personal',
    'Casco: Uso obligatorio en la zona de grúas.',
    'Lentes de seguridad: Obligatorios al usar el láser.',
    'Careta facial: Obligatoria durante la soldadura.',
    'Botas de seguridad: Con punta de acero.',
    '4. Sanciones',
    'Faltas muy graves: Trabajar sin el EPP completo.',
]


class ProtocoloPDFTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert 'safevision-tests-' in database.SQLALCHEMY_DATABASE_URL
        cls.client = TestClient(app)
        cls.client.__enter__()
        with database.SessionLocal() as db:
            cls.quimica = encargado_con_laboratorio(db, 'pdf_q', 'QUIMICA')
            cls.fisica = encargado_con_laboratorio(db, 'pdf_f', 'FISICA')
        cls.q = headers('pdf_q', 'ENCARGADO_QUIMICA')
        cls.f = headers('pdf_f', 'ENCARGADO_FISICA')
        with database.SessionLocal() as db:  # otro laboratorio de Física, para aplicar protocolos
            cls.fisica2 = encargado_con_laboratorio(db, 'pdf_f2', 'FISICA')
        cls.f2 = headers('pdf_f2', 'ENCARGADO_FISICA')

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def _leer(self, taller, contenido, quien, nombre='protocolo.pdf'):
        return self.client.post(f'{LAB}/workshops/{taller}/protocolo', headers=quien,
                                files={'archivo': (nombre, contenido, 'application/pdf')})

    @unittest.skipUnless(EJEMPLO.is_file(), 'Falta el PDF de ejemplo junto a los repositorios')
    def test_reglamento_de_ejemplo_de_quimica(self):
        respuesta = self._leer(self.quimica, EJEMPLO.read_bytes(), self.q)
        self.assertEqual(respuesta.status_code, 200, respuesta.text)
        datos = respuesta.json()
        reglas = {r['equipment_id']: r for r in datos['reglas']}
        # Lo mismo que se había leído a mano (laboratorios/reglamentos.py, quimica-v3.1).
        from app.modules.reglas_lab.laboratorios.reglamentos import REGLAMENTO_QUIMICA
        esperado = {r['equipment_id']: (r['rule_code'], r['severity']) for r in REGLAMENTO_QUIMICA['rules']}
        self.assertEqual({k: (v['rule_code'], v['severity']) for k, v in reglas.items()}, esperado)
        self.assertIn('Deben desecharse', reglas['guantes']['text'])  # el apartado completo
        self.assertEqual(datos['version'], '3.1')
        self.assertEqual(datos['sin_asignar'], [])

    def test_lo_que_no_esta_en_el_catalogo_queda_sin_asignar(self):
        respuesta = self._leer(self.fisica, pdf_con_texto(PROTOCOLO_FISICA), self.f)
        self.assertEqual(respuesta.status_code, 200, respuesta.text)
        datos = respuesta.json()
        reglas = {r['equipment_id']: r for r in datos['reglas']}
        self.assertEqual(set(reglas), {'casco', 'lentes', 'botas'})
        self.assertEqual(reglas['casco']['rule_code'], 'RLF-3.1')
        self.assertEqual(reglas['botas']['rule_code'], 'RLF-3.4')  # la careta (3.3) también cuenta
        self.assertEqual(reglas['casco']['severity'], 'CRÍTICO')  # "Faltas muy graves: ... sin el EPP"
        self.assertFalse(reglas['casco']['detectable'])  # la cámara aún no detecta cascos
        self.assertEqual([s['texto'][:13] for s in datos['sin_asignar']], ['Careta facial'])
        # Las reglas no se guardan hasta aplicarlas; el PDF queda guardado, pero no vigente.
        with database.SessionLocal() as db:
            self.assertEqual(db.query(models.WorkshopEquipmentRule).filter_by(workshop_id=self.fisica).count(), 0)
            guardado = db.get(models.WorkshopProtocol, datos['protocolo_id'])
            self.assertIsNone(guardado.applied_at)
            self.assertEqual(guardado.version, '2.0')

    def test_aplicar_guarda_el_pdf_como_respaldo_de_las_reglas_y_de_la_practica(self):
        from app.modules.reglas_lab.practicas import reglas_practica, sesiones
        lab = f'{LAB}/workshops/{self.fisica2}'
        v1 = pdf_con_texto(PROTOCOLO_FISICA)
        leido = self._leer(self.fisica2, v1, self.f2, 'Protocolo Física.pdf').json()
        casco = next(r for r in leido['reglas'] if r['equipment_id'] == 'casco')
        reglas = [{'equipment_id': 'casco', 'rule_code': casco['rule_code'], 'severity': casco['severity'],
                   'pagina': casco['pagina'], 'texto': casco['text']},
                  {'equipment_id': 'guantes', 'rule_code': None, 'severity': None}]  # agregada a mano
        aplicado = self.client.put(f'{lab}/configuration', headers=self.f2, json={
            'camera_ids': [], 'rules': reglas, 'protocolo_id': leido['protocolo_id']})
        self.assertEqual(aplicado.status_code, 200, aplicado.text)
        taller = aplicado.json()
        self.assertEqual(taller['protocolo']['archivo'], 'Protocolo Física.pdf')
        self.assertTrue(taller['protocolo']['vigente'])
        por_id = {r['equipment_id']: r for r in taller['rules']}
        self.assertEqual((por_id['casco']['pagina'], por_id['casco']['texto'][:5]), (1, 'Casco'))
        self.assertEqual(por_id['guantes']['protocol_id'], leido['protocolo_id'])
        self.assertIsNone(por_id['guantes']['pagina'])

        # El PDF se descarga tal cual (misma huella).
        pdf = self.client.get(f'{lab}/protocolos/{leido["protocolo_id"]}/pdf', headers=self.f2)
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf.content, v1)
        self.assertEqual(pdf.headers['content-type'], 'application/pdf')
        self.assertEqual(self.client.get(f'{lab}/protocolos/{leido["protocolo_id"]}/pdf', headers=self.q).status_code, 403)

        # La práctica cita el protocolo vigente.
        with database.SessionLocal() as db:
            sesion = sesiones.start_session(db, db.get(models.Workshop, self.fisica2), None)
            self.assertEqual(reglas_practica.session_protocols(sesion)[0]['sha256'], leido['sha256'])
            self.assertEqual(sesion.rules_snapshot[-1]['rules'][0]['pagina'], 1)

        # Guardar sin protocolo (p. ej. cambiar cámaras) conserva el respaldo de cada regla.
        sin_cambios = self.client.put(f'{lab}/configuration', headers=self.f2,
                                      json={'camera_ids': [], 'required_equipment_ids': ['casco', 'guantes']}).json()
        self.assertEqual({r['equipment_id']: r['pagina'] for r in sin_cambios['rules']}, {'casco': 1, 'guantes': None})
        # Editar el código o el nivel de impacto («Editar reglas») también conserva el respaldo.
        editado = self.client.put(f'{lab}/configuration', headers=self.f2, json={'camera_ids': [], 'rules': [
            {'equipment_id': 'casco', 'rule_code': 'RLF-3.1', 'severity': 'MEDIO'},
            {'equipment_id': 'guantes', 'rule_code': None, 'severity': 'ALTO'}]}).json()
        casco_editado = next(r for r in editado['rules'] if r['equipment_id'] == 'casco')
        self.assertEqual((casco_editado['severity'], casco_editado['pagina'], casco_editado['protocol_id']),
                         ('MEDIO', 1, leido['protocolo_id']))

        # Un protocolo nuevo reemplaza al anterior, que queda en el historial y en la práctica.
        v2 = pdf_con_texto([linea.replace('2.0', '2.1') for linea in PROTOCOLO_FISICA])
        nuevo = self._leer(self.fisica2, v2, self.f2, 'Protocolo Física v2.1.pdf').json()
        self.client.put(f'{lab}/configuration', headers=self.f2, json={
            'camera_ids': [], 'rules': reglas[:1], 'protocolo_id': nuevo['protocolo_id']})
        historial = self.client.get(f'{lab}/protocolos', headers=self.f2).json()
        self.assertEqual([(p['version'], p['vigente']) for p in historial], [('2.1', True), ('2.0', False)])
        with database.SessionLocal() as db:
            sesion = sesiones.open_session_for(db, self.fisica2)
            self.assertEqual([p['version'] for p in reglas_practica.session_protocols(sesion)], ['2.0', '2.1'])
            sesiones.end_session(db, self.fisica2, None)
            # El reporte SST cita los protocolos de la práctica (huella versión 3; la 2 no los incluye).
            from datetime import timedelta
            from app.modules.reglas_lab.reportes.reporte import build_report
            ahora = datetime.now(timezone.utc)
            reporte = build_report(db, ahora - timedelta(hours=1), ahora + timedelta(hours=1), {self.fisica2})
            self.assertEqual([p['version'] for p in reporte['workshops'][0]['protocolos']], ['2.0', '2.1'])
            self.assertEqual(reporte['sessions'][0]['protocolos'][1]['sha256'], nuevo['sha256'])
            self.assertEqual(reporte['fingerprint_version'], 3)
            self.assertIn(2, reporte['fingerprints_by_version'])

        # Un protocolo de otro laboratorio no se puede aplicar.
        otro = self._leer(self.quimica, v1, self.q).json()
        self.assertEqual(self.client.put(f'{lab}/configuration', headers=self.f2, json={
            'camera_ids': [], 'rules': reglas[:1], 'protocolo_id': otro['protocolo_id']}).status_code, 400)

    def test_un_pdf_leido_y_no_aplicado_se_borra_al_leer_otro(self):
        primero = self._leer(self.quimica, pdf_con_texto(PROTOCOLO_FISICA[:6]), self.q).json()
        segundo = self._leer(self.quimica, pdf_con_texto(PROTOCOLO_FISICA), self.q).json()
        with database.SessionLocal() as db:  # por huella: SQLite puede reutilizar el id borrado
            huellas = {p.sha256 for p in db.query(models.WorkshopProtocol).filter_by(workshop_id=self.quimica)}
        self.assertNotIn(primero['sha256'], huellas)
        self.assertIn(segundo['sha256'], huellas)

    def test_archivos_no_validos(self):
        self.assertEqual(self._leer(self.quimica, b'hola', self.q, 'x.pdf').status_code, 400)
        vacio = self._leer(self.quimica, pdf_con_texto(['']), self.q)
        self.assertEqual(vacio.status_code, 422)
        self.assertIn('escaneado', vacio.json()['detail'])
        # Encargado de otro laboratorio.
        self.assertEqual(self._leer(self.quimica, pdf_con_texto(PROTOCOLO_FISICA), self.f).status_code, 403)


if __name__ == '__main__':
    unittest.main()
