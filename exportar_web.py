#!/usr/bin/env python3
"""exportar_web.py - Convierte la ultima corrida del radar en el JSON estatico del producto web.

Lee la clave `candidatas` del JSON de corrida (vacantes que ya pasaron ubicacion y remoto, o sea,
son para LATAM aunque hayan muerto por preferencias del perfil), deduplica y escribe
web/data/vacantes.json + web/data/meta.json con claves cortas para que el navegador filtre sin backend.

Uso:
    python3 exportar_web.py                       # toma el .json mas reciente de corridas/
    python3 exportar_web.py --corrida corridas/2026-12-14_0830.json
    python3 exportar_web.py --salida web/data

Sin dependencias: stdlib puro. Reutiliza funciones del motor (key_dedupe, ubicacion_txt, dias_desde)
importandolo desde radar_empleo.py. La familia del titulo NO sale de familia_titulo() del motor
(esa es la del perfil de Luis: soporte/operaciones/evaluacion IA): aqui se usa clasificar_familia(),
que reparte cualquier titulo en las 10 familias del formulario.
"""
import glob
import json
import os
import re
import sys
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

# Herramientas a detectar en titulo + descripcion, en este orden (el orden manda las tags).
HERRAMIENTAS = [
    "sql", "python", "excel", "google sheets", "zendesk", "intercom", "freshdesk", "salesforce",
    "hubspot", "jira", "asana", "trello", "notion", "slack", "api", "rest", "html", "css",
    "javascript", "power bi", "tableau", "looker", "sap", "oracle", "aws", "azure", "gcp",
    "linux", "bash", "git", "docker", "kubernetes", "postman", "figma",
]
MAX_TAGS = 6

# Familias del formulario en orden de prioridad: gana la PRIMERA que coincide con el titulo.
# El orden importa: "Data Engineer" cae en datos (no en ingenieria), "Product Designer" en diseno
# (no en producto) y "Customer Success Manager" en soporte (no en operaciones ni recursos humanos).
REGLAS_FAMILIA = [
    ("soporte", r"support|customer service|customer success|help ?desk|service desk|cx\b|technical support|client success|customer experience"),
    ("datos", r"data (analyst|scientist|engineer|governance|quality)|analytics|business intelligence|\bbi\b|insights|reporting analyst|machine learning|\bml\b"),
    ("ingenieria", r"engineer|developer|software|frontend|backend|full ?stack|devops|\bsre\b|site reliability|\bqa\b|architect|programmer"),
    ("producto", r"product (manager|owner|lead|analyst)|\bpm\b"),
    ("diseno", r"designer|\bux\b|\bui\b|product design|visual design|brand design|creative"),
    ("marketing", r"marketing|growth|content|\bseo\b|social media|communications|brand manager|demand gen"),
    ("ventas", r"\bsales\b|\bsdr\b|\bbdr\b|account executive|account manager|business development|sales development|alliances?|partnerships?|pre-?sales|outbound"),
    ("finanzas", r"financ|accounting|accountant|\bfp&a\b|treasury|payroll|billing|revenue|tax"),
    ("rrhh", r"recruit|talent|people (ops|operations|partner|team)|\bhr\b|human resources"),
    ("operaciones", r"operations|\bops\b|logistics|supply chain|onboarding|implementation|program manager|project manager|business operations|revenue operations|trust (and|&) safety|fraud|risk"),
]
REGLAS_FAMILIA = [(slug, re.compile(pat)) for slug, pat in REGLAS_FAMILIA]


def clasificar_familia(titulo):
    """Devuelve la familia (una de las 10 del formulario) para un titulo. Sin coincidencia -> 'otro'."""
    t = (titulo or "").lower()
    for slug, rx in REGLAS_FAMILIA:
        if rx.search(t):
            return slug
    return "otro"


def cargar_motor():
    """Importa radar_empleo como modulo para reutilizar su logica. Devuelve el modulo o None."""
    try:
        import radar_empleo as motor
        return motor
    except Exception as e:  # pragma: no cover - aviso claro, sin traceback
        print(f"AVISO: no se pudo importar el motor ({e}). Se usa dedupe y ubicacion basicos.", file=sys.stderr)
        return None


def corrida_mas_reciente():
    archivos = glob.glob(os.path.join(BASE, "corridas", "*.json"))
    if not archivos:
        return None
    return max(archivos, key=os.path.getmtime)


def normalizar_texto(t):
    return " ".join((t or "").split())


def detectar_tags(v, herramientas):
    texto = (normalizar_texto(v.get("titulo")) + " " + normalizar_texto(v.get("desc"))).lower()
    halladas = [h for h in herramientas if h in texto]
    return halladas[:MAX_TAGS]


def familia_de(v):
    return clasificar_familia(v.get("titulo"))


def ubicacion_de(v, motor):
    if motor is not None:
        return motor.ubicacion_txt(v)
    return normalizar_texto(v.get("ubicacion"))[:60] or "n/d"


def dias_de(v, motor):
    f = v.get("fecha") or ""
    if motor is not None:
        return motor.dias_desde(f)
    try:
        return (datetime.now().date() - datetime.strptime(f, "%Y-%m-%d").date()).days
    except Exception:
        return None


def clave_dedupe(v, motor):
    if motor is not None:
        return motor.key_dedupe(v)
    import re
    emp = re.sub(r"\W+", "", (v.get("empresa") or "").lower())
    tit = re.sub(r"\W+", "", (v.get("titulo") or "").lower())[:40]
    return (emp, tit) if emp else ("url", v.get("url") or tit)


def salario_de(v):
    lo = v.get("sal_min") or 0
    hi = v.get("sal_max") or 0
    if not lo and not hi:
        return None, ""
    return [int(lo), int(hi)], (v.get("moneda") or "")


def main():
    args = sys.argv[1:]
    ruta_corrida = None
    salida = os.path.join(BASE, "web", "data")
    if "--corrida" in args:
        i = args.index("--corrida")
        if i + 1 >= len(args):
            print("Falta la ruta despues de --corrida.", file=sys.stderr)
            sys.exit(1)
        ruta_corrida = args[i + 1]
    if "--salida" in args:
        i = args.index("--salida")
        if i + 1 >= len(args):
            print("Falta la ruta despues de --salida.", file=sys.stderr)
            sys.exit(1)
        salida = args[i + 1]

    if not ruta_corrida:
        ruta_corrida = corrida_mas_reciente()
        if not ruta_corrida:
            print("No hay corridas en corridas/. Corre primero el motor: python3 radar_empleo.py",
                  file=sys.stderr)
            sys.exit(1)

    try:
        corrida = json.load(open(ruta_corrida, encoding="utf-8"))
    except Exception as e:
        print(f"No pude leer la corrida {ruta_corrida}: {e}", file=sys.stderr)
        sys.exit(1)

    if "candidatas" not in corrida:
        print(f"La corrida {os.path.basename(ruta_corrida)} no trae la clave 'candidatas'.\n"
              "Es de una version vieja del motor. Vuelve a correr el motor para generar una corrida nueva:\n"
              "  python3 radar_empleo.py", file=sys.stderr)
        sys.exit(1)

    motor = cargar_motor()
    crudas = corrida.get("candidatas") or []

    vistas, unicas = set(), []
    for v in crudas:
        k = clave_dedupe(v, motor)
        if k in vistas:
            continue
        vistas.add(k)
        unicas.append(v)

    exportadas = []
    por_familia = {}
    for v in unicas:
        titulo = normalizar_texto(v.get("titulo"))
        url = (v.get("url") or "").strip()
        if not titulo or not url:
            continue  # el producto exige titulo y url
        sal, mon = salario_de(v)
        fam = familia_de(v)
        obj = {
            "t": titulo,
            "e": normalizar_texto(v.get("empresa")),
            "u": ubicacion_de(v, motor),
            "f": (v.get("fecha") or "") or None,
            "d": dias_de(v, motor),
            "sal": sal,
            "mon": mon,
            "url": url,
            "fam": fam,
            "rem": bool(v.get("remoto")) or "remote" in (v.get("ubicacion") or "").lower()
                   or "remoto" in (v.get("ubicacion") or "").lower()
                   or "anywhere" in (v.get("ubicacion") or "").lower(),
            "tags": detectar_tags(v, HERRAMIENTAS),
        }
        exportadas.append(obj)
        por_familia[fam] = por_familia.get(fam, 0) + 1

    os.makedirs(salida, exist_ok=True)
    ruta_vac = os.path.join(salida, "vacantes.json")
    with open(ruta_vac, "w", encoding="utf-8") as f:
        json.dump(exportadas, f, ensure_ascii=False, separators=(",", ":"))

    corrida_nombre = os.path.splitext(os.path.basename(ruta_corrida))[0]
    frescas = sum(1 for o in exportadas if o["d"] is not None and o["d"] <= 3)
    meta = {
        "generado": datetime.now().strftime("%Y-%m-%d"),
        "corrida": corrida_nombre,
        "crudas": len(crudas),
        "unicas": len(unicas),
        "elegibles": len(exportadas),
        "frescas": frescas,
        "por_familia": dict(sorted(por_familia.items(), key=lambda x: -x[1])),
    }
    with open(os.path.join(salida, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)

    kb = os.path.getsize(ruta_vac) / 1024.0
    print(f"Exportadas: {len(exportadas)}  ({kb:.0f} KB)")
    print(f"Frescas (<=3 dias): {frescas}")
    print("Por familia:")
    for fam, n in meta["por_familia"].items():
        print(f"  {fam:<14} {n}")


if __name__ == "__main__":
    main()
