"""Cliente de la API de Telegram: envía un mensaje (sendMessage) con timeout y un reintento.

Solo usa la biblioteca estándar (urllib). Nunca lanza excepciones: devuelve si llegó y el error legible.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request

from app.core import config


class ClienteTelegram:
    """Habla con el bot configurado en TELEGRAM_BOT_TOKEN (.env)."""

    API = 'https://api.telegram.org'
    TIMEOUT_S = 5
    ESPERA_REINTENTO_S = 1

    def _post(self, token: str, chat_id: str, texto: str) -> tuple[bool, str | None]:
        """Una llamada a sendMessage. Devuelve (llegó, error legible)."""
        datos = urllib.parse.urlencode({'chat_id': chat_id, 'text': texto,
                                        'disable_web_page_preview': 'true'}).encode()
        pedido = urllib.request.Request(f'{self.API}/bot{token}/sendMessage', data=datos, method='POST')
        try:
            with urllib.request.urlopen(pedido, timeout=self.TIMEOUT_S) as respuesta:
                cuerpo = json.loads(respuesta.read().decode('utf-8') or '{}')
            return (True, None) if cuerpo.get('ok') else (False, str(cuerpo.get('description') or 'Respuesta no válida'))
        except urllib.error.HTTPError as error:  # Telegram explica el problema en el cuerpo (chat no encontrado, etc.)
            try:
                detalle = json.loads(error.read().decode('utf-8')).get('description')
            except Exception:  # noqa: BLE001
                detalle = None
            return False, f'HTTP {error.code}: {detalle or error.reason}'
        except Exception as error:  # noqa: BLE001  sin internet, timeout, DNS...
            return False, f'{type(error).__name__}: {error}'

    def enviar(self, chat_id: str, texto: str) -> tuple[bool, str | None, int]:
        """Envía con un reintento. Devuelve (llegó, error, intentos)."""
        token = config.telegram_token()
        if not token:
            return False, 'Falta TELEGRAM_BOT_TOKEN', 0
        ok, error = self._post(token, chat_id, texto)
        if ok:
            return True, None, 1
        time.sleep(self.ESPERA_REINTENTO_S)
        ok, error = self._post(token, chat_id, texto)
        return ok, error, 2


cliente = ClienteTelegram()
