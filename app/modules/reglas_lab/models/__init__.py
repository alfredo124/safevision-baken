"""Tablas de reglas_lab (SQLAlchemy), una por archivo según el módulo al que pertenecen.

Se usan como models.Workshop, models.Incident, etc. Importar este paquete registra todas las tablas.
Las columnas nuevas de bases ya existentes se agregan al arrancar (inicializacion.py).
"""
from .incidencias import Incident, IncidentFault
from .laboratorios import Campus, SafetyEquipment, Workshop, WorkshopCamera, WorkshopEquipmentRule, WorkshopProtocol
from .notificaciones import Notificacion
from .personas import Persona, PersonaLaboratorio, PersonaRostro, RostroCaptura
from .practicas import PracticeCheck, PracticeParticipant, PracticeRule, PracticeSession
from .reportes import IssuedReport

__all__ = [
    'Campus',
    'Incident',
    'IncidentFault',
    'IssuedReport',
    'Notificacion',
    'Persona',
    'PersonaLaboratorio',
    'PersonaRostro',
    'PracticeCheck',
    'PracticeParticipant',
    'PracticeRule',
    'PracticeSession',
    'RostroCaptura',
    'SafetyEquipment',
    'Workshop',
    'WorkshopCamera',
    'WorkshopEquipmentRule',
    'WorkshopProtocol',
]
