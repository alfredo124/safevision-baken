"""Preparación de la base al arrancar el servidor (app/main.py llama a initialize_reglas_lab).

- Crea las tablas que falten y añade las columnas nuevas a bases creadas por versiones anteriores
  (create_all no modifica tablas existentes).
- Copia nombres en incidencias antiguas y cierra como INTERRUMPIDA las prácticas que quedaron abiertas.
- Carga el catálogo de EPP inicial y, solo la primera vez, dos laboratorios de ejemplo.
"""
from datetime import datetime

from sqlalchemy.orm import Session

from app.core.database import Base, SessionLocal, add_missing_columns, engine
from app.modules.ai_vision.models import Camera
from app.modules.reglas_lab.models import SafetyEquipment, Workshop, WorkshopCamera, WorkshopEquipmentRule


DEFAULT_EQUIPMENT = [
    {'id': 'casco', 'name': 'Casco de Seguridad', 'slot': 'cabeza', 'icon': '🪖', 'missing_code': 'ERR-EPP-01', 'missing_description': 'Ausencia de casco en zona de riesgo de caída de objetos', 'impact': 'CRÍTICO', 'model_class': None},
    {'id': 'lentes', 'name': 'Lentes de Protección', 'slot': 'ojos', 'icon': '🥽', 'missing_code': 'ERR-EPP-02', 'missing_description': 'Uso omitido o inadecuado de lentes protectores antiproyección', 'impact': 'ALTO', 'model_class': 'goggles'},
    {'id': 'chaleco', 'name': 'Chaleco / Mandil', 'slot': 'cuerpo', 'icon': '🦺', 'missing_code': 'ERR-EPP-03', 'missing_description': 'Falta de indumentaria de alta visibilidad o mandil protector', 'impact': 'MEDIO', 'model_class': 'lab_coat'},
    {'id': 'arnes', 'name': 'Arnés anticaídas', 'slot': 'cuerpo', 'icon': '🪢', 'missing_code': 'ERR-EPP-04', 'missing_description': 'Operación en altura sin línea de vida o arnés normado', 'impact': 'CRÍTICO', 'model_class': None},
    {'id': 'guantes', 'name': 'Guantes Industriales', 'slot': 'manos', 'icon': '🧤', 'missing_code': 'ERR-EPP-05', 'missing_description': 'Manipulación de insumos químicos/térmicos sin guantes', 'impact': 'ALTO', 'model_class': 'gloves'},
    {'id': 'botas', 'name': 'Botas de Seguridad', 'slot': 'pies', 'icon': '🥾', 'missing_code': 'ERR-EPP-06', 'missing_description': 'Ingreso con calzado no normado o punta de acero', 'impact': 'MEDIO', 'model_class': None},
    # Sin detector: se muestra como "Requerido, verificación manual" y nunca genera alertas.
    {'id': 'vestimenta', 'name': 'Vestimenta adicional (zapatos cerrados, pantalón largo, cabello recogido)', 'slot': 'general', 'icon': '👞', 'missing_code': 'ERR-EPP-07', 'missing_description': 'Ingreso sin zapatos cerrados, pantalón largo o con el cabello suelto', 'impact': 'ALTO', 'model_class': None},
]


def snapshot_incident_names(db) -> int:
    """Incidencias anteriores sin nombres guardados: se copian los actuales (los mejores disponibles)."""
    from app.modules.ai_vision.models import Camera
    from app.modules.reglas_lab.models import Incident

    pending = db.query(Incident).filter(Incident.camera_name.is_(None) | Incident.workshop_name.is_(None)).all()
    for incident in pending:
        camera = db.query(Camera).filter_by(id=incident.camera_id).first()
        workshop = db.query(Workshop).filter_by(id=incident.workshop_id).first()
        incident.camera_name = incident.camera_name or (camera.name if camera else f'Cámara {incident.camera_id}')
        incident.workshop_name = incident.workshop_name or (workshop.name if workshop else f'Taller {incident.workshop_id}')
        incident.laboratory_type = incident.laboratory_type or (workshop.laboratory_type if workshop else None)
    if pending:
        db.commit()
    return len(pending)


def migrar_diagnosticos_de_rostros(db) -> int:
    """Una versión de prueba guardaba las medidas en lab_persona_rostros.diagnostico (JSON). Se copian a
    lab_rostro_capturas una sola vez (las que aún no tienen registro); la columna vieja queda sin uso."""
    import json

    from sqlalchemy import inspect, text

    from app.modules.reglas_lab.models import RostroCaptura

    if 'diagnostico' not in {c['name'] for c in inspect(engine).get_columns('lab_persona_rostros')}:
        return 0
    ya = {row[0] for row in db.query(RostroCaptura.rostro_id).filter(RostroCaptura.rostro_id.isnot(None)).all()}
    filas = db.execute(text('SELECT id, persona_id, origen, diagnostico, created_at FROM lab_persona_rostros '
                            'WHERE diagnostico IS NOT NULL')).all()
    nuevas = 0
    for fila in filas:
        if fila.id in ya:
            continue
        datos = json.loads(fila.diagnostico) if isinstance(fila.diagnostico, str) else (fila.diagnostico or {})
        camara = fila.origen != 'navegador'
        db.add(RostroCaptura(
            tipo='MUESTRA', persona_id=fila.persona_id, rostro_id=fila.id,
            origen='CAMARA' if camara else 'NAVEGADOR', camera_id=int(fila.origen) if camara and fila.origen.isdigit() else None,
            rostros=datos.get('rostros') or 0, rostro_ancho_px=datos.get('ancho_px'), puntaje=datos.get('puntaje'),
            nitidez=datos.get('nitidez'), aceptada=True, motivo_normal=datos.get('motivo_normal'),
            modo_prueba=bool(datos.get('modo_prueba')),
            created_at=fila.created_at if not isinstance(fila.created_at, str) else datetime.fromisoformat(fila.created_at),
        ))
        nuevas += 1
    if nuevas:
        db.commit()
    return nuevas


_por_reanudar: list[tuple[int, str]] = []
_apagado_desde: float | None = None


def reanudar_practicas_en_segundo_plano() -> None:
    """Retoma el análisis de las prácticas que seguían en curso (cargar los modelos tarda: sin bloquear)."""
    import threading
    pendientes, desde = list(_por_reanudar), _apagado_desde
    _por_reanudar.clear()
    if not pendientes:
        return

    def trabajo():
        import logging
        from datetime import datetime
        from app.core.bitacora import registrar
        from app.modules.reglas_lab.practicas import monitoreo
        for workshop_id, code in pendientes:
            try:
                with SessionLocal() as db:
                    monitoreo.start_workshop(db, workshop_id)
                    hueco = (f'; sin análisis entre {datetime.fromtimestamp(desde):%H:%M:%S} y {datetime.now():%H:%M:%S}'
                             if desde else '')
                    registrar(db, None, 'REANUDAR_PRACTICA', 'practicas',
                              f'{code}: retomada al reiniciar el servidor{hueco}', usuario_nombre='Sistema')
            except Exception:  # noqa: BLE001  un laboratorio con problemas no frena a los demás
                logging.getLogger(__name__).exception('No se pudo retomar la práctica %s', code)

    threading.Thread(target=trabajo, daemon=True, name='reanudar-practicas').start()


def completar_laboratorios_de_personas(db) -> None:
    """Cada persona participa al menos en el laboratorio donde se registró (lab_persona_laboratorios)."""
    from app.modules.reglas_lab import models
    existentes = {(m.persona_id, m.workshop_id) for m in db.query(models.PersonaLaboratorio)}
    nuevas = [models.PersonaLaboratorio(persona_id=p.id, workshop_id=p.workshop_id, added_at=p.created_at)
              for p in db.query(models.Persona).filter(models.Persona.workshop_id.isnot(None))
              if (p.id, p.workshop_id) not in existentes]
    if nuevas:
        db.add_all(nuevas)
        db.commit()


def initialize_reglas_lab() -> None:
    from app.modules.reglas_lab import models  # Registra todas las tablas del módulo en los metadatos compartidos.

    Base.metadata.create_all(bind=engine)
    add_missing_columns('lab_workshop_equipment_rules', {
        'rule_code': 'VARCHAR(40)', 'severity': 'VARCHAR(20)',
        'protocol_id': 'INTEGER', 'source_page': 'INTEGER', 'source_text': 'VARCHAR(1000)',
    })
    add_missing_columns('lab_incident_faults', {'detail': 'VARCHAR(40)', 'practice_rule_id': 'INTEGER'})
    add_missing_columns('lab_workshops', {'campus_id': 'INTEGER', 'telegram_chat_id': 'VARCHAR(64)'})
    add_missing_columns('users', {'workshop_id': 'INTEGER', 'telegram_chat_id': 'VARCHAR(64)'})
    add_missing_columns('activity_logs', {'user_name': 'VARCHAR(120)', 'description': 'VARCHAR(500)'})
    add_missing_columns('lab_practice_sessions', {'rules_snapshot': 'JSON'})
    add_missing_columns('lab_persona_rostros', {'escalas': 'BLOB'})
    add_missing_columns('lab_reports', {'fingerprint_version': 'INTEGER'})
    add_missing_columns('lab_practice_rules', {'protocol_version': 'VARCHAR(40)'})
    add_missing_columns('lab_incidents', {
        'rule_code': 'VARCHAR(40)', 'capture_path': 'VARCHAR(300)',
        'reviewed_by': 'INTEGER', 'reviewed_at': 'DATETIME', 'review_reason': 'VARCHAR(300)',
        'action_taken': 'VARCHAR(30)', 'track_id': 'INTEGER',
        'camera_name': 'VARCHAR(120)', 'workshop_name': 'VARCHAR(120)', 'laboratory_type': 'VARCHAR(20)',
        'session_id': 'INTEGER',
        'persona_id': 'INTEGER', 'persona_nombre': 'VARCHAR(160)', 'identidad_metodo': 'VARCHAR(20)',
        'similitud': 'FLOAT', 'practice_rule_id': 'INTEGER', 'telegram_escalado_en': 'DATETIME',
    })
    with SessionLocal() as db:
        snapshot_incident_names(db)
        # Prácticas anteriores a la tabla de reglas: sus reglas salen de la copia JSON y se enlazan sus faltas.
        from app.modules.reglas_lab.practicas.sesiones import completar_reglas_de_practicas
        completar_reglas_de_practicas(db)
        completar_laboratorios_de_personas(db)
        migrar_diagnosticos_de_rostros(db)
        # El análisis vive en memoria: una práctica abierta al apagar el servidor se retoma si fue un
        # reinicio corto (solo el botón la finaliza); si estuvo apagado mucho tiempo, se cierra.
        from app.core import latido
        from app.modules.reglas_lab.practicas.sesiones import preparar_reanudacion
        global _por_reanudar, _apagado_desde
        _apagado_desde = latido.leer()
        import os
        retomar = os.environ.get('SAFEVISION_REANUDAR', '1') != '0'  # las pruebas no retoman (sin modelos)
        _por_reanudar = [(s.workshop_id, s.code)
                         for s in preparar_reanudacion(db, _apagado_desde, max_minutos=None if retomar else 0)]
        # Solo se añaden los equipos que faltan; los existentes no se modifican.
        existing = {row.id for row in db.query(SafetyEquipment.id).all()}
        missing = [equipment for equipment in DEFAULT_EQUIPMENT if equipment['id'] not in existing]
        if missing:
            db.add_all(SafetyEquipment(**equipment) for equipment in missing)
            db.commit()

        if db.query(Workshop).count() == 0:
            welding = Workshop(
                name='Taller de Soldadura',
                laboratory_type='FISICA',
                description='Área de trabajo con procesos de soldadura y maquinaria.',
            )
            chemistry = Workshop(
                name='Laboratorio de Química',
                laboratory_type='QUIMICA',
                description='Área de prácticas y manipulación de reactivos químicos.',
            )
            db.add_all([welding, chemistry])
            db.flush()

            workshops_by_area = {'FISICA': welding, 'QUIMICA': chemistry}
            cameras = db.query(Camera).filter(Camera.is_active.is_(True)).all()
            db.add_all(
                WorkshopCamera(workshop_id=workshops_by_area[camera.laboratory_type].id, camera_id=camera.id)
                for camera in cameras
                if camera.laboratory_type in workshops_by_area
            )

            required_by_workshop = {
                welding.id: {'casco', 'lentes', 'chaleco', 'guantes', 'botas'},
                chemistry.id: {'lentes', 'chaleco', 'guantes', 'botas'},
            }
            db.add_all(
                WorkshopEquipmentRule(workshop_id=workshop_id, equipment_id=equipment_id, is_required=True)
                for workshop_id, equipment_ids in required_by_workshop.items()
                for equipment_id in equipment_ids
            )
            db.commit()