"""Parámetros ajustables del reconocimiento durante la práctica (tiempos de búsqueda, intentos, distancias)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ConfigIdentidad:
    busqueda_segundos: float = 15.0
    # Un track que falta menos de esto (un cuadro sin detección) no pasa a BUSCANDO.
    gracia_segundos: float = 1.0
    intentos_por_segundo: float = 2.0
    segundos_entre_intentos: float = 1.0
    # Reasociación por posición: distancia entre centros, relativa a la altura de la persona perdida.
    distancia_posicion: float = 0.6
    # Solo poco después de perderla: es un corte del seguimiento y la persona reaparece donde estaba.
    posicion_segundos: float = 5.0
    # Descarte ("probable"): el único track nuevo es la persona buscada. Desactivado: en la prueba del
    # 2026-11-28 dio el nombre a otra persona (quien se perdió seguía en la sala, oculta).
    probable: bool = False
    # Verificación por eventos: una vez asignado, el nombre no se vuelve a comparar salvo tras un evento
    # que puede confundir al seguimiento: dos cajas que se cruzan (al separarse), un track que reaparece o
    # un nombre dado sin rostro (posición). Entonces se mira el rostro cada `verificacion_intervalo` s hasta
    # confirmarlo o corregirlo, como mucho `verificacion_intentos` veces (sin rostro visible se mantiene).
    # Si `confirmaciones_correccion` veces seguidas dice con seguridad que es otra persona, se corrige; si dos
    # personas se intercambiaron los tracks al cruzarse, se intercambian los nombres.
    verificacion_intervalo: float = 1.0
    verificacion_intentos: int = 10
    # Cruce: dos cajas se solapan en al menos esta fracción del área de la menor.
    cruce_solape: float = 0.2
    # Además, verificación periódica cada tantos segundos (0 = solo por eventos).
    verificar_segundos: float = 0.0
    # Cupo propio de la verificación (no lo agotan las personas lejanas sin rostro reconocible).
    verificaciones_por_segundo: float = 1.0
    # Espera creciente con un track que no muestra un rostro reconocible: se duplica hasta este máximo.
    espera_max_segundos: float = 8.0
    confirmaciones_correccion: int = 2
    # Reconocimientos seguidos de la misma persona en un track antes de asignarla (un acierto suelto
    # con un rostro pequeño o borroso no basta). Otra persona reinicia la cuenta.
    confirmaciones: int = 1
    # Salida de la cámara: el track se perdió a menos de esta fracción del borde, o falta hace más de
    # buffer_segundos (lo que el seguimiento conserva un track perdido).
    borde: float = 0.04
    buffer_segundos: float = 10.0
