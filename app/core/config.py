"""Configuración por variables de entorno (sin secretos escritos en el código).

Las variables se pueden definir en el sistema, en los .bat de inicio o en el archivo .env de la raíz del
backend (ver .env.example). El .env se lee al importar la app (app/__init__.py) y nunca pisa una variable
que ya esté definida.
"""
import os
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parents[2] / '.env'


def cargar_env(ruta: Path | str | None = None) -> int:
    """Lee un archivo .env (NOMBRE=valor por línea; # comenta) sin pisar variables ya definidas.
    Biblioteca estándar: no hace falta python-dotenv. Devuelve cuántas variables definió."""
    archivo = Path(ruta) if ruta else ENV_FILE
    try:
        lineas = archivo.read_text(encoding='utf-8-sig').splitlines()
    except OSError:
        return 0
    definidas = 0
    for linea in lineas:
        linea = linea.strip()
        if not linea or linea.startswith('#') or '=' not in linea:
            continue
        nombre, valor = linea.split('=', 1)
        nombre = nombre.strip()
        if nombre.startswith('export '):
            nombre = nombre[len('export '):].strip()
        valor = valor.strip()
        if len(valor) >= 2 and valor[0] == valor[-1] and valor[0] in '\'"':
            valor = valor[1:-1]
        elif ' #' in valor:  # comentario al final de la línea (sin comillas)
            valor = valor.split(' #', 1)[0].rstrip()
        if nombre and nombre not in os.environ:
            os.environ[nombre] = valor
            definidas += 1
    return definidas

# Orígenes de la red local: el propio equipo y las IP privadas (LAN), con cualquier puerto.
LAN_ORIGIN_REGEX = (
    r'^https?://('
    r'localhost|127\.0\.0\.1|\[::1\]'
    r'|10\.\d{1,3}\.\d{1,3}\.\d{1,3}'
    r'|192\.168\.\d{1,3}\.\d{1,3}'
    r'|172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}'
    r')(:\d+)?$'
)


def cors_origins() -> list[str]:
    """Orígenes extra separados por comas, por ejemplo un dominio de Vercel o de un túnel:
    SAFEVISION_CORS_ORIGINS=https://safevision.vercel.app,https://mi-tunel.example"""
    raw = os.environ.get('SAFEVISION_CORS_ORIGINS', '')
    return [origin.strip().rstrip('/') for origin in raw.split(',') if origin.strip()]


def allow_lan_origins() -> bool:
    """SAFEVISION_CORS_LAN=0 desactiva los orígenes de la red local (solo los de la lista)."""
    return os.environ.get('SAFEVISION_CORS_LAN', '1').strip().lower() not in ('0', 'false', 'no')


# --- Reconocimiento facial (registro de personas) ---------------------------------------------------
# Cada valor se puede cambiar con la variable de entorno indicada, sin tocar el código.

def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def rostro_umbral() -> float:
    """Similitud coseno mínima para dar por reconocida a una persona (SFace). OpenCV propone 0.363 para
    fotos de calidad, pero con la cámara del laboratorio las muestras de dos personas distintas llegaron a
    0.41 entre sí y casi todos salían como la misma persona (medido el 2026-11-28); por eso 0.45.
    Subirlo da menos confusiones y más "Sin identificar". SAFEVISION_ROSTRO_UMBRAL."""
    return _env_float('SAFEVISION_ROSTRO_UMBRAL', 0.45)


def rostro_margen() -> float:
    """Diferencia mínima entre la persona más parecida y la segunda. Si el rostro se parece casi igual a
    dos personas, queda "Sin identificar" en vez de adivinar. SAFEVISION_ROSTRO_MARGEN."""
    return _env_float('SAFEVISION_ROSTRO_MARGEN', 0.06)


def rostro_mejores_muestras() -> int:
    """Cuántas de las muestras más parecidas de cada persona se promedian para su puntaje (1 = solo la
    mejor). Con 2, una muestra atípica no decide sola. SAFEVISION_ROSTRO_MEJORES."""
    return _env_int('SAFEVISION_ROSTRO_MEJORES', 2)


def rostro_verificar_segundos() -> float:
    """Durante la práctica: verificación periódica del rostro de quien ya tiene nombre, cada tantos segundos.
    0 (por defecto) = solo tras un evento (cruce, reaparición o nombre supuesto), que gasta mucho menos: en
    las pruebas del 2026-11-28/29, fuera de esos eventos el rostro siempre confirmó el mismo nombre.
    SAFEVISION_ROSTRO_VERIFICAR_S."""
    return _env_float('SAFEVISION_ROSTRO_VERIFICAR_S', 0.0)


def rostro_escalas() -> list[int]:
    """Registro: anchos de rostro (px) a los que se reduce cada muestra para guardar huellas extra, como si
    la persona estuviera lejos de la cámara. Solo se usan los menores que el rostro original. Vacío = no
    se generan. SAFEVISION_ROSTRO_ESCALAS=96,64,48,32 (hasta el mínimo de la práctica)"""
    valores = []
    for parte in os.environ.get('SAFEVISION_ROSTRO_ESCALAS', '96,64,48,32').split(','):
        try:
            if int(parte) >= 16:
                valores.append(int(parte))
        except ValueError:
            pass
    return sorted(set(valores), reverse=True)


def rostro_usar_escalas() -> bool:
    """Comparar también con las huellas reducidas de cada muestra (si las tiene). 0 = solo la original,
    para comparar si ayudan. SAFEVISION_ROSTRO_USAR_ESCALAS."""
    return os.environ.get('SAFEVISION_ROSTRO_USAR_ESCALAS', '1').strip().lower() not in ('0', 'false', 'no')


def rostro_confirmaciones() -> int:
    """Durante la práctica: reconocimientos seguidos de la misma persona en un track antes de asignarle el
    nombre (cada intento es ~1 s). 1 = asigna con el primero. SAFEVISION_ROSTRO_CONFIRMACIONES."""
    return _env_int('SAFEVISION_ROSTRO_CONFIRMACIONES', 2)


def rostro_tamano_min() -> int:
    """Durante la práctica y en "Probar": ancho mínimo del rostro en píxeles para intentar reconocerlo
    (SFace necesita detalle suficiente). El registro de muestras usa la proporción, no los píxeles.
    Medido el 2026-11-28 con el video de la rutina guiada (Robin y Daniel, 640x360): 42-69 px 204/206
    aciertos, 30-39 px 93 % de aciertos, 20-29 px 40 %; ningún nombre equivocado en ningún tamaño (el resto
    queda sin identificar). Antes era 80 y descartaba rostros que se reconocen bien. SAFEVISION_ROSTRO_MIN_PX."""
    return _env_int('SAFEVISION_ROSTRO_MIN_PX', 32)


def rostro_piso_px() -> int:
    """Registro: piso de seguridad en píxeles. No juzga la calidad: el reconocedor reduce el rostro a
    112x112 y por debajo de esto no queda detalle para reconocer (p. ej. 10 % de una cámara 320x240 = 24 px).
    SAFEVISION_ROSTRO_PISO_PX."""
    return _env_int('SAFEVISION_ROSTRO_PISO_PX', 40)


def rostro_proporcion_min() -> float:
    """Registro: ancho mínimo del rostro como proporción del lado corto de la imagen (persona muy lejos).
    No depende de la resolución de la cámara. SAFEVISION_ROSTRO_PROPORCION_MIN."""
    return _env_float('SAFEVISION_ROSTRO_PROPORCION_MIN', 0.10)


def rostro_proporcion_max() -> float:
    """Registro: ancho máximo del rostro como proporción del lado corto de la imagen. Muy cerca, el rostro
    se corta y el detector pierde confianza (medido el 2026-11-26: rostro a ~460 px, puntaje 0.76-0.82).
    SAFEVISION_ROSTRO_PROPORCION_MAX."""
    return _env_float('SAFEVISION_ROSTRO_PROPORCION_MAX', 0.70)


def rostro_puntaje_min() -> float:
    """Facilidad de detección: confianza mínima del detector YuNet (0-1) para aceptar una muestra.
    0.70 desde el 2026-11-26 (antes 0.85): 5 muestras buenas del celular (reconocidas con similitud 0.94)
    daban 0.76-0.82. SAFEVISION_ROSTRO_PUNTAJE."""
    return _env_float('SAFEVISION_ROSTRO_PUNTAJE', 0.70)


def rostro_nitidez_min() -> float:
    """Varianza mínima del laplaciano del rostro alineado (112x112): menos = borroso.
    SAFEVISION_ROSTRO_NITIDEZ."""
    return _env_float('SAFEVISION_ROSTRO_NITIDEZ', 40.0)


def rostro_modo_prueba() -> bool:
    """Modo de prueba del registro: acepta cualquier muestra con al menos un rostro (el más grande) y
    guarda qué habría dicho el filtro normal, para calibrarlo después. SAFEVISION_ROSTRO_MODO_PRUEBA=1."""
    return os.environ.get('SAFEVISION_ROSTRO_MODO_PRUEBA', '0').strip().lower() in ('1', 'true', 'si', 'sí')


def rostro_otro_rostro_ratio() -> float:
    """Otro rostro en la imagen solo impide la muestra si su ancho es al menos esta proporción del rostro
    principal (alguien al lado). Las caras pequeñas del fondo se ignoran. SAFEVISION_ROSTRO_OTRO_RATIO."""
    return _env_float('SAFEVISION_ROSTRO_OTRO_RATIO', 0.6)


def rostro_muestras() -> int:
    """Muestras de rostro por persona que pide el registro. SAFEVISION_ROSTRO_MUESTRAS."""
    return _env_int('SAFEVISION_ROSTRO_MUESTRAS', 5)


def rostro_busqueda_segundos() -> float:
    """Durante la práctica: segundos en BUSCANDO antes de pasar a PERDIDO. SAFEVISION_ROSTRO_BUSQUEDA_S."""
    return _env_float('SAFEVISION_ROSTRO_BUSQUEDA_S', 15.0)


def practica_reanudar_minutos() -> float:
    """Al arrancar el servidor, una práctica que seguía en curso se retoma si estuvo apagado como mucho
    estos minutos (un reinicio). Si fue más, se cierra como interrumpida. 0 = nunca retomar.
    SAFEVISION_REANUDAR_MIN."""
    return max(0.0, _env_float('SAFEVISION_REANUDAR_MIN', 30.0))


def video_max_lado() -> int:
    """Lado máximo (px) con que se guardan los videos subidos como cámara: es la resolución que analiza el
    backend. 640 ahorraba CPU, pero los rostros quedaban de ~55 px a 1.5 m; con 1280, ~110 px (2026-11-29).
    SAFEVISION_VIDEO_MAX_LADO."""
    return max(320, _env_int('SAFEVISION_VIDEO_MAX_LADO', 1280))


def vista_max_lado() -> int:
    """Lado máximo (px) de las imágenes que se envían al navegador para ver la cámara. El análisis usa la
    imagen completa; la vista va reducida para que la transmisión sea fluida. 0 = sin reducir.
    SAFEVISION_VISTA_MAX_LADO."""
    return max(0, _env_int('SAFEVISION_VISTA_MAX_LADO', 640))


def personas_imgsz() -> int:
    """Tamaño de imagen con que YOLO busca personas (pose), aparte del EPP (SAFEVISION_IMGSZ, 480).
    Medido el 2026-11-29 con el video de la rutina (laboratorio con gente sentada al fondo): 480 -> 3.4
    personas por cuadro, 640 -> 4.6 (+35 %, sobre todo las del fondo) por ~170 ms más; 800/960 -> 5.3 a 2-3
    veces el costo. Múltiplo de 32. SAFEVISION_IMGSZ_PERSONAS."""
    valor = _env_int('SAFEVISION_IMGSZ_PERSONAS', 640)
    return max(320, valor - valor % 32)


def tracker_tipo() -> str:
    """Seguimiento de personas: 'bytetrack' (posición y movimiento) o 'botsort' (además la apariencia, para
    no intercambiar a dos personas que se cruzan). Se aplica al iniciar la práctica. SAFEVISION_TRACKER.
    Por defecto botsort: en las pruebas del 2026-11-29 cambió menos de número a las personas (29 tracks en vez
    de 41 en el mismo video) y los nombres equivocados bajaron al 1.4 %."""
    valor = os.environ.get('SAFEVISION_TRACKER', 'botsort').strip().lower()
    return valor if valor in ('bytetrack', 'botsort') else 'botsort'


def track_buffer_segundos() -> float:
    """Segundos que ByteTrack conserva un track perdido antes de darle otro número (oclusión corta).
    ByteTrack lo cuenta en análisis, no en segundos: se convierte con la frecuencia de análisis.
    SAFEVISION_TRACK_BUFFER_S."""
    return _env_float('SAFEVISION_TRACK_BUFFER_S', 10.0)


# --- Notificaciones por Telegram (app/core/notificaciones.py) ---------------------------------------

def _env_bool(name: str, default: bool) -> bool:
    valor = os.environ.get(name)
    if valor is None or not valor.strip():
        return default
    return valor.strip().lower() in ('1', 'true', 'si', 'sí', 'yes')


def telegram_token() -> str:
    """Token del bot (de @BotFather). Nunca se escribe en el código ni se devuelve por la API."""
    return os.environ.get('TELEGRAM_BOT_TOKEN', '').strip()


def telegram_activo() -> bool:
    """TELEGRAM_ACTIVO=true y con token: se envían avisos. Si no, el sistema funciona igual sin enviar nada."""
    return _env_bool('TELEGRAM_ACTIVO', False) and bool(telegram_token())


def telegram_chat_admin() -> str:
    """Chat del administrador: recibe las alertas sin validar pasado el plazo (SAFEVISION_ESCALAR_MIN)."""
    return os.environ.get('TELEGRAM_CHAT_ADMIN', '').strip()


def telegram_incluir_nombre() -> bool:
    """Incluir el nombre de la persona identificada en los mensajes (false por defecto: privacidad)."""
    return _env_bool('TELEGRAM_INCLUIR_NOMBRE', False)


def telegram_antigua_minutos() -> float:
    """Una alerta sin validar se avisa al administrador solo si tiene menos de estos minutos: más antigua ya
    no se avisa (p. ej. tras un apagón o al activar Telegram, no llega una avalancha de avisos viejos).
    TELEGRAM_ANTIGUA_MIN, 5 por defecto (el aviso sale al minuto y se revisa cada 15 s)."""
    return max(0.5, _env_float('TELEGRAM_ANTIGUA_MIN', 5.0))


def telegram_agrupar_segundos() -> float:
    """Mínimo entre dos mensajes de alertas al mismo laboratorio: las alertas seguidas se agrupan en un
    solo mensaje (Telegram limita los mensajes por minuto en un grupo). TELEGRAM_AGRUPAR_SEG, 30."""
    return max(1.0, _env_float('TELEGRAM_AGRUPAR_SEG', 30.0))
