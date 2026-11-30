"""Videos subidos: se conserva el original y se analiza una copia a 15 fps del tamaño que el equipo puede leer
(con 60 fps y 1080p la CPU no alcanzaba para analizar). En otro equipo la copia se regenera desde el original."""
import tests  # noqa: F401  Primero: BD y capturas temporales (nunca las reales), se ejecute como se ejecute.
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np
from fastapi.testclient import TestClient

from app.core import database
from app.core.security import create_access_token
from app.main import app
from app.modules.ai_vision import video_files
from app.modules.ai_vision.camaras import videos as videos_subidos
from app.modules.ai_vision.video_files import needs_optimization, optimize_video, video_info


def video_de_prueba(path: Path, fps=60, size=(1280, 720), seconds=2):
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'mp4v'), fps, size)
    for index in range(int(fps * seconds)):
        frame = np.full((size[1], size[0], 3), (index * 3) % 255, np.uint8)
        writer.write(frame)
    writer.release()


class LadoEnPantallaTest(unittest.TestCase):
    def test_la_lista_de_camaras_no_espera_a_cargar_torch(self):
        """Importar torch tarda ~10 s en un PC lento: mientras no esté cargado, el lado no se informa."""
        import os
        import sys
        with mock.patch.dict(sys.modules), mock.patch.dict(os.environ, {'SAFEVISION_VIDEO_MAX_LADO': ''}):
            sys.modules.pop('torch', None)
            with mock.patch.object(video_files, 'lado_automatico', side_effect=AssertionError('no debe calcular')):
                self.assertIsNone(video_files.lado_automatico_si_se_sabe())
            sys.modules['torch'] = mock.MagicMock()
            with mock.patch.object(video_files, 'lado_automatico', return_value=960):
                self.assertEqual(video_files.lado_automatico_si_se_sabe(), 960)


class VideoFilesTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix='safevision-tests-videofiles-'))  # nunca videos/ real

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_optimiza_a_15_fps_y_al_lado_maximo(self):
        """Lado máximo configurable (1280 por defecto desde el 2026-11-29; aquí 640 para un video corto)."""
        import os
        from unittest import mock
        source, target = self.dir / 'alto.mp4', self.dir / 'bajo.mp4'
        video_de_prueba(source)
        with mock.patch.dict(os.environ, {'SAFEVISION_VIDEO_MAX_LADO': '640'}):
            self.assertTrue(needs_optimization(source))
            self.assertTrue(optimize_video(source, target))
            fps, width, height = video_info(target)
            self.assertLessEqual(fps, 15.5)
            self.assertEqual((width, height), (640, 360))
            self.assertFalse(needs_optimization(target))

    def test_video_pequeno_no_se_toca(self):
        source = self.dir / 'chico.mp4'
        video_de_prueba(source, fps=12, size=(320, 240))
        self.assertFalse(needs_optimization(source))

    def test_archivo_no_valido(self):
        source = self.dir / 'roto.mp4'
        source.write_bytes(b'no es un video')
        self.assertFalse(needs_optimization(source))
        self.assertFalse(optimize_video(source, self.dir / 'salida.mp4'))

    def _carpetas(self):
        """Carpetas de video temporales (nunca videos/ real)."""
        subidos = self.dir / 'subidos'
        (subidos / 'originales').mkdir(parents=True)
        return subidos, mock.patch.multiple(video_files, CARPETA_VIDEOS=subidos, CARPETA_ORIGINALES=subidos / 'originales')

    def _subir(self, client, admin, source):
        with source.open('rb') as file:
            return client.post('/modules/ai_vision/cameras/upload', headers=admin,
                               data={'name': 'Celular', 'laboratory_type': 'QUIMICA'},
                               files={'video': ('celular.mp4', file, 'video/mp4')})

    def test_subida_conserva_original_y_analiza_una_copia(self):
        assert 'safevision-tests-' in database.SQLALCHEMY_DATABASE_URL
        subidos, carpetas = self._carpetas()
        source = self.dir / 'celular.mp4'
        video_de_prueba(source)
        admin = {'Authorization': f"Bearer {create_access_token({'sub': 'admin_video', 'role': 'ADMINISTRADOR'})}"}
        with TestClient(app) as client, carpetas, mock.patch.object(videos_subidos, 'VIDEO_UPLOAD_DIR', subidos),                 mock.patch.dict('os.environ', {'SAFEVISION_VIDEO_MAX_LADO': '640'}):
            from tools.create_admin import create_admin
            create_admin('admin_video', 'admin-pass', 'Admin Video')
            response = self._subir(client, admin, source)
            self.assertEqual(response.status_code, 201, response.text)
            datos = response.json()
            copia = Path(datos['stream_url'])
            self.assertEqual(copia.name.rsplit('-', 1)[1], '640.mp4')
            self.assertEqual(video_info(copia)[1:], (640, 360))
            self.assertLessEqual(video_info(copia)[0], 15.5)
            self.assertTrue(datos['tiene_original'])
            originales = list((subidos / 'originales').iterdir())
            self.assertEqual(len(originales), 1)
            self.assertEqual(video_info(originales[0])[1:], (1280, 720))  # intacto

            # Otro equipo (o el tamaño elegido a mano): se genera la copia desde el original.
            camera_id = datos['id']
            response = client.patch(f'/modules/ai_vision/cameras/{camera_id}', headers=admin, json={'analysis_side': 960})
            self.assertEqual(response.status_code, 200, response.text)
            import time
            from app.modules.ai_vision.models import Camera
            for _ in range(120):  # la copia se prepara en segundo plano
                with database.SessionLocal() as db:
                    nueva = Path(db.get(Camera, camera_id).stream_url)
                if nueva.name.endswith('-960.mp4'):
                    break
                time.sleep(0.25)
            self.assertTrue(nueva.name.endswith('-960.mp4'))
            self.assertEqual(video_info(nueva)[1:], (960, 540))

            # Al eliminar la cámara se borran el original y todas sus copias.
            response = client.delete(f'/modules/ai_vision/cameras/{camera_id}', headers=admin)
            self.assertEqual(response.status_code, 204, response.text)
        import time
        for _ in range(20):  # el borrado reintenta en segundo plano si el archivo sigue abierto
            if not [p for p in subidos.rglob('*.mp4')]:
                break
            time.sleep(0.25)
        self.assertEqual([p.name for p in subidos.rglob('*.mp4')], [])

    def test_reemplazar_video_conserva_la_camara(self):
        assert 'safevision-tests-' in database.SQLALCHEMY_DATABASE_URL
        subidos, carpetas = self._carpetas()
        primero, segundo = self.dir / 'primero.mp4', self.dir / 'segundo.mp4'
        video_de_prueba(primero)
        video_de_prueba(segundo, fps=30, size=(1920, 1080), seconds=1)
        admin = {'Authorization': f"Bearer {create_access_token({'sub': 'admin_video', 'role': 'ADMINISTRADOR'})}"}
        with TestClient(app) as client, carpetas, mock.patch.object(videos_subidos, 'VIDEO_UPLOAD_DIR', subidos),                 mock.patch.dict('os.environ', {'SAFEVISION_VIDEO_MAX_LADO': '640'}):
            from tools.create_admin import create_admin
            create_admin('admin_video', 'admin-pass', 'Admin Video')
            creada = self._subir(client, admin, primero).json()
            anteriores = {p.name for p in subidos.rglob('*.mp4')}
            with segundo.open('rb') as file:
                response = client.post(f"/modules/ai_vision/cameras/{creada['id']}/video", headers=admin,
                                       files={'video': ('segundo.mp4', file, 'video/mp4')})
            self.assertEqual(response.status_code, 200, response.text)
            datos = response.json()
            self.assertEqual(datos['id'], creada['id'])  # misma cámara: taller, configuración e historial
            self.assertNotEqual(datos['stream_url'], creada['stream_url'])
            self.assertEqual(video_info(Path(datos['stream_url']))[1:], (640, 360))
            originales = list((subidos / 'originales').iterdir())
            import time
            for _ in range(20):  # los archivos viejos se borran (con reintentos si siguen abiertos)
                if not anteriores & {p.name for p in subidos.rglob('*.mp4')}:
                    break
                time.sleep(0.25)
            self.assertFalse(anteriores & {p.name for p in subidos.rglob('*.mp4')})
            self.assertEqual([video_info(p)[1:] for p in originales], [(1920, 1080)])  # el nuevo, intacto
            # Una cámara que no es de video no cambia de archivo.
            with database.SessionLocal() as db:
                from app.modules.ai_vision.models import Camera
                ip = Camera(name='IP', laboratory_type='QUIMICA', stream_url='rtsp://10.0.0.5/s')
                db.add(ip)
                db.commit()
                ip_id = ip.id
            with segundo.open('rb') as file:
                response = client.post(f'/modules/ai_vision/cameras/{ip_id}/video', headers=admin,
                                       files={'video': ('segundo.mp4', file, 'video/mp4')})
            self.assertEqual(response.status_code, 400)
            with (self.dir / 'roto.mp4').open('wb') as roto:
                roto.write(b'no es un video')
            with (self.dir / 'roto.mp4').open('rb') as file:
                response = client.post(f"/modules/ai_vision/cameras/{creada['id']}/video", headers=admin,
                                       files={'video': ('roto.mp4', file, 'video/mp4')})
            self.assertEqual(response.status_code, 400)  # no se puede leer: la cámara sigue con el suyo

    def test_lado_automatico_segun_el_equipo(self):
        from app.modules.ai_vision import performance
        with mock.patch.dict('os.environ', {}, clear=False):
            import os
            os.environ.pop('SAFEVISION_VIDEO_MAX_LADO', None)
            with mock.patch('torch.cuda.is_available', return_value=False):
                for nucleos, lado in ((2, 640), (4, 960), (8, 1280)):
                    with mock.patch.object(performance, 'physical_cores', return_value=nucleos):
                        self.assertEqual(video_files.lado_automatico(), lado)
            with mock.patch('torch.cuda.is_available', return_value=True):
                self.assertEqual(video_files.lado_automatico(), video_files.LADO_ORIGINAL)
        with mock.patch.dict('os.environ', {'SAFEVISION_VIDEO_MAX_LADO': '800'}):
            self.assertEqual(video_files.lado_automatico(), 800)  # la variable manda


if __name__ == '__main__':
    unittest.main()
