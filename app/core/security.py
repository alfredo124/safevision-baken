from datetime import datetime, timedelta, timezone
from typing import Optional
from jose import jwt
import bcrypt

SECRET_KEY = 'SUPER_SECRET_KEY_CAMBIAME_EN_PRODUCCION'
ALGORITHM = 'HS256'

# Duración de la sesión. Una práctica dura varias horas: con 30 minutos la sesión vencía a mitad de la
# práctica. Por defecto 10 horas (una jornada); SAFEVISION_SESION_HORAS permite otro valor.
def _horas_de_sesion() -> float:
    import os
    try:
        return max(0.25, float(os.environ.get('SAFEVISION_SESION_HORAS', '10')))
    except ValueError:
        return 10.0


ACCESS_TOKEN_EXPIRE_MINUTES = round(_horas_de_sesion() * 60)

def get_password_hash(password: str) -> str:
    pwd_bytes = password.encode('utf-8')
    salt = bcrypt.gensalt()
    hashed = bcrypt.hashpw(pwd_bytes, salt)
    return hashed.decode('utf-8')

def verify_password(plain_password, hashed_password):
    return bcrypt.checkpw(plain_password.encode('utf-8'), hashed_password.encode('utf-8'))

def create_access_token(data: dict, expires_delta: Optional[timedelta] = None):
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode.update({'exp': expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
