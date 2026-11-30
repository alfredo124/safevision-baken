"""Raíz del proyecto, lectura del archivo .env y lectura de variables numéricas o de sí/no con un valor
por defecto."""

import os
from pathlib import Path


# Raíz del backend (carpeta safevison_baken): videos, modelos, certificados y .env cuelgan de aquí.
# Definida solo aquí: así mover un archivo de carpeta no cambia adónde apunta.
PROJECT_ROOT = Path(__file__).resolve().parents[3]
ENV_FILE = PROJECT_ROOT / '.env'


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


def env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def env_bool(name: str, default: bool) -> bool:
    valor = os.environ.get(name)
    if valor is None or not valor.strip():
        return default
    return valor.strip().lower() in ('1', 'true', 'si', 'sí', 'yes')
