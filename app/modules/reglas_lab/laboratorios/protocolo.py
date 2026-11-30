"""Lectura del protocolo (reglamento) de un laboratorio en PDF: propone las reglas de EPP.

Solo propone: el encargado revisa la lista, corrige códigos o gravedades, añade a mano lo que no se detectó y
recién entonces se guarda (PUT /workshops/{id}/configuration con `rules`). El PDF no se guarda.

Cómo deduce las reglas (sin IA, reglas simples y explicables):
  1. Texto por página (pypdf). Un PDF escaneado (imagen) no tiene texto: se avisa.
  2. Secciones numeradas ("2. Equipo de Protección Personal (EPP)") y, dentro, apartados: "Etiqueta: texto"
     o párrafos. La sección de EPP es la que habla de protección, EPP, indumentaria o vestimenta.
  3. Cada apartado se asocia al EPP del catálogo cuyas palabras clave aparecen en su etiqueta (o en su texto,
     si está en la sección de EPP). Ej.: "Bata de laboratorio" -> chaleco/mandil; "Gafas" -> lentes.
  4. Código: prefijo del área + sección + número del apartado (RLQ-2.3 = Química, sección 2, apartado 3).
  5. Gravedad: la de "Faltas ..." que mencione el EPP (leve MEDIO, grave ALTO, muy grave CRÍTICO); si no, la
     del catálogo.
Lo que la sección de EPP exige y no corresponde a ningún EPP del catálogo vuelve en `sin_asignar`, para que el
encargado lo asigne o cree la regla a mano.
"""
from __future__ import annotations

import io
import re
import unicodedata
from dataclasses import dataclass, field

MAX_PDF_BYTES = 15 * 1024 * 1024
PREFIJOS = {'QUIMICA': 'RLQ', 'FISICA': 'RLF'}

# Palabras clave por EPP del catálogo (sin tildes, en minúsculas). Para un EPP nuevo se usa su nombre.
PALABRAS_CLAVE: dict[str, list[str]] = {
    'casco': ['casco', 'proteccion de la cabeza', 'proteccion craneal'],
    'lentes': ['gafas', 'lentes de seguridad', 'lentes de proteccion', 'anteojos de seguridad', 'proteccion ocular',
               'proteccion de los ojos', 'monogafas', 'lentes'],
    'chaleco': ['bata', 'mandil', 'guardapolvo', 'chaleco', 'mameluco'],
    'arnes': ['arnes', 'linea de vida'],
    'guantes': ['guantes', 'guante'],
    'botas': ['botas', 'botines', 'calzado de seguridad', 'zapatos de seguridad', 'punta de acero'],
    'vestimenta': ['vestimenta', 'pantalon largo', 'zapatos cerrados', 'cabello recogido', 'cabello largo',
                   'ropa adecuada'],
}
PALABRAS_SECCION_EPP = ('proteccion', 'epp', 'indumentaria', 'vestimenta', 'equipo de seguridad', 'bioseguridad')
GRAVEDAD_FALTA = (('muy grave', 'CRÍTICO'), ('grave', 'ALTO'), ('leve', 'MEDIO'))
MENCIONA_EPP = ('epp', 'equipo de proteccion', 'indumentaria')

_SECCION = re.compile(r'^\s*(\d{1,2})\.\s+(\S.{1,100})$')
_ETIQUETA = re.compile(r'^\s*(?:[•\-–·*]\s*)?([A-ZÁÉÍÓÚÑ][^:.]{1,60}):\s+(\S.*)$')
_PIE = re.compile(r'p[aá]gina\s+\d+\s+de\s+\d+', re.IGNORECASE)
_VERSION = re.compile(r'versi[oó]n\s*:?\s*([\w.\-]+)', re.IGNORECASE)


class PDFSinTexto(ValueError):
    """El PDF no tiene texto que leer (escaneado, protegido o dañado)."""


def normalizar(texto: str) -> str:
    sin_tildes = unicodedata.normalize('NFKD', texto).encode('ascii', 'ignore').decode('ascii')
    return re.sub(r'\s+', ' ', sin_tildes.lower()).strip()


def contiene(texto_normal: str, palabra: str) -> bool:
    return re.search(rf'(?<![a-z]){re.escape(palabra)}(?![a-z])', texto_normal) is not None


@dataclass
class Apartado:
    seccion: int | None
    seccion_titulo: str
    etiqueta: str | None
    texto: str
    pagina: int
    numero: int = 0  # dentro de la sección

    @property
    def completo(self) -> str:
        return f'{self.etiqueta}: {self.texto}' if self.etiqueta else self.texto


@dataclass
class Documento:
    titulo: str | None
    version: str | None
    paginas: int
    apartados: list[Apartado] = field(default_factory=list)


def extraer_paginas(contenido: bytes) -> list[str]:
    try:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
    except ImportError as error:  # pragma: no cover  falta instalar requirements.txt
        raise RuntimeError('Falta la librería pypdf: python -m pip install -r requirements.txt') from error
    try:
        lector = PdfReader(io.BytesIO(contenido))
        if lector.is_encrypted:
            raise PDFSinTexto('El PDF está protegido con contraseña.')
        paginas = [pagina.extract_text() or '' for pagina in lector.pages]
    except (PdfReadError, ValueError, KeyError, TypeError) as error:
        if isinstance(error, PDFSinTexto):
            raise
        raise PDFSinTexto('No se pudo leer el PDF (¿está dañado?).') from error
    if sum(len(pagina.strip()) for pagina in paginas) < 40:
        raise PDFSinTexto('El PDF no tiene texto: parece escaneado como imagen. Usa la versión digital del documento.')
    return paginas


def leer_documento(paginas: list[str]) -> Documento:
    """Secciones numeradas y apartados ("Etiqueta: texto" o párrafos) con su página."""
    texto_total = '\n'.join(paginas)
    version = _VERSION.search(texto_total)
    titulo = next((linea.strip() for pagina in paginas for linea in pagina.splitlines()
                   if 'reglamento' in normalizar(linea) or 'protocolo' in normalizar(linea)), None)
    documento = Documento(titulo=titulo, version=version.group(1) if version else None, paginas=len(paginas))

    seccion, seccion_titulo, actual = None, '', None

    def cerrar():
        nonlocal actual
        if actual and actual.texto.strip():
            actual.texto = re.sub(r'\s+', ' ', actual.texto).strip()
            documento.apartados.append(actual)
        actual = None

    for numero_pagina, pagina in enumerate(paginas, start=1):
        for linea in pagina.splitlines():
            linea = linea.strip()
            if not linea or _PIE.search(linea):
                continue
            encabezado = _SECCION.match(linea)
            if encabezado and not linea.endswith('.'):
                cerrar()
                seccion, seccion_titulo = int(encabezado.group(1)), encabezado.group(2).strip()
                continue
            etiqueta = _ETIQUETA.match(linea)
            if etiqueta:
                cerrar()
                actual = Apartado(seccion, seccion_titulo, etiqueta.group(1).strip(), etiqueta.group(2), numero_pagina)
            elif actual is not None and actual.etiqueta and linea[0].isalnum():
                # "Guantes: ... reactivo. Deben desecharse ...": un apartado con etiqueta sigue hasta la siguiente
                # etiqueta, sección o recuadro ("⚠ Advertencia ...").
                actual.texto += ' ' + linea
            elif actual is None or actual.texto.rstrip().endswith(('.', ':')) or not linea[0].isalnum():
                cerrar()
                actual = Apartado(seccion, seccion_titulo, None, linea, numero_pagina)
            else:
                actual.texto += ' ' + linea
    cerrar()

    # Número de apartado: si la sección tiene apartados con etiqueta, solo esos cuentan (la introducción no).
    por_seccion: dict[int | None, list[Apartado]] = {}
    for apartado in documento.apartados:
        por_seccion.setdefault(apartado.seccion, []).append(apartado)
    for apartados in por_seccion.values():
        numerables = [a for a in apartados if a.etiqueta] or apartados
        for indice, apartado in enumerate(numerables, start=1):
            apartado.numero = indice
    return documento


def es_seccion_epp(apartado: Apartado) -> bool:
    titulo = normalizar(apartado.seccion_titulo)
    return any(contiene(titulo, palabra) for palabra in PALABRAS_SECCION_EPP)


def palabras_de(equipo) -> list[str]:
    propias = PALABRAS_CLAVE.get(equipo.id)
    if propias:
        return propias
    nombre = normalizar(equipo.name.split('(')[0])
    return [nombre, *[p for p in re.split(r'[\s/]+', nombre) if len(p) > 4][:1]]


def gravedad_del_documento(documento: Documento) -> str | None:
    """Gravedad que el reglamento da a ingresar o trabajar sin EPP (apartados "Faltas ...")."""
    for apartado in documento.apartados:
        etiqueta = normalizar(apartado.etiqueta or '')
        if not etiqueta.startswith('falta'):
            continue
        texto = normalizar(apartado.texto)
        if any(contiene(texto, palabra) for palabra in MENCIONA_EPP):
            for clave, gravedad in GRAVEDAD_FALTA:
                if clave in etiqueta:
                    return gravedad
    return None


def proponer_reglas(contenido: bytes, catalogo: list, laboratory_type: str) -> dict:
    """Propuesta de reglas a partir del PDF. `catalogo`: SafetyEquipment activos."""
    documento = leer_documento(extraer_paginas(contenido))
    prefijo = PREFIJOS.get(laboratory_type, 'RL')
    gravedad_doc = gravedad_del_documento(documento)
    claves = {equipo.id: palabras_de(equipo) for equipo in catalogo}

    elegidos: dict[str, tuple[int, Apartado]] = {}  # equipo -> (prioridad, apartado); menor es mejor
    sin_asignar = []
    for apartado in documento.apartados:
        en_epp = es_seccion_epp(apartado)
        etiqueta = normalizar(apartado.etiqueta or '')
        texto = normalizar(apartado.completo)
        if normalizar(apartado.etiqueta or '').startswith('falta'):
            continue  # la sección de sanciones menciona EPP, pero no es una regla de uso
        encontrados = []
        for equipo_id, palabras in claves.items():
            if etiqueta and any(contiene(etiqueta, p) for p in palabras):
                encontrados.append((0 if en_epp else 2, equipo_id))
            elif en_epp and any(contiene(texto, p) for p in palabras):
                encontrados.append((1, equipo_id))
        if etiqueta:  # una etiqueta habla de un solo EPP: el primero que nombra
            con_etiqueta = [e for e in encontrados if e[0] in (0, 2)]
            if con_etiqueta:
                encontrados = [min(con_etiqueta, key=lambda e: _posicion(etiqueta, claves[e[1]]))]
        for prioridad, equipo_id in encontrados:
            if equipo_id not in elegidos or prioridad < elegidos[equipo_id][0]:
                elegidos[equipo_id] = (prioridad, apartado)
        # Lo que la sección de EPP exige y no es del catálogo (p. ej. "Careta facial: obligatoria al soldar").
        # Las frases generales sobre "el EPP" no son una regla concreta.
        exige = any(contiene(texto, p) for p in ('obligatorio', 'obligatoria', 'debera usar', 'deberan usar',
                                                  'debe usar', 'deben usar', 'se usara', 'se utilizara'))
        general = any(contiene(texto, p) for p in MENCIONA_EPP)
        if en_epp and not encontrados and not general and (apartado.etiqueta or exige):
            sin_asignar.append({'texto': apartado.completo[:300], 'pagina': apartado.pagina,
                                'seccion': apartado.seccion})

    por_id = {equipo.id: equipo for equipo in catalogo}
    reglas = []
    for equipo_id, (prioridad, apartado) in elegidos.items():
        equipo = por_id[equipo_id]
        codigo = f'{prefijo}-{apartado.seccion}.{apartado.numero}' if apartado.seccion else None
        reglas.append({
            'equipment_id': equipo_id,
            'equipment_name': equipo.name,
            'rule_code': codigo,
            'severity': gravedad_doc or equipo.impact,
            'severity_source': 'DOCUMENTO' if gravedad_doc else 'CATALOGO',
            'text': apartado.completo[:300],
            'pagina': apartado.pagina,
            'seccion': apartado.seccion,
            'confianza': 'ALTA' if prioridad == 0 else 'MEDIA' if prioridad == 1 else 'BAJA',
            # Sin clase del modelo, la cámara todavía no puede comprobar este EPP (queda en el reglamento).
            'detectable': bool(equipo.model_class),
        })
    reglas.sort(key=lambda r: (r['seccion'] or 99, r['rule_code'] or '', r['equipment_name']))
    return {
        'titulo': documento.titulo,
        'version': documento.version,
        'paginas': documento.paginas,
        'gravedad_documento': gravedad_doc,
        'reglas': reglas,
        'sin_asignar': sin_asignar,
    }


def _posicion(texto: str, palabras: list[str]) -> int:
    posiciones = [m.start() for p in palabras for m in [re.search(rf'(?<![a-z]){re.escape(p)}(?![a-z])', texto)] if m]
    return min(posiciones, default=10_000)
