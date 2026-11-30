"""Textos de los mensajes de Telegram. Solo texto: nunca capturas ni rostros, y el nombre de la persona solo
con TELEGRAM_INCLUIR_NOMBRE=true."""
from __future__ import annotations

from datetime import datetime, timezone

from app.core import config


def hora(valor: datetime | None) -> str:
    """HH:MM en la hora local del servidor."""
    if valor is None:
        return '--:--'
    if valor.tzinfo is None:
        valor = valor.replace(tzinfo=timezone.utc)
    return f'{valor.astimezone():%H:%M}'


def faltas(db, incident) -> list[str]:
    """EPP que faltan en la alerta, sin repetir («Guantes», «Lentes (mal puesto)»)."""
    from app.modules.reglas_lab import models
    nombres = dict(db.query(models.SafetyEquipment.id, models.SafetyEquipment.name).all())
    registros = (db.query(models.IncidentFault).filter_by(incident_id=incident.id)
                 .order_by(models.IncidentFault.detected_at, models.IncidentFault.id).all())
    salida: list[str] = []
    for falta in registros or [None]:
        equipo = falta.equipment_id if falta else incident.equipment_id
        nombre = nombres.get(equipo, equipo) if equipo else incident.title
        if falta is not None and falta.detail:
            nombre = f'{nombre} (mal puesto)'
        if nombre and nombre not in salida:
            salida.append(nombre)
    return salida


def gravedad(db, incident) -> str:
    """La gravedad más alta entre las faltas de la alerta."""
    from app.modules.reglas_lab import models
    from app.modules.reglas_lab.incidencias.servicio import SEVERITY_ORDER
    gravedades = ([f.severity for f in db.query(models.IncidentFault).filter_by(incident_id=incident.id)]
                  or [incident.severity])
    return max(gravedades, key=lambda g: SEVERITY_ORDER.get(g, 0))


def texto_alerta(db, incident) -> str:
    """«⚠️ INC-00123 · Laboratorio de Química · Cámara Mesa 2 / Faltan: Guantes, Lentes · Gravedad: ALTO · 16:42»"""
    lineas = [f'⚠️ {incident.code} · {incident.workshop_name or "Laboratorio"} · {incident.camera_name or "Cámara"}',
              f'Faltan: {", ".join(faltas(db, incident))} · Gravedad: {gravedad(db, incident)} · {hora(incident.occurred_at)}']
    if config.telegram_incluir_nombre() and incident.persona_nombre:
        lineas.append(f'Persona: {incident.persona_nombre}')
    return '\n'.join(lineas)


def texto_alertas(db, incidents: list) -> str:
    """Una alerta: su texto. Varias del mismo laboratorio: un solo mensaje con una línea por alerta."""
    if len(incidents) == 1:
        return texto_alerta(db, incidents[0]) + '\nValide la alerta en SafeVision.'
    lineas = [f'⚠️ {len(incidents)} alertas nuevas · {incidents[0].workshop_name or "Laboratorio"}']
    for incident in incidents:
        linea = (f'• {incident.code} · {incident.camera_name or "Cámara"} · {", ".join(faltas(db, incident))}'
                 f' · {gravedad(db, incident)} · {hora(incident.occurred_at)}')
        if config.telegram_incluir_nombre() and incident.persona_nombre:
            linea += f' · {incident.persona_nombre}'
        lineas.append(linea)
    lineas.append('Valide las alertas en SafeVision.')
    return '\n'.join(lineas)


def texto_sin_validar(alertas: list) -> str:
    """Aviso en privado de las alertas que siguen sin validar pasado el plazo."""
    from app.modules.reglas_lab.incidencias.servicio import escalation_seconds
    minutos = max(1, round(escalation_seconds() / 60))
    lineas = [f'⏰ {len(alertas)} alertas sin validar hace más de {minutos} min:' if len(alertas) > 1
              else f'⏰ Alerta sin validar hace más de {minutos} min:']
    lineas += [f'• {i.code} · {i.workshop_name or "Laboratorio"} · {hora(i.occurred_at)}' for i in alertas]
    lineas.append('Revise la validación en SafeVision.')
    return '\n'.join(lineas)


def texto_practica(nombre_laboratorio: str, iniciada: bool, codigo: str, usuario: str | None) -> str:
    """«▶️ Práctica iniciada · Laboratorio de Química · 10:05 / SES-… · Ana»"""
    titulo = '▶️ Práctica iniciada' if iniciada else '⏹️ Práctica finalizada'
    return (f'{titulo} · {nombre_laboratorio} · {hora(datetime.now(timezone.utc))}\n'
            f'{codigo}' + (f' · {usuario}' if usuario else ''))
