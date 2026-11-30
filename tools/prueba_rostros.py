"""Prueba guiada del reconocimiento facial durante una práctica, con voz y registro por fases.

Uso (con la práctica ya iniciada en el taller de la cámara):
    python tools/prueba_rostros.py --personas Alf,Daniel
    python tools/prueba_rostros.py --analizar grabaciones/diagnostico_rostros/prueba_XXXX.jsonl

El PC anuncia cada fase en voz alta. Mientras dura la prueba el servidor guarda cada intento de
reconocimiento en el registro (ver app/modules/ai_vision/diagnostico_rostros.py); al terminar se
desactiva solo y se imprime el análisis por fase. No guarda imágenes.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
from app.modules.ai_vision.diagnostico_rostros import ARCHIVO_ACTIVO, ARCHIVO_FASE, CARPETA  # noqa: E402

BD = RAIZ / 'safevison_baken' / 'safevision.db'


def hablar(texto: str) -> None:
    """Voz de Windows (no bloquea). También se imprime."""
    print(f'[{datetime.now():%H:%M:%S}] {texto}', flush=True)
    script = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
              "try { $s.SelectVoiceByHints('NotSet', 'NotSet', 0, [Globalization.CultureInfo]'es-ES') } catch {}; "
              "$s.Rate = 1; $s.Speak($args[0])")
    try:
        subprocess.Popen(['powershell', '-NoProfile', '-Command', script, texto],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


_aviso = 0


def avisar_web(texto: str, segundos: float | None, siguiente: str | None = None) -> None:
    """Instrucción para la web (cartel, vibración y voz en el celular): GET /personas/prueba-guiada."""
    global _aviso
    _aviso += 1
    datos = {'id': _aviso, 'texto': texto, 'siguiente': siguiente,
             'hasta': time.time() + segundos if segundos else None}
    ARCHIVO_FASE.write_text(json.dumps(datos, ensure_ascii=False), encoding='utf-8')


def marcar(registro: Path, evento: dict) -> None:
    with open(registro, 'a', encoding='utf-8') as archivo:
        archivo.write(json.dumps({'t': round(time.time(), 3), **evento}, ensure_ascii=False) + '\n')


def fases(personas: list[str], segundos: float, pausa: float, desconocido: bool) -> list[tuple[str, list[str], str, float]]:
    """(nombre, personas esperadas, lo que se anuncia, duración)."""
    # Laboratorio de ~5 m con la cámara trasera del celular: cerca (~1.5 m), media (~3 m) y fondo (~5 m).
    lista = [('vacio', [], 'Empezamos. Que nadie esté frente a la cámara.', pausa)]
    for nombre in personas:
        lista += [(f'{nombre} cerca', [nombre], f'Solo {nombre}, cerca, a metro y medio, mirando a la cámara.', segundos),
                  (f'{nombre} media', [nombre], f'{nombre}, a tres metros, mirando a la cámara.', segundos),
                  (f'{nombre} fondo', [nombre], f'{nombre}, al fondo, a cinco metros.', segundos),
                  ('pausa', [], f'{nombre}, sal de la cámara.', pausa)]
    todos = ' y '.join(personas)
    lista += [('todos cerca', personas, f'Ahora {todos} juntos, cerca, quietos.', segundos),
              ('todos caminando', personas,
               'Ahora caminen: vayan al fondo y vuelvan, crúcense y giren la cabeza.', 2 * segundos),
              ('todos al fondo', personas, 'Ahora todos al fondo, trabajando como en la práctica.', segundos),
              ('todos regresan', personas, 'Vuelvan cerca de la cámara.', segundos)]
    if desconocido:
        lista += [('pausa', [], 'Salgan todos de la cámara.', pausa),
                  ('desconocido', ['?'], 'Ahora una persona no registrada frente a la cámara.', segundos)]
    lista.append(('pausa', [], 'Salgan de la cámara.', pausa))
    return lista


def ejecutar(args) -> Path:
    personas = [p.strip() for p in args.personas.split(',') if p.strip()]
    CARPETA.mkdir(parents=True, exist_ok=True)
    registro = CARPETA / f'prueba_{datetime.now():%Y%m%d_%H%M%S}.jsonl'
    registro.touch()
    plan = fases(personas, args.segundos, args.pausa, args.desconocido)
    marcar(registro, {'ev': 'prueba', 'personas': personas, 'segundos': args.segundos, 'plan': [f[0] for f in plan]})
    ARCHIVO_ACTIVO.write_text(str(registro), encoding='utf-8')
    try:
        hablar('Prueba de reconocimiento facial. Empieza en 10 segundos.')
        avisar_web('Prueba de reconocimiento facial: empieza pronto', 10, plan[0][2])
        time.sleep(10)
        for indice, (nombre, esperadas, anuncio, duracion) in enumerate(plan):
            hablar(anuncio)
            siguiente = plan[indice + 1][2] if indice + 1 < len(plan) else None
            avisar_web(anuncio, args.preparacion + duracion, siguiente)
            time.sleep(args.preparacion)  # tiempo para colocarse: no cuenta para la fase
            marcar(registro, {'ev': 'fase', 'fase': nombre, 'esperadas': esperadas, 'inicio': True})
            if duracion >= 6:
                time.sleep(duracion - 3)
                hablar('Tres, dos, uno.')
                time.sleep(3)
            else:
                time.sleep(duracion)
            marcar(registro, {'ev': 'fase', 'fase': nombre, 'fin': True})
        hablar('Prueba terminada. Gracias.')
        avisar_web('Prueba terminada. Gracias.', 4)
        time.sleep(4)
    finally:
        ARCHIVO_ACTIVO.unlink(missing_ok=True)
        ARCHIVO_FASE.unlink(missing_ok=True)
    return registro


def _es(nombre: str, esperadas: set[str]) -> bool:
    """'Robin Fuentes' cuenta como 'Robin' (en la voz se usan nombres cortos)."""
    return any(nombre.lower().startswith(e.lower()) for e in esperadas)


def nombres_bd() -> dict[int, str]:
    try:
        con = sqlite3.connect(f'{BD.as_uri()}?mode=ro', uri=True)
        return dict(con.execute('select id, nombres from lab_personas'))
    except sqlite3.Error:
        return {}


def analizar_por_camara(registro: Path) -> None:
    """Un análisis por cámara: cada cámara de la práctica tiene su propio seguimiento e identidades."""
    eventos = [json.loads(linea) for linea in registro.read_text(encoding='utf-8').splitlines() if linea.strip()]
    camaras = sorted({e.get('camara') for e in eventos if e.get('ev') == 'cuadro'} - {None})
    for camara in camaras or [None]:
        analizar(registro, camara)


def analizar(registro: Path, camara=None) -> None:
    eventos = [json.loads(linea) for linea in registro.read_text(encoding='utf-8').splitlines() if linea.strip()]
    if camara is not None:
        eventos = [e for e in eventos if e.get('ev') in ('fase', 'prueba') or e.get('camara') in (camara, None)]
        print(f'######## CÁMARA {camara} ########')
    nombres = nombres_bd()
    nombre = lambda pid: '—' if pid is None else nombres.get(pid, f'#{pid}')  # noqa: E731
    tramos, actual = [], None
    for ev in eventos:
        if ev.get('ev') == 'fase' and ev.get('inicio'):
            actual = {'fase': ev['fase'], 'esperadas': ev['esperadas'], 'inicio': ev['t'], 'fin': None}
            tramos.append(actual)
        elif ev.get('ev') == 'fase' and ev.get('fin') and actual:
            actual['fin'] = ev['t']
    print(f'Registro: {registro}  ({len(eventos)} eventos)\n')
    for tramo in tramos:
        if tramo['fase'] == 'pausa':
            continue
        dentro = [e for e in eventos if tramo['inicio'] <= e['t'] <= (tramo['fin'] or 1e18) and e.get('ev') != 'fase']
        esperadas = set(tramo['esperadas'])
        print(f"== {tramo['fase']}  (esperadas: {', '.join(tramo['esperadas']) or 'nadie'})")
        for tipo in ('intento', 'control'):
            lista = [e for e in dentro if e['ev'] == tipo]
            if not lista:
                continue
            resultados = Counter(e['resultado'] for e in lista)
            con_rostro = [e for e in lista if 'ranking' in e]
            dec = Counter(nombre(e['decision']) for e in con_rostro)
            dec_sin = Counter(nombre(e.get('decision_sin_escalas')) for e in con_rostro)
            print(f'  {tipo}: {len(lista)} · ' + ', '.join(f'{k} {v}' for k, v in resultados.items()))
            if con_rostro:
                anchos = [e['ancho_px'] for e in con_rostro]
                top1 = [e['ranking'][0][1] for e in con_rostro]
                margen = [e['ranking'][0][1] - e['ranking'][1][1] for e in con_rostro if len(e['ranking']) > 1]
                print(f'    rostro {min(anchos):.0f}-{max(anchos):.0f} px · similitud 1.ª media {sum(top1) / len(top1):.3f}'
                      + (f' · margen medio {sum(margen) / len(margen):.3f}' if margen else ''))
                print('    decisión con perfiles: ' + ', '.join(f'{k} {v}' for k, v in dec.most_common()))
                print('    decisión sin perfiles: ' + ', '.join(f'{k} {v}' for k, v in dec_sin.most_common()))
                if esperadas and '?' not in esperadas:
                    malas = sum(v for k, v in dec.items() if k != '—' and not _es(k, esperadas))
                    malas_sin = sum(v for k, v in dec_sin.items() if k != '—' and not _es(k, esperadas))
                    print(f'    nombres equivocados: con perfiles {malas}, sin perfiles {malas_sin}')
        conflictos = [e for e in dentro if e['ev'] == 'conflicto']
        if conflictos:
            print(f'  conflictos bloqueados (el rostro quería dar un nombre de alguien que no salió): {len(conflictos)} · '
                  + ', '.join(f"{nombre(k)} {v}" for k, v in Counter(e['persona'] for e in conflictos).items()))
        pequenos = [e for e in dentro if e.get('ranking_pequeno')]
        if pequenos:
            por_tramo = defaultdict(list)
            for e in pequenos:
                por_tramo[f"{int(e['ancho_px'] // 10 * 10)}-{int(e['ancho_px'] // 10 * 10) + 9} px"].append(e)
            print('  rostros pequeños (solo diagnóstico, no ponen nombre): ' + ' · '.join(
                f"{k}: " + ', '.join(f'{nombre(n)} {c}' for n, c in Counter(x['decision_pequeno'] for x in v).most_common())
                + f" (sim {sum(x['ranking_pequeno'][0][1] for x in v) / len(v):.2f})"
                for k, v in sorted(por_tramo.items())))
        correcciones = [e for e in dentro if e['ev'] == 'correccion']
        for e in correcciones:
            if e.get('tipo') == 'intercambio':
                print(f"  CORRECCIÓN: nombres intercambiados entre los tracks {e['tracks']}")
            else:
                print(f"  CORRECCIÓN: track {e['track']} {nombre(e['antes'])} -> {nombre(e['ahora'])} (similitud {e['similitud']})")
        cuadros = [e for e in dentro if e['ev'] == 'cuadro']
        if cuadros:
            tracks = {p['track'] for c in cuadros for p in c['personas']}
            print(f"  seguimiento: {cuadros[0].get('tracker', '?')} · números de track distintos: {len(tracks)}"
                  f" (lo ideal es uno por persona)")
            asignado = Counter((p['track'], nombre(p['persona'])) for c in cuadros for p in c['personas'])
            gente = Counter(len(c['personas']) for c in cuadros)
            print('  personas en cuadro: ' + ', '.join(f'{k}: {v} veces' for k, v in sorted(gente.items())))
            print('  identidad mostrada (track: nombre, cuadros): '
                  + ', '.join(f'{t}: {n} ({v})' for (t, n), v in sorted(asignado.items())))
        print()


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--personas', help='Nombres en el orden de las fases, separados por comas')
    parser.add_argument('--segundos', type=float, default=10.0, help='Duración de cada fase (10)')
    parser.add_argument('--pausa', type=float, default=5.0, help='Pausa entre fases, cámara vacía (5)')
    parser.add_argument('--preparacion', type=float, default=5.0,
                        help='Segundos para colocarse antes de cada fase; no cuentan para la fase (5)')
    parser.add_argument('--desconocido', action='store_true', help='Añade una fase con una persona no registrada')
    parser.add_argument('--analizar', type=Path, help='Solo analizar un registro ya grabado')
    args = parser.parse_args()
    if args.analizar:
        analizar_por_camara(args.analizar)
        return
    if not args.personas:
        parser.error('Indica --personas (por ejemplo --personas Alf,Daniel) o --analizar')
    analizar_por_camara(ejecutar(args))


if __name__ == '__main__':
    main()
