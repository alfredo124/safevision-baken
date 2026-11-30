"""Cola de envíos a Telegram y su registro en lab_notificaciones (Bitácora > Notificaciones).

Los avisos automáticos se encolan y los envía un hilo propio: nunca frenan el análisis de video ni lanzan
excepciones. El mensaje de prueba se envía en el momento (enviar_ahora) para mostrar en pantalla si llegó.
"""
from __future__ import annotations

import logging
import queue
import threading
import time

from app.core import config

from .telegram import cliente

logger = logging.getLogger(__name__)

LIMITE_TEXTO = 4000  # Telegram admite 4096 caracteres por mensaje


def registrar_envio(tipo: str, destino: str, chat_id: str, texto: str, workshop_id: int | None,
                    codigos: list[str] | None, ok: bool, error: str | None, intentos: int) -> None:
    """Guarda el envío en lab_notificaciones. Si falla, solo se anota en el log."""
    try:
        from app.core.database import SessionLocal
        from app.modules.reglas_lab import models
        with SessionLocal() as db:
            db.add(models.Notificacion(
                tipo=tipo, destino=destino, chat_id=str(chat_id)[:64], workshop_id=workshop_id,
                codigos=', '.join(codigos)[:500] if codigos else None, texto=texto[:LIMITE_TEXTO],
                enviado=ok, intentos=intentos, error=(error or '')[:300] or None))
            db.commit()
    except Exception:  # noqa: BLE001
        logger.exception('No se pudo registrar la notificación de Telegram.')


class ColaDeEnvios:
    """Envía los mensajes de uno en uno en un hilo propio, que se crea al primer envío."""

    def __init__(self):
        self._cola: queue.Queue = queue.Queue()
        self._hilo: threading.Thread | None = None
        self._lock = threading.Lock()

    def enviar_ahora(self, chat_id: str, texto: str, *, tipo: str = 'PRUEBA', destino: str = 'LABORATORIO',
                     workshop_id: int | None = None, codigos: list[str] | None = None) -> tuple[bool, str | None]:
        """Envía en este hilo (con un reintento) y registra el resultado."""
        texto = texto[:LIMITE_TEXTO]
        ok, error, intentos = cliente.enviar(str(chat_id), texto)
        if not ok:
            logger.warning('Telegram: no se pudo enviar a %s (%s intento(s)): %s', chat_id, intentos, error)
        registrar_envio(tipo, destino, str(chat_id), texto, workshop_id, codigos, ok, error, intentos)
        return ok, error

    def encolar(self, chat_id: str | None, texto: str, **datos) -> bool:
        """Encola el mensaje y vuelve enseguida. Devuelve False si no se encoló: Telegram apagado, sin token o
        sin chat."""
        if not chat_id or not config.telegram_activo():
            return False
        with self._lock:
            if self._hilo is None or not self._hilo.is_alive():
                self._hilo = threading.Thread(target=self._trabajar, daemon=True, name='telegram-envio')
                self._hilo.start()
        self._cola.put(((str(chat_id), texto), datos))
        return True

    def esperar(self, timeout: float = 10.0) -> None:
        """Espera a que la cola termine (pruebas y apagado ordenado)."""
        limite = time.time() + timeout
        while self._cola.unfinished_tasks and time.time() < limite:
            time.sleep(0.02)

    def _trabajar(self) -> None:
        while True:
            tarea = self._cola.get()
            try:
                self.enviar_ahora(*tarea[0], **tarea[1])
            except Exception:  # noqa: BLE001  un envío fallido nunca detiene la cola
                logger.exception('Telegram: error inesperado al enviar.')
            finally:
                self._cola.task_done()


cola = ColaDeEnvios()
enviar_ahora = cola.enviar_ahora
enviar_telegram = cola.encolar
esperar_envios = cola.esperar
