"""Las pruebas nunca usan la base real: se fuerza una SQLite temporal antes de importar la app."""
import os
import tempfile

_TEST_DB = os.path.join(tempfile.mkdtemp(prefix='safevision-tests-'), 'test.db')
os.environ['LOCAL_DATABASE_URL'] = f'sqlite:///{_TEST_DB}'
os.environ['SAFEVISION_CAPTURE_DIR'] = os.path.join(os.path.dirname(_TEST_DB), 'capturas')
# Al arrancar la app en las pruebas no se retoman prácticas (cargaría los modelos de YOLO).
os.environ['SAFEVISION_REANUDAR'] = '0'
os.environ['SAFEVISION_PRECARGAR'] = '0'  # ni preparar el análisis al arrancar
# Las pruebas nunca envían mensajes reales (aunque el .env local tenga Telegram activo).
os.environ['TELEGRAM_ACTIVO'] = '0'
os.environ['TELEGRAM_BOT_TOKEN'] = ''
os.environ['TELEGRAM_CHAT_ADMIN'] = ''
