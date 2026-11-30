"""Probar el reconocimiento con una imagen: candidatas según el laboratorio y resultado por rostro."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.core import config
from app.core.bitacora import registrar
from app.core.permisos import allowed_workshop_ids
from app.modules.ai_vision import rostros
from app.modules.reglas_lab import models

from .muestras import con_modelos, registrar_captura, servicio_de_rostros


def candidatos(db: Session, workshop_ids: set[int] | None, usar_escalas: bool | None = None) -> list[tuple[int, object]]:
    """Huellas de personas activas y con consentimiento (de esos laboratorios; None = todas)."""
    query = (db.query(models.PersonaRostro.persona_id, models.PersonaRostro.embedding, models.PersonaRostro.escalas)
             .join(models.Persona, models.Persona.id == models.PersonaRostro.persona_id)
             .filter(models.Persona.is_active.is_(True), models.Persona.consentimiento.is_(True)))
    if workshop_ids is not None:
        miembros = db.query(models.PersonaLaboratorio.persona_id).filter(
            models.PersonaLaboratorio.workshop_id.in_(workshop_ids or {-1}))
        query = query.filter(models.Persona.id.in_(miembros))
    return [(row.persona_id, rostros.huella_muestra(row.embedding, row.escalas, usar_escalas)) for row in query.all()]


def probar_imagen(db: Session, frame, current_user, origen: str) -> dict:
    """`origen`: 'navegador' o el id de la cámara. Cada intento queda en lab_rostro_capturas (tipo PRUEBA)."""
    servicio = servicio_de_rostros()
    lista = con_modelos(servicio.detectar_rostros, frame)
    umbral = config.rostro_umbral()
    base = {'reconocido': False, 'persona': None, 'similitud': None, 'umbral': umbral, 'rostros': len(lista)}

    def fin(respuesta: dict, rostro=None, reconocida_id=None, similitud=None) -> dict:
        registrar_captura(db, current_user, 'PRUEBA', origen, frame, rostro=rostro, rostros_detectados=len(lista),
                           aceptada=bool(respuesta.get('reconocido')), motivo=respuesta.get('motivo'),
                           reconocida_id=reconocida_id, similitud=similitud)
        return respuesta

    if not lista:
        return fin({**base, 'motivo': 'No se detectó ningún rostro'})
    rostro = lista[0]  # el más grande
    minimo = config.rostro_tamano_min()
    if rostro.ancho < minimo and not config.rostro_modo_prueba():
        return fin({**base, 'motivo': f'El rostro es muy pequeño ({rostro.ancho:.0f} px, mínimo {minimo} px)'}, rostro)
    base['ancho_px'] = round(rostro.ancho, 1)
    huella = con_modelos(servicio.huella, frame, rostro)
    registradas = candidatos(db, allowed_workshop_ids(current_user))
    if not registradas:
        return fin({**base, 'motivo': 'No hay personas con muestras de rostro registradas'}, rostro)
    # Puntaje de la más parecida y de la segunda aunque no lleguen al umbral (para calibrar).
    lista = rostros.puntajes(huella, registradas)
    mejor = lista[0] if lista else None
    persona = db.get(models.Persona, mejor[0]) if mejor else None
    reconocido = rostros.decidir(lista) is not None
    margen_min = config.rostro_margen()
    motivo_no = 'Nadie supera el umbral de similitud'
    if mejor and mejor[1] >= umbral and not reconocido:
        segunda = db.get(models.Persona, lista[1][0])
        motivo_no = (f'Se parece casi igual a {persona.nombres} ({mejor[1]:.3f}) y a '
                     f'{segunda.nombres if segunda else "otra persona"} ({lista[1][1]:.3f}); '
                     f'margen mínimo {margen_min:.2f}')
    base['margen_min'] = margen_min
    base['segunda_similitud'] = round(lista[1][1], 3) if len(lista) > 1 else None
    # Para ver si los perfiles por tamaño ayudan: el mismo rostro comparado solo con las muestras originales.
    base['sin_escalas'] = None
    if config.rostro_usar_escalas():
        sin = rostros.puntajes(huella, candidatos(db, allowed_workshop_ids(current_user), usar_escalas=False))
        if sin:
            primera = db.get(models.Persona, sin[0][0])
            base['sin_escalas'] = {
                'persona': primera.nombres if primera else None,
                'similitud': round(sin[0][1], 3),
                'segunda_similitud': round(sin[1][1], 3) if len(sin) > 1 else None,
                'reconocido': rostros.decidir(sin) is not None,
            }
    etiqueta = 'navegador' if origen == 'navegador' else f'cámara {origen}'
    registrar(db, current_user, 'PROBAR_RECONOCIMIENTO', 'personas',
              f'Prueba de reconocimiento ({etiqueta}): '
              + (f'{persona.nombres}, similitud {mejor[1]:.3f}' if reconocido else 'sin identificar'))
    fin({'reconocido': reconocido, 'motivo': None if reconocido else motivo_no},
        rostro, reconocida_id=persona.id if persona else None, similitud=mejor[1] if mejor else None)
    return {
        **base,
        'reconocido': reconocido,
        'persona': {'id': persona.id, 'nombres': persona.nombres, 'tipo': persona.tipo} if reconocido else None,
        'similitud': round(mejor[1], 3) if mejor else None,
        'mas_parecida': persona.nombres if persona and not reconocido else None,
        'motivo': None if reconocido else motivo_no,
    }
