#!/usr/bin/env python3
"""
radar_empleo.py - Motor de identificacion de vacantes cotejadas contra un perfil de candidato configurable.

Flujo: barrido multi-fuente -> normalizacion -> filtros duros (gates) -> score perfil<->vacante
       -> semaforo de 72h -> salida markdown + csv + json de corrida.

El JSON de corrida (corridas/AAA-MM-DD_HHMM.json) trae las claves: fecha, total, vivas, muertas,
ya_aplicadas, candidatas y errores. `candidatas` son las vacantes que ya pasaron ubicacion y remoto
(son para LATAM) aunque despues mueran por preferencias del perfil; no llevan `desc` (HTML de la
descripcion). Ese universo es el que consume exportar_web.py para el producto web sin backend.

empresas.json es la lista de pizarras publicas: 71 empresas con su ATS (Greenhouse, Lever o Ashby)
y su slug. De ahi sale la mayor parte del volumen (la fuente "Watchlist"). Si el archivo falta o
esta mal formado, esa fuente simplemente no aporta y el motor no truena: sigue con las demas.

Uso:
    python3 radar_empleo.py                          # corrida completa, guarda en corridas/
    python3 radar_empleo.py --perfil ruta/perfil.json   # usa un perfil distinto
    python3 radar_empleo.py --extra archivo.json     # suma vacantes capturadas a mano (LinkedIn)
    python3 radar_empleo.py --sin-linkedin           # omite la fuente LinkedIn
    python3 radar_empleo.py --help                   # muestra esta ayuda

Perfil: el motor lee un JSON con la configuracion del candidato (titulos, herramientas,
pesos del score, horario, piso de paga, etc.). Sin `--perfil` usa perfil.json del directorio
del script. Tambien se puede apuntar con la variable de entorno RADAR_PERFIL. Si el perfil no
existe, se muestra un mensaje claro y se sale con codigo 1.

No inventa datos: si la fuente no publica salario, la columna dice "no publicado".
"""
import json, os, re, sys, time, urllib.request, urllib.error
from datetime import datetime, timezone
from html import unescape as html_unescape

BASE = os.path.dirname(os.path.abspath(__file__))
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"}

# --- Perfil del candidato -------------------------------------------------
# La carga es diferida: nada de leer archivos a nivel de modulo (eso truena al importar si
# falta el perfil). cargar_perfil() resuelve, en este orden: argumento --perfil > variable de
# entorno RADAR_PERFIL > perfil.json junto al script. Si no hay perfil y strict=True, sale
# con mensaje claro (sin traceback).
PERFIL = {}            # se reemplaza al arrancar main() o al importar en las pruebas

def _resolver_ruta_perfil(ruta=None):
    """Devuelve la ruta del perfil segun prioridad, o None si no hay ninguna disponible."""
    if ruta:
        return ruta
    env = os.environ.get("RADAR_PERFIL")
    if env:
        return env
    junto = os.path.join(BASE, "perfil.json")
    if os.path.exists(junto):
        return junto
    return None

def cargar_perfil(ruta=None, strict=True):
    """Carga el perfil y lo devuelve. Prioridad: ruta > RADAR_PERFIL > perfil.json del script.
    Si strict y no existe, imprime el mensaje de ayuda y sale con codigo 1 (sin traceback).
    Si no strict y no existe, intenta perfil.ejemplo.json junto al script (solo para pruebas);
    si tampoco esta, devuelve {}."""
    p = _resolver_ruta_perfil(ruta)
    if p and os.path.exists(p):
        try:
            perfil = json.load(open(p, encoding="utf-8"))
        except Exception as e:
            if strict:
                print(f"No pude leer el perfil '{p}': {e}", file=sys.stderr)
                sys.exit(1)
            return {}
        _aplicar_perfil(perfil)
        return perfil
    if strict:
        print("No encontré el perfil. Copia perfil.ejemplo.json a perfil.json y edítalo.",
              file=sys.stderr)
        sys.exit(1)
    ejemplo = os.path.join(BASE, "perfil.ejemplo.json")
    if os.path.exists(ejemplo):
        perfil = json.load(open(ejemplo, encoding="utf-8"))
        _aplicar_perfil(perfil)
        return perfil
    return {}

def _aplicar_perfil(perfil):
    """Asigna la global PERFIL y recalcula los valores derivados (horario de salida)."""
    global PERFIL, _SALIDA_MAX, _HORA_MAX, _EXC_TXT, _EXC_MAX
    PERFIL = perfil
    fd = (perfil.get("filtros_duros") or {})
    _SALIDA_MAX = fd.get("salida_max_cdmx", "17:00")
    _HORA_MAX = int(_SALIDA_MAX.split(":")[0]) * 60 + int(_SALIDA_MAX.split(":")[1])
    _EXC_TXT = fd.get("salida_excepcion_cdmx")
    _EXC_MAX = (int(_EXC_TXT.split(":")[0]) * 60 + int(_EXC_TXT.split(":")[1])) if _EXC_TXT else None

# Valores por defecto de los derivados de horario, por si el modulo se importa antes de cargar
# un perfil (las pruebas importan y llaman gate_salida). Coinciden con el perfil de referencia.
_SALIDA_MAX = "17:00"
_HORA_MAX = 17 * 60
_EXC_TXT = None
_EXC_MAX = None

# Carga oportunista al importar SIN abortar: si hay perfil.json / RADAR_PERFIL / perfil.ejemplo.json
# se usa, para que las pruebas puedan importar el modulo y llamar los gates de inmediato. Si no hay
# ninguno, PERFIL queda vacio y el error real (sin traceback) lo da main() al ejecutarse.
try:
    if _resolver_ruta_perfil(None) or os.path.exists(os.path.join(BASE, "perfil.ejemplo.json")):
        cargar_perfil(None, strict=False)
except Exception:
    pass

# ---------------------------------------------------------------- fuentes
def _get(url, timeout=25):
    req = urllib.request.Request(url, headers=UA)
    return urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "ignore")

def src_remoteok():
    data = json.loads(_get("https://remoteok.com/api"))[1:]
    out = []
    for j in data:
        out.append(dict(fuente="RemoteOK", titulo=j.get("position") or "", empresa=j.get("company") or "",
                        ubicacion=j.get("location") or "", fecha=(j.get("date") or "")[:10],
                        desc=re.sub(r"<[^>]+>", " ", j.get("description") or ""),
                        sal_min=j.get("salary_min") or 0, sal_max=j.get("salary_max") or 0, moneda="USD",
                        url=j.get("url") or ""))
    return out

def src_remotive():
    out = []
    for cat in ["customer-support", "all-others"]:
        try:
            d = json.loads(_get(f"https://remotive.com/api/remote-jobs?category={cat}&limit=60"))
        except Exception:
            continue
        for j in d.get("jobs", []):
            out.append(dict(fuente="Remotive", titulo=j.get("title") or "", empresa=j.get("company_name") or "",
                            ubicacion=j.get("candidate_required_location") or "", fecha=(j.get("publication_date") or "")[:10],
                            desc=re.sub(r"<[^>]+>", " ", j.get("description") or ""),
                            sal_min=0, sal_max=0, moneda="USD", url=j.get("url") or ""))
    return out

def src_jobicy():
    out = []
    for geo in ["latam", "mexico", "anywhere"]:
        try:
            d = json.loads(_get(f"https://jobicy.com/api/v2/remote-jobs?count=50&geo={geo}"))
        except Exception:
            continue
        for j in d.get("jobs", []):
            out.append(dict(fuente="Jobicy", titulo=j.get("jobTitle") or "", empresa=j.get("companyName") or "",
                            ubicacion=j.get("jobGeo") or "", fecha=(j.get("pubDate") or "")[:10],
                            desc=re.sub(r"<[^>]+>", " ", (j.get("jobDescription") or "") + " " + (j.get("jobExcerpt") or "")),
                            sal_min=int(j.get("annualSalaryMin") or 0), sal_max=int(j.get("annualSalaryMax") or 0),
                            moneda=j.get("salaryCurrency") or "USD", url=j.get("url") or "", escala="anual"))
    return out

def src_himalayas():
    out = []
    for url in ["https://himalayas.app/jobs/api?limit=100"]:
        try:
            d = json.loads(_get(url))
        except Exception:
            continue
        jobs = d.get("jobs", d if isinstance(d, list) else [])
        for j in jobs:
            lr = j.get("locationRestrictions") or []
            out.append(dict(fuente="Himalayas", titulo=j.get("title") or "", empresa=j.get("companyName") or "",
                            ubicacion=", ".join(lr) if isinstance(lr, list) else str(lr),
                            fecha=datetime.fromtimestamp(int(j.get("pubDate") or 0), tz=timezone.utc).strftime("%Y-%m-%d") if j.get("pubDate") else "",
                            desc=re.sub(r"<[^>]+>", " ", (j.get("description") or "") + " " + (j.get("excerpt") or "")),
                            sal_min=int(j.get("minSalary") or 0), sal_max=int(j.get("maxSalary") or 0),
                            moneda="USD", url=j.get("applicationLink") or j.get("guid") or ""))
    return out

def src_wwr():
    import xml.etree.ElementTree as ET
    out = []
    feeds = ["https://weworkremotely.com/categories/remote-customer-support-jobs.rss",
             "https://weworkremotely.com/remote-jobs.rss"]
    for f in feeds:
        try:
            root = ET.fromstring(_get(f))
        except Exception:
            continue
        for item in root.iter("item"):
            g = lambda tag: (item.findtext(tag) or "").strip()
            titulo = g("title")
            empresa, _, puesto = titulo.partition(":")
            try:
                fecha = datetime.strptime(g("pubDate")[:16], "%a, %d %b %Y").strftime("%Y-%m-%d")
            except Exception:
                fecha = ""
            out.append(dict(fuente="WWR", titulo=(puesto.strip() or titulo), empresa=(empresa or "").strip(),
                            ubicacion=g("region") or "", fecha=fecha,
                            desc=re.sub(r"<[^>]+>", " ", g("description")),
                            sal_min=0, sal_max=0, moneda="USD", url=g("link")))
    return out

def _txt(frag, cls):
    i = frag.find(cls)
    if i < 0:
        return ""
    seg = frag[frag.find(">", i) + 1:]
    ends = [x for x in (seg.find("</h4>"), seg.find("</h3>"), seg.find("</span>"), seg.find("</a>")) if x > 0]
    if ends:
        seg = seg[:min(ends)]
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", seg)).strip()

LI_QUERIES = ["customer support", "customer service", "technical support", "customer experience",
              "customer success", "operations coordinator", "order management", "data annotation",
              "content moderator", "AI trainer", "trust and safety",
              "soporte al cliente", "soporte tecnico", "atencion a clientes", "asistente virtual"]

def src_linkedin():
    """LinkedIn publico (jobs-guest): sin sesion, sin cuenta, solo lectura."""
    from urllib.parse import quote
    cards = {}
    pausado = False
    for q in LI_QUERIES:
        if pausado:
            break
        for start in (0, 25, 50):
            try:
                html = _get("https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
                            f"?keywords={quote(q)}&location=Mexico&f_WT=2&f_TPR=r604800&start={start}")
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    time.sleep(10)
                    pausado = True
                    break
                continue
            except Exception:
                continue
            for frag in html.split("<li>")[1:]:
                m = re.search(r"urn:li:jobPosting:(\d+)", frag)
                if not m:
                    continue
                jid = m.group(1)
                dt = re.search(r'<time[^>]*datetime="([\d-]+)"', frag)
                cards[jid] = dict(fuente="LinkedIn", titulo=_txt(frag, "base-search-card__title"),
                                  empresa=_txt(frag, "base-search-card__subtitle"),
                                  ubicacion=_txt(frag, "job-search-card__location"),
                                  fecha=dt.group(1) if dt else "", desc="",
                                  sal_min=0, sal_max=0, moneda="USD",
                                  url=f"https://www.linkedin.com/jobs/view/{jid}/")
            time.sleep(0.8)
    # descripcion solo de las que ya pasan los filtros baratos (titulo / pais / idioma)
    detalle = [jid for jid, v in cards.items()
               if familia_titulo(v["titulo"]) and gate_ubicacion(v)[0] and gate_idioma(v)[0]]
    for jid in detalle[:60]:
        try:
            raw = _get(f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{jid}")
        except Exception:
            continue
        txt = re.sub(r"<script[\s\S]*?</script>", " ", raw)
        txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", txt))
        cards[jid]["desc"] = txt[:9000]
        time.sleep(0.4)
    return list(cards.values())

WATCHLIST = os.path.join(BASE, "empresas.json")

def src_watchlist():
    """Pizarras publicas de las empresas (Greenhouse/Lever/Ashby).
    La ubicacion y la FECHA DE PUBLICACION ORIGINAL vienen del ATS, no de una bolsa que repromueve.
    `empresas.json` trae la lista de pizarras publicas (empresa, ats, slug, vacantes). Si el archivo
    falta o esta roto, esta fuente simplemente no aporta (devuelve []) y el motor sigue con las demas."""
    try:
        cfg = json.load(open(WATCHLIST))
    except Exception:
        return []
    print(f"  Watchlist  {len(cfg)} empresas")
    out = []
    for e in cfg:
        ats, slug = e.get("ats"), e.get("slug")
        try:
            if ats == "greenhouse":
                d = json.loads(_get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"))
                for j in d.get("jobs", []):
                    out.append(dict(fuente="Watchlist", titulo=j.get("title") or "",
                                    empresa=j.get("company_name") or slug.title(),
                                    ubicacion=(j.get("location") or {}).get("name") or "",
                                    fecha=(j.get("first_published") or j.get("updated_at") or "")[:10],
                                    desc="", sal_min=0, sal_max=0, moneda="USD",
                                    url=j.get("absolute_url") or "", _board=slug, _jid=j.get("id")))
            elif ats == "lever":
                d = json.loads(_get(f"https://api.lever.co/v0/postings/{slug}?mode=json"))
                for j in d if isinstance(d, list) else []:
                    c = j.get("categories") or {}
                    out.append(dict(fuente="Watchlist", titulo=j.get("text") or "", empresa=slug.title(),
                                    ubicacion=c.get("location") or "",
                                    fecha=datetime.fromtimestamp((j.get("createdAt") or 0)/1000).strftime("%Y-%m-%d"),
                                    desc=(j.get("descriptionPlain") or "")[:9000], sal_min=0, sal_max=0,
                                    moneda="USD", url=j.get("hostedUrl") or ""))
            elif ats == "ashby":
                d = json.loads(_get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}"))
                for j in d.get("jobs", []):
                    loc = j.get("location") or ""
                    if j.get("isRemote") and "remote" not in loc.lower():
                        loc = (loc + " " if loc else "") + "Remote"
                    out.append(dict(fuente="Watchlist", titulo=j.get("title") or "", empresa=slug.title(),
                                    ubicacion=loc, fecha=(j.get("publishedAt") or "")[:10],
                                    desc=(j.get("descriptionPlain") or "")[:9000], sal_min=0, sal_max=0,
                                    moneda="USD", url=j.get("jobUrl") or ""))
        except Exception:
            continue
    # el contenido de Greenhouse se pide solo para las que ya pasaron titulo / pais / idioma / remoto
    cand = [v for v in out if familia_titulo(v["titulo"]) and gate_ubicacion(v)[0]
            and gate_remoto(v)[0] and gate_idioma(v)[0] and not v["desc"]]
    for v in cand[:80]:
        try:
            d = json.loads(_get(f"https://boards-api.greenhouse.io/v1/boards/{v['_board']}/jobs/{v['_jid']}"))
            v["desc"] = html_unescape(re.sub(r"<[^>]+>", " ", d.get("content") or ""))[:9000]
        except Exception:
            pass
        time.sleep(0.2)
    return out

FUENTES = {"RemoteOK": src_remoteok, "Remotive": src_remotive, "Jobicy": src_jobicy,
           "Himalayas": src_himalayas, "WWR": src_wwr, "Watchlist": src_watchlist, "LinkedIn": src_linkedin}

# ---------------------------------------------------------------- gates
PAISES_EXCLUYENTES = ["us only", "usa only", "united states", "canada only", "uk only", "europe only",
                      "philippines", "india", "argentina", "brazil", "colombia", "chile", "peru",
                      "spain", "germany", "poland", "romania", "portugal", "japan", "australia",
                      "singapore", "nigeria", "kenya", "south africa", "emea only", "apac",
                      "africa", "asia only", "asia,", "oceania", "middle east"]
# paises LATAM que si pueden servir cuando la vacante es remota regional
PAISES_LATAM_REVISAR = ["colombia", "brazil", "brasil", "argentina", "chile", "peru", "perú",
                        "costa rica", "uruguay", "ecuador", "guatemala", "dominican"]
PAISES_OK = ["mexico", "méxico", "latam", "latin america", "americas", "worldwide", "anywhere",
             "global", "remote", "south america", "central america", "spanish"]

CIUDADES_FUERA = ["london", "dublin", "manchester", "edinburgh", "berlin", "munich", "hamburg", "paris", "lyon",
                  "madrid", "barcelona", "lisbon", "porto", "amsterdam", "rotterdam", "brussels", "zurich",
                  "vienna", "stockholm", "oslo", "copenhagen", "helsinki", "prague", "budapest", "athens",
                  "bucharest", "sofia", "warsaw", "krakow", "wroclaw", "wrocław", "gdansk", "poznan", "kyiv", "kiev", "istanbul", "moscow", "tel aviv",
                  "dubai", "abu dhabi", "riyadh", "cairo", "lagos", "nairobi", "cape town", "johannesburg",
                  "bengaluru", "bangalore", "hyderabad", "pune", "mumbai", "delhi", "noida", "gurgaon",
                  "manila", "cebu", "kuala lumpur", "jakarta", "bangkok", "hanoi", "ho chi minh", "taipei",
                  "tokyo", "osaka", "seoul", "sydney", "melbourne", "brisbane", "auckland", "toronto",
                  "vancouver", "montreal", "sao paulo", "são paulo", "rio de janeiro", "buenos aires",
                  "bogota", "bogotá", "medellin", "santiago", "lima", "quito", "montevideo",
                  "san francisco", "new york", "nyc", "seattle", "austin", "boston", "chicago", "denver",
                  "atlanta", "dallas", "houston", "miami", "los angeles", "san diego", "san jose",
                  "portland", "phoenix", "salt lake", "washington", "arlington", "bethesda", "waltham",
                  "bellevue", "redwood city", "palo alto", "mountain view", "sunnyvale", "cupertino",
                  "cambridge", "pittsburgh", "minneapolis", "st. louis", "nashville", "charlotte",
                  "raleigh", "orlando", "tampa", "irvine", "santa monica", "oakland", "sacramento",
                  "philadelphia", "detroit", "columbus", "indianapolis", "kansas city", "las vegas"]

# Provincias / estados de Canada y regiones de UK: "ONTARIO - REMOTE", "UNITED KINGDOM REMOTE".
# Se comparan por palabra completa. Cuidado con falsos positivos: "Ontario, California" es EE.UU.
# (lo atrapa la regla de siglas de estado, pero aqui abajo NO debe morir por "ontario"); aqui, si el
# token de provincia viene seguido de un estado de EE.UU., no lo tratamos como Canada.
PROVINCIAS_FUERA = ["ontario", "quebec", "québec", "british columbia", "alberta", "manitoba",
                    "saskatchewan", "nova scotia", "new brunswick", "newfoundland",
                    "prince edward island", "yukon", "nunavut", "northwest territories"]
REGIONES_UK = ["united kingdom", "uk", "england", "scotland", "wales", "northern ireland",
               "great britain", "gb"]
# Siglas de estado de EE.UU. que nunca son Mexico (para el chequeo de "Ontario, CA"/"Portland, OR").
# OJO: son siglas de 2 letras; NO incluye codigos de pais (evita que "MX" o "CDMX" se lean como estado).
ESTADOS_EEUU = r"(?:al|ak|az|ar|ca|co|ct|de|fl|ga|hi|id|il|in|ia|ks|ky|la|me|md|ma|mi|mn|ms|mo|mt|ne|nv|nh|nj|nm|ny|nc|nd|oh|ok|or|pa|ri|sc|sd|tn|tx|ut|vt|va|wa|wv|wi|wy|dc)"
# Nombre de pais Canada que debe morir aunque diga "remote": "Remote, Canada", "Canada - Remote".
CANADA_PALABRAS = ["canada", "canadá", "canadian"]

def _segmentos_ubic(u):
    """Parte la ubicacion en segmentos por ';' o '|' (ej. 'Remote - Canada; Remote - Mexico City, Mexico')."""
    return [s.strip() for s in re.split(r"[;|]", u or "") if s.strip()]

def _seccion_usa(u, seg=None):
    """True si el texto (o el segmento) apunta a EE.UU.: nombre del pais, sigla de estado 'City, ST',
    o 'US:'/'U.S.'. No confunde 'Ontario, CA' (California) ni atrapa Mexico."""
    l = (seg if seg is not None else u).lower()
    if re.search(r"\b(usa|u\.s\.?a?\.?|us[- ]based|us only|united states)\b", l):
        return True
    if re.search(r"(?:^|[\s\-:,(])us\s*:", l) or re.search(r"\bus\b\s*[-:]", l):
        return True
    # "City, ST" con sigla de estado de EE.UU. (solo si el token NO es MX/NL/etc.)
    if re.search(r",\s*" + ESTADOS_EEUU + r"\b(?![\w])", l):
        return True
    return False

# Países que nombran la sede real en "Headquarters:" (WWR) y que, si la ubicación es genérica
# ("Anywhere in the World"), NO son elegibles para el candidato. Solo se usa lo que el texto dice.
_HEADQ_PAISES_FUERA = [
    "united states", "usa", "u.s.", "us only", "canada", "united kingdom", "england", "scotland",
    "ireland", "poland", "germany", "france", "spain", "italy", "netherlands", "portugal", "romania",
    "czech", "hungary", "greece", "ukraine", "serbia", "bulgaria", "australia", "new zealand",
    "india", "philippines", "japan", "singapore", "china", "taiwan", "korea", "vietnam", "thailand",
    "indonesia", "malaysia", "turkey", "israel", "egypt", "pakistan", "bangladesh", "nigeria", "kenya",
    "south africa", "brazil", "brasil", "argentina", "chile", "peru", "perú", "colombia", "costa rica",
]
_HEADQ_OK = ["mexico", "méxico", "cdmx", "ciudad de mexico", "latam", "latin america", "americas",
             "worldwide", "anywhere", "global"]


def _headquarters(desc):
    """Devuelve el texto de 'Headquarters:' de la vacante (WWR lo pone al inicio del desc), o ''."""
    m = re.search(r"Headquarters\s*:\s*([^\n\r<]{1,80})", desc or "", re.I)
    if not m:
        return ""
    hq = re.sub(r"\s+", " ", m.group(1)).strip()
    # 'Headquarters: ignitionit.com URL: ...' -> no es un lugar; sin ciudad/pais/estado no se usa.
    hq = re.split(r"\s+URL\s*:", hq, 1, flags=re.I)[0].strip()
    return hq


def _headq_bloqueo(hq):
    """Si la sede declarada en 'Headquarters:' es un país/estado no elegible, devuelve el motivo de
    gate_ubicacion; si no dice nada concluyente (dominio, 'Remote', 'Global') devuelve ''.
    NO inventa: solo actúa cuando el texto nombra país, sigla de estado de EE.UU. o ciudad extranjera."""
    h = (hq or "").lower().strip()
    if not h:
        return ""
    if any(k in h for k in _HEADQ_OK):
        return ""
    # país extranjero explícito en la propia sede
    if any(re.search(r"\b" + re.escape(p) + r"\b", h) for p in _HEADQ_PAISES_FUERA + PAISES_EXCLUYENTES
           if p.strip() and any(c.isalpha() for c in p)):
        return f"pais no elegible (Headquarters: {hq[:40]})"
    # 'City, ST' con sigla de estado de EE.UU. ('San Francisco, CA')
    if _seccion_usa(h) or re.search(r",\s*" + ESTADOS_EEUU + r"\b(?![a-z])", h):
        return f"pais no elegible (Headquarters: {hq[:40]})"
    # ciudad extranjera conocida ('Wrocław, remote' -> wroclaw)
    if any(c in h for c in CIUDADES_FUERA):
        return f"pais no elegible (Headquarters: {hq[:40]})"
    return ""


def gate_ubicacion(v):
    u = (v["ubicacion"] or "").lower()
    if not u:
        return True, ""
    # 1) si nombra Mexico o LATAM, pasa (aunque tambien liste otros paises)
    if any(k in u for k in ("mexico", "méxico", "latam", "latin america", "americas",
                            "south america", "central america", "spanish")):
        return True, ""
    # 2) EE.UU. (nombre del pais, "US:", o "City, ST"): NO es elegible aunque diga "remote".
    #    Esto atrapa "Ontario, CA" (California) y "Remote - US: Select locations".
    if _seccion_usa(u):
        return False, f"pais no elegible ({v['ubicacion']})"
    # 2a) Canada explicito (nombre de pais o provincia): muere aunque diga "remote".
    #     "Ontario - Remote" (Toronto) muere por provincia; "Remote, Canada" por nombre de pais.
    if any(re.search(r"\b" + re.escape(k) + r"\b", u) for k in CANADA_PALABRAS):
        return False, f"pais no elegible ({v['ubicacion']})"
    if any(k in u for k in PAISES_EXCLUYENTES) or any(k in u for k in CIUDADES_FUERA):
        return False, f"pais no elegible ({v['ubicacion']})"
    # 2b) nombre de provincia de Canada o de region del Reino Unido suelto en la ubicacion.
    #   Ej: OpenAI "Ontario - Remote" (Toronto) y ElevenLabs "United Kingdom Remote".
    for p in PROVINCIAS_FUERA + REGIONES_UK:
        if re.search(r"\b" + re.escape(p) + r"\b", u):
            return False, f"pais no elegible ({v['ubicacion']})"
    # 2c) "CAN" (sigla de Canada) suelto: "Ontario, CAN" / "Remote, CAN".
    if re.search(r"\bcan\b", u):
        return False, f"pais no elegible ({v['ubicacion']})"
    # 2d) R3: si la ubicacion es generica ("Anywhere in the World"), el texto de la vacante suele
    #     declarar la sede real en 'Headquarters:' (WWR). Si esa sede es pais no elegible, muere.
    if re.search(r"anywhere|worldwide|world wide|global|^remote$", u):
        mot = _headq_bloqueo(_headquarters(v.get("desc") or ""))
        if mot:
            return False, mot
    # 3) "anywhere / worldwide / global / remote" sin pais: pasa
    return True, ""

# --- Ciudades de EE.UU./Canada que confirman que un segmento NO es Mexico (para ubicacion_txt).

IDIOMAS_OTROS = ["swahili", "somali", "romanian", "irish", "vietnamese", "russian", "german", "french",
                 "italian", "portuguese", "turkish", "arabic", "hebrew", "japanese", "korean", "chinese",
                 "mandarin", "thai", "indonesian", "dutch", "polish", "tagalog", "bengali", "hindi",
                 "urdu", "nepali", "burmese", "khmer", "swedish", "norwegian", "finnish", "czech",
                 "hungarian", "greek", "ukrainian", "serbian", "croatian", "bulgarian", "uzbek", "twi",
                 "welsh", "maori", "malay", "lithuanian", "slovenian", "slovak", "persian", "farsi",
                 "kazakh", "georgian", "armenian", "azerbaijani", "estonian", "latvian", "albanian",
                 "macedonian", "bosnian", "icelandic", "maltese", "catalan", "basque", "galician",
                 "yoruba", "igbo", "hausa", "amharic", "zulu", "afrikaans", "tamil", "telugu",
                 "gujarati", "marathi", "punjabi", "sinhala", "mongolian", "khmer"]

def gate_idioma(v):
    t = (v["titulo"] or "").lower()
    if any(k in t for k in ["spanish", "bilingual", "espanol"]):
        return True, ""
    if any(k in t for k in IDIOMAS_OTROS):
        return False, "pide otro idioma"
    if "ai trainers network" in t or "ai trainer" in t:
        return False, "red de entrenadores en otro idioma (no especifica espanol)"
    return True, ""

def gate_base_pais(v):
    m = re.search(r"based in ([a-z \.]+?)(?:[,.;]| and |$)", (v["desc"] or "").lower())
    if m:
        pais = m.group(1).strip()
        ok = ["mexico", "latam", "latin america", "western hemisphere", "americas", "anywhere", "remote"]
        if pais and not any(k in pais for k in ok):
            return False, f"la vacante se basa en {pais[:40]}"
    return True, ""

FAMILIAS = {
    "soporte": r"(customer|client|technical|bilingual)?\s*(support|service|experience|success|care|help\s?desk)",
    "operaciones": r"(operations?|ops)\b|coordinator|onboarding|lifecycle|intake|case\s?(management|intake)|back\s?office|order\s?(management|processing)",
    "evaluacion_ia": r"evaluator|reviewer|moderation|annotation|data\s?(labeling|quality)|ai\s?(trainer|tutor|quality)|content\s?(review|moderation)|quality\s?analyst|trust\s?(and|&)\s?safety",
    "analista_ops": r"(support|operations?|service|process)\s?(analyst|specialist)",
}
FAMILIA_BLOQUEADA = ["engineer", "developer", "designer", "architect", "scientist", "manager",
                     "director", "vp ", "head of", "chief", "recruiter", "sourcer", "accountant",
                     "nurse", "physician", "lawyer", "attorney", "translator", "interpreter", "writer", "editor",
                     "growth", "acquisition", "marketing", "lead generation", "community", "affiliate", "partnership",
                     "vice president", "president", "owner", "cto", "ciso", "coo", "cfo", "principal",
                     "field cto", "evangelist",
                     # --- familias fuera de perfil que se colaban por "operations" en el titulo ---
                     "legal", "paralegal", "counsel", "compliance", "contracts", "contract administrator",
                     "accounts payable", "accounts receivable", "bookkeeper", "financial analyst", "finance analyst",
                     "auditor", "tax", "treasury", "payroll", "licensed", "licensing", "accredited",
                     "software engineer", "data engineer", "devops", "sysadmin", "sre", "qa engineer",
                     # --- R3: RR.HH. no es perfil (se colaban por "operations": "HR Operations Team Lead") ---
                     "hr ", "human resources", "people operations", "people ops", "people team", "people partner",
                     "talent", "recruiting", "recruitment", "sourcing specialist", "workforce planning",
                     "compensation", "benefits administrator", "learning and development"]

# Regex de refuerzo: atrapa la familia aunque la palabra no este en la lista de arriba.
FAMILIA_BLOQUEADA_RE = re.compile(
    r"\b(legal|paralegal|in-house counsel|general counsel|compliance|contracts?|accounts (payable|receivable)|"
    r"bookkeep\w*|financial analyst|business analyst|auditor|tax (specialist|analyst|associate)|treasury|payroll|"
    r"software (engineer|developer)|data engineer|devops|sysadmin|site reliability|qa (engineer|analyst)|\bhr\b|\bpeople (operations|ops|team|partner)\b|\btalent\b|recruit\w*)\b")

def familia_titulo(titulo):
    t = (titulo or "").lower()
    # R2: "Customer Success Manager" / "Support Manager" son IC de soporte, no gestion. No morir por "manager".
    _mgr_ok = bool(re.search(r"(customer (success|support|service) manager|support (team )?manager|"
                             r"customer experience manager)", t))
    for mala in FAMILIA_BLOQUEADA:
        if mala in t and not (mala == "manager" and _mgr_ok):
            return None
    # refuerzo regex para familias legales/finanzas/ingenieria que no estuvieran en la lista
    if FAMILIA_BLOQUEADA_RE.search(t):
        return None
    for fam, patron in FAMILIAS.items():
        if re.search(patron, t):
            return fam
    return None

def gate_titulo(v):
    t = (v["titulo"] or "").lower()
    for bad in PERFIL["exclusiones_titulo"]:
        if bad in t:
            return False, f"titulo fuera de perfil ({bad.strip()})"
    if familia_titulo(v["titulo"]) is None:
        return False, "titulo fuera de familia (soporte / operaciones / evaluacion IA)"
    return True, ""

def gate_horas(v):
    d = v["desc"].lower()
    if "part-time" in d and "full-time" not in d:
        return False, "part-time (<35 h)"
    if re.search(r"\b(10|15|20)\s*(hours|hrs)\s*(per|/)\s*week", d):
        return False, "menos de 35 h/semana"
    return True, ""

def gate_ventas(v):
    t = (v["titulo"] or "").lower(); d = v["desc"].lower()
    if any(k in t for k in ["sales", "account executive", "sdr ", "business development"]):
        return False, "ventas / outbound"
    if any(k in d for k in ["quota", "cold call", "commission-only", "commission only"]):
        return False, "componente de ventas por cuota"
    return True, ""

def gate_paga(v):
    lo = v.get("sal_min") or 0
    if not lo:
        return True, "salario no publicado"
    mensual = lo / 12 if v.get("escala") == "anual" else lo
    if v.get("moneda") == "MXN":
        mensual_usd = mensual / 17.5
    else:
        mensual_usd = mensual
    if mensual_usd < PERFIL["filtros_duros"]["paga_mensual_min_usd"]:
        return False, f"paga por debajo del piso (~USD {int(mensual_usd)}/mes)"
    return True, ""

# --- Gate de años irreales (#4): si la descripcion pide N años y N > 10, muere.
# Cuidado: "in business for almost 30 years" (edad de la empresa, Ignition) NO es un requerimiento.
# Por eso exigimos contexto de requisito cerca del numero ("years of experience", "at least N years",
# "N+ years", "N years of ...").
_ANIOS_PAT = re.compile(r"(\d{1,2})\s*(?:\+|plus)?\s*(?:-|to|–)?\s*(?:\d{1,2}\s*)?\+?\s*years?\b", re.I)
_ANIOS_CTX = re.compile(r"(?:years?\s+of\s+[\w\s/]{0,40}(?:experience|background|track record)|"
                        r"(?:at least|minimum(?:\s+of)?|min\.?|requires?|requiring)\s+\d{1,2}\s*\+?\s*years?)", re.I)

def gate_anios(v):
    """Descarta vacantes que piden mas de 10 años CUANDO el numero es un requisito real de experiencia.
    Nota: 'in business for almost 30 years' (Ignition) es edad de la empresa, no un requisito, y NO se mata."""
    desc = re.sub(r"\s+", " ", html_unescape(re.sub(r"<[^>]+>", " ", v.get("desc") or "")))
    for m in _ANIOS_PAT.finditer(desc):
        n = int(m.group(1))
        if n <= 10:
            continue
        ventana = desc[max(0, m.start() - 50):m.end() + 50]
        # descartar frases sobre la edad/tamano de la empresa, no sobre el candidato
        if re.search(r"in business|been in business|founded|established|operating (for|since)|"
                     r"years? (of )?(serving|experience serving|in the industry)|company is|"
                     r"years? (ago|old)|since \d{4}", ventana, re.I):
            continue
        # experiencia acumulada del EQUIPO/liderazgo o historia de la empresa, NO del candidato (R1)
        if re.search(r"\b(combined|collective|team|leadership|across (?:the|our) (?:team|company|org)|"
                     r"years? (?:of )?history|company history)", ventana, re.I):
            continue
        # requerimiento real: "N+ years of experience", "at least/minimum N years", "N years experience"
        if re.search(r"\b\d{1,2}\s*\+?\s*(?:-|to)?\s*\d{0,2}\s*\+?\s*years?\b[^.]{0,40}?\b(experience|background|track record|in (support|operations|customer|billing|the field))", ventana, re.I) \
           or re.search(r"(at least|minimum( of)?|min\.?|requires?|requiring|must have)\s+\d{1,2}\s*\+?\s*years?", ventana, re.I):
            return False, f"años irreales ({n}+ años de experiencia)"
    return True, ""

def gate_turnos(v):
    """Turnos nocturnos o rotativos (y el nuevo corte de salida 17:00 CDMX, ver gate_salida)."""
    cfg = PERFIL.get("turnos") or {}
    if cfg.get("acepta_nocturnos") or cfg.get("acepta_turnos_rotativos"):
        return True, ""
    d = (v["desc"] or "").lower()
    patrones = [
        (r"midnight shift", "midnight shift"), (r"night shift", "night shift"),
        (r"overnight shift", "overnight shift"), (r"rotating shift", "rotating shift"),
        (r"rotat(?:e|ing|ion)\b", "rotating/rotation"), (r"shift rotation", "shift rotation"),
        (r"rotating schedule", "rotating schedule"), (r"shift schedule", "shift schedule"),
        (r"24/7 operation", "24/7 operation"), (r"work shift work", "shift work"),
        (r"third shift", "third shift"), (r"3rd shift", "3rd shift"),
        (r"graveyard shift", "graveyard shift"), (r"swing shift", "swing shift"),
        (r"weekend shift", "weekend shift"), (r"evening shift", "evening shift"),
        # horarios amplios / disponibilidad total (rompen la tarde del tatuaje)
        (r"\bany shifts?\b", "any shift"), (r"all shifts", "all shifts"), (r"every shift", "every shift"),
        (r"evenings?\s+(?:and|&|/)\s+weekends?|weekends?\s+(?:and|&|/)\s+evenings?",
         "evenings and weekends"),
        (r"evening and weekend availability", "evening/weekend availability"),
        (r"night and weekend availability", "night/weekend availability"),
        (r"flexible schedule including (?:nights?|evenings?|weekends?)", "flexible schedule incl. nights/evenings/weekends"),
        (r"(?:including|includes?)\s+(?:nights?|evenings?|weekends?)", "shift incl. nights/evenings/weekends"),
        (r"shift[- ]work", "shift work"), (r"multiple shifts", "multiple shifts"), (r"various shifts", "various shifts"),
    ]
    for p, etiqueta in patrones:
        if re.search(p, d):
            return False, f"turnos nocturnos o rotativos / disponibilidad amplia ({etiqueta})"
    return True, ""

# --- Gate de horario de salida (#5, revisado en R3): el candidato necesita terminar a mas tardar
# 17:00 hora local (configurable con filtros_duros.salida_max_cdmx).
# Mapeo con horario de verano de EE.UU. ya terminado (diciembre): Eastern = CST+1, Pacific = CST-2,
# Mountain = CST-1. Si NO se declara horario, NO morimos: se deja pasar y el riesgo lo avisa.
# _SALIDA_MAX / _HORA_MAX / _EXC_TXT / _EXC_MAX se calculan en _aplicar_perfil() a partir del perfil.
# Excepcion configurable (filtros_duros.salida_excepcion_cdmx): si el puesto es de IA, tiene fin de
# semana libre y paga bien, acepta terminar mas tarde. La ventana es corta y solo aplica a puestos de
# IA; lo demas muere igual. Si la clave no existe, no hay excepcion.

_IA_RE = re.compile(r"\b(ai|ia|artificial intelligence|machine learning|ml|llm|genai|generative|"
                    r"automation|automatizacion|data engineer|data scientist|prompt)\b", re.I)


def _es_puesto_ia(v):
    txt = f"{v.get('titulo') or ''} {v.get('desc') or ''}"
    return bool(_IA_RE.search(re.sub(r"<[^>]+>", " ", txt)))

# Zonas de EE.UU. y su offset en CDMX (CST) en diciembre. Con limites de LETRAS, no "\b": en Python "\b"
# corta antes del punto y por eso marcaba "est" dentro de "u.s.".
_ZONAS = {"pst": 2, "pdt": 2, "pt": 2, "pacific": 2,
          "mst": 1, "mdt": 1, "mt": 1, "mountain": 1,
          "cst": 0, "cdt": 0, "ct": 0, "central": 0,
          "est": -1, "edt": -1, "et": -1, "eastern": -1}
_ZONA_HR = re.compile(r"(?P<tz>(?:pst|pdt|pt|pacific|mst|mdt|mt|mountain|cst|cdt|ct|central|est|edt|et|eastern)"
                      r"(?![a-z]))", re.I)
_AP_LOOSE = r"(?:a\.\s?m\.|p\.\s?m\.|a\.\s?m|p\.\s?m|am|pm)"
_AMPMSUF = re.compile(r"[ \t,]*(" + _AP_LOOSE + r")(?![a-z])", re.I)
_TZ_AFUERA = re.compile(r"[ \t]*\(?[ \t]*(pst|pdt|pt|pacific|est|edt|et|eastern|cst|cdt|ct|central|"
                        r"mst|mdt|mt|mountain)[ \t]*(?:time|timezone)?[ \t]*\)?(?![a-z])", re.I)
# Candidato generico del LECTOR GENERAL: un numero 1-2 digitos que no sea fecha/hora/version (2026.12,
# v3.2, 9.5, 10:30). NO acepta am/pm: eso lo decide por separado _leer_extremo (asi "9:00 AM" no puede
# quedarse con el "AM" del extremo siguiente).
_NUM = re.compile(r"(?<![\d/.\-:])(?P<n>\d{1,2})(?:(?=[^\d.])|(?=\.\d{2}(?![\d])))")
# Lector especial HH:MM (24 h o con am/pm) — es el que reconoce "9:00 - 18:00", "9am–6pm", "9:00 AM PST".
_HHMM = re.compile(r"(?<![\d/.:\-])(?P<h>\d{1,2}):(?P<m>\d{2})(?![\d:])")
_SEP = re.compile(r"(?:[ \t\u00a0]*(?:-|–|—|~|to|until|till|a|hasta)[ \t\u00a0]*|[ \t\u00a0]+to[ \t\u00a0]+)", re.I)
_TZ_HR = re.compile(r"(?<![a-z])(pst|pacific|est|eastern|cst|central|mst|mountain|cdt|edt|pdt|et|pt|ct)(?![a-z])", re.I)
_TZ_MX = re.compile(r"cdmx|mexico city|ciudad de mexico|hora de mexico|central time|zona horaria", re.I)


def _hora_min(hh, mm, ap):
    h = int(hh); m = int(mm or 0)
    ap = (ap or "").lower().replace(" ", "").replace(".", "")
    if ap == "pm" and h != 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    return h * 60 + m


def _leer_extremo(desc, pos):
    """Lee un extremo de hora que empieza en desc[pos] (ya se sabe que es un numero).
    Devuelve dict(min=, ap=, tz=, end=) o None. Admite: "9", "9 AM", "9 PST", "9 AM PST", "9 p. m.",
    "9 hrs", "9:00", "9:00 AM PST", "18:00"."""
    m = _NUM.match(desc, pos)
    if not m:
        return None
    hh = int(m.group("n")); mm = 0; end = m.end()
    if desc[end:end + 1] == ":" and desc[end + 1:end + 3].isdigit():
        mm = int(desc[end + 1:end + 3]); end += 3
        if desc[end:end + 1].isdigit():
            return None                                   # 3+ digitos de minuto: no es hora
    if desc[end:end + 1] in ("h",) and re.match(r"hs?\b|hrs?\b", desc[end:]):
        return dict(min=hh * 60 + mm, ap="", tz="", end=re.match(r"hs?\b|hrs?\b", desc[end:]).end() + end,
                    sz=0)                                 # "9 hrs": duracion, no hora de reloj
    tz = ""
    zm = _ZONA_HR.match(desc, end, re.I)
    if zm:
        tz = zm.group("tz").strip().lower(); end = zm.end()
    ap = ""
    am = _AMPMSUF.match(desc, end)
    if am:
        ap = am.group(1); end = am.end()
        if not tz:                                        # "9 AM PST"
            zm = _ZONA_HR.match(desc, end, re.I)
            if zm:
                tz = zm.group("tz").strip().lower(); end = zm.end()
    has_pts = mm > 0 or (m.end() > pos and desc[pos:end].find(":") >= 0)
    return dict(min=_hora_min(hh, mm, ap), ap=ap, tz=tz, end=end, sz=has_pts)


def _rangos_hora(desc):
    """Devuelve [(min_ini_cdmx_o_local, min_fin, tz, texto)] de todos los rangos de horas que declare
    el texto. Reconoce '9am-6pm', '9:00 AM to 6:00 PM', '9:00 AM PST to 6:00 PM PST', '9 to 6 pm PST',
    'Office hours 9 to 6 (Central Time)', '9:00 - 18:00', '9:00–19:00', '9:00–18:00 p. m.'.
    NO lee '12-18 months', '2-3 years', '15 and 20 hours per week', 'Monday to Friday 9 to 5'
    (a menos que la hora final cruce meridiano, p.ej. '9 to 6 pm' -> es un horario real).
    No inventa zona: si no dice zona, tz='' y el llamador decide."""
    rangos = []
    i, n = 0, len(desc)
    while i < n:
        a = _leer_extremo(desc, i)
        if not a or a.get("sz") == 0:          # "9 hrs" no es rango de reloj
            i += 1
            continue
        sm = _SEP.match(desc, a["end"])
        if not sm:
            i = a["end"] if a["end"] > i else i + 1
            continue
        b = _leer_extremo(desc, sm.end())
        if not b or b.get("sz") == 0:
            i = max(a["end"], i + 1)
            continue
        fin_txt = b["end"]
        tz = a["tz"] or b["tz"]
        ap_i, ap_f = a["ap"], b["ap"]
        if not ap_f:
            am = _AMPMSUF.match(desc, b["end"])
            if am:                             # "9 to 6 pm", "9 a 6 p. m."
                ap_f = am.group(1); fin_txt = am.end()
        if not tz:
            zm = _TZ_AFUERA.match(desc, fin_txt)
            if zm:                             # "9 to 6 (Central Time)"
                tz = zm.group(1); fin_txt = zm.end()
        ini, fin = a["min"], b["min"]
        if ap_f and not ap_i:                  # "9 to 6 pm": 9 AM
            ini = _hora_min(int(_NUM.match(desc, i).group("n")), 0, ap_f)
        if not ap_f and not ap_i:
            # sin am/pm en ninguno de los dos: solo es rango de RELOJ si tiene HH:MM ("9:00 - 18:00").
            if ":" not in desc[i:a["end"]] and ":" not in desc[sm.end():b["end"]]:
                i = a["end"]; continue
        if not ap_f and ap_i and fin <= ini:
            fin += 12 * 60                     # "9am - 6" -> 6 pm
        if fin <= ini:
            fin += 12 * 60
        if tz:
            ini += _ZONAS.get(tz, 0) * 60
            fin += _ZONAS.get(tz, 0) * 60
        rangos.append((ini, fin, tz, desc[i:fin_txt].strip()[:40]))
        i = max(fin_txt, i + 1)
    return rangos


def _declara_horario(desc):
    """True solo si la vacante da HORAS CONCRETAS de reloj (rango tipo 9-6 / 9:00-18:00). Un 'shift',
    'business hours' o 'full-time' generico NO cuenta: es turno sin horas -> 'horario no declarado'."""
    return bool(_rangos_hora(re.sub(r"\s+", " ", html_unescape(re.sub(r"<[^>]+>", " ", desc or "")))))


def gate_salida(v):
    """Si el horario declarado termina despues de las 17:00 CDMX, muere. Si no se declara, pasa.
    Zona de EE.UU. en el rango o pegada a él -> se convierte a CDMX. Sin zona: solo se toma como CDMX
    si la vacante nombra CDMX/Mexico/Central; si es remoto generico no se inventa (pasa, con riesgo)."""
    desc = re.sub(r"\s+", " ", html_unescape(re.sub(r"<[^>]+>", " ", v.get("desc") or "")))
    desc_l = desc.lower()
    for ini, fin, tz, txt in _rangos_hora(desc):
        if not tz:
            # zona suelta en la ventana del rango ("Shift runs ... EST")
            p0 = max(0, desc_l.find(txt.lower()[:10]))
            tzm = _TZ_HR.search(desc_l, max(0, p0 - 160), min(len(desc_l), p0 + len(txt) + 80)) or \
                  _TZ_HR.search(desc_l[max(0, p0 - 160):min(len(desc_l), p0 + len(txt) + 80)])
            if tzm:
                ini += _ZONAS.get(tzm.group(1).lower(), 0) * 60
                fin += _ZONAS.get(tzm.group(1).lower(), 0) * 60
            elif not _TZ_MX.search(desc_l):
                continue                       # sin zona declarada y no es CDMX: no forzamos calculo
        if fin > _HORA_MAX:
            if _EXC_MAX and fin <= _EXC_MAX and _es_puesto_ia(v):
                v["_excepcion_salida"] = f"termina {txt[:24]} ({fin//60:02d}:{fin%60:02d} CDMX): pasa por excepcion IA, revisar fin de semana y paga"
                continue
            return False, f"termina despues de {_SALIDA_MAX} CDMX (turno {txt[:24]})"
    return True, ""

# ---- verificacion del pais en el ATS real (la etiqueta de la bolsa no es confiable)
ATS_CACHE = os.path.join(BASE, "ats_cache.json")
_ATS_MEM = None

def _ats_cache():
    global _ATS_MEM
    if _ATS_MEM is None:
        try:
            _ATS_MEM = json.load(open(ATS_CACHE))
        except Exception:
            _ATS_MEM = {}
    return _ATS_MEM

def _ats_guardar():
    try:
        json.dump(_ATS_MEM or {}, open(ATS_CACHE, "w"), ensure_ascii=False, indent=1)
    except Exception:
        pass

def _gh_job(jid, boards):
    """Pide un job de Greenhouse por id probando una lista de slugs (pizarras). Devuelve el dict o None."""
    for slug in boards:
        try:
            d = json.loads(_get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{jid}"))
            if d.get("id") or d.get("title"):
                return d, slug
        except Exception:
            continue
    return None, None

# Dominios propios que enlazan a Greenhouse con ?gh_jid=: hay que resolver el slug del board.
DOMINIO_GH = {
    "jobs.dropbox.com": ["dropbox"], "dropbox.com": ["dropbox"],
    "www.samsara.com": ["samsara"], "samsara.com": ["samsara"],
    "www.instacart.com": ["instacart"], "instacart.com": ["instacart"],
    "www.etsy.com": ["etsy"], "www.duolingo.com": ["duolingo"], "duolingo.com": ["duolingo"],
    "www.airtable.com": ["airtable"], "www.figma.com": ["figma"], "www.notion.so": ["notion"],
    "www.redditinc.com": ["reddit"], "www.cloudflare.com": ["cloudflare"], "www.stripe.com": ["stripe"],
    "stripe.com": ["stripe"], "www.gusto.com": ["gusto"], "www.brex.com": ["brex"],
    "careers.datadoghq.com": ["datadog"], "www.datadoghq.com": ["datadog"],
    "www.affirm.com": ["affirm"], "www.roblox.com": ["roblox"], "www.twitch.tv": ["twitch"],
    "www.coinbase.com": ["coinbase"], "www.zoom.us": ["zoom"], "zoom.us": ["zoom"],
    "www.dropbox.jobs": ["dropbox"], "careers.roblox.com": ["roblox"],
}

def _gh_slugs_para(url, empresa):
    """Ordena los slugs candidatos de Greenhouse para una URL de dominio propio con gh_jid.
    Prioriza el mapa por dominio, luego el slug de la empresa; como ultimo recurso, el dominio padre."""
    from urllib.parse import urlparse
    cands = []
    try:
        host = (urlparse(url).netloc or "").lower()
    except Exception:
        host = ""
    for k in (host, host.replace("www.", ""), "www." + host.replace("www.", "")):
        for s in DOMINIO_GH.get(k, []):
            if s not in cands:
                cands.append(s)
    if empresa:
        for s in (_slug(empresa), _slug(empresa.replace("Inc.", "").replace("Inc", ""))):
            if s and s not in cands:
                cands.append(s)
    if not cands and host:
        base = host.replace("www.", "").split(".")[0]
        if base and base not in ("jobs", "careers", "job"):
            cands.append(_slug(base))
    return cands

def _gh_jid_de_url(url):
    """Saca el job id de Greenhouse de una URL con ?gh_jid=NNN o /jobs/NNN."""
    m = re.search(r"[?&]gh_jid=(\d+)", url or "")
    if m:
        return m.group(1)
    m = re.search(r"(?:job-boards|boards)\.greenhouse\.io/([^/]+)/jobs/(\d+)", url or "")
    return m.group(2) if m else None

def _ats_info(url):
    """Devuelve (ubicacion_real, texto) leyendo el ATS cuando es Greenhouse, Lever o Ashby.
    Tambien cachea la FECHA DE PUBLICACION ORIGINAL del ATS para la columna Dias (#3)."""
    if not url:
        return None, ""
    cache = _ats_cache()
    if url in cache:
        return cache[url].get("loc"), cache[url].get("txt", "")
    loc, txt, fecha = None, "", None
    try:
        # 0) gh_jid en dominio propio (Dropbox, Samsara...) o board directo: resolver slug y leer el job.
        jid = _gh_jid_de_url(url)
        if jid:
            boards = []
            m = re.search(r"(?:job-boards|boards)\.greenhouse\.io/([^/]+)/", url)
            if m:
                boards = [m.group(1)]
            else:
                boards = _gh_slugs_para(url, None) or []
                # intentar tambien el slug guardado en la vacante via cache empresa
            d, slug = _gh_job(jid, boards or [None])
            if d:
                loc = (d.get("location") or {}).get("name") or ""
                txt = re.sub(r"<[^>]+>", " ", d.get("content") or "")
                fecha = d.get("first_published") or d.get("updated_at") or ""
        else:
            m = re.search(r"jobs\.lever\.co/([^/]+)/([0-9a-f-]{20,})", url)
            if m:
                d = json.loads(_get(f"https://api.lever.co/v0/postings/{m.group(1)}/{m.group(2)}"))
                loc = ((d.get("categories") or {}).get("location")) or ""
                txt = (d.get("descriptionPlain") or "") + " " + (d.get("additionalPlain") or "")
                ca = d.get("createdAt") or 0
                fecha = datetime.fromtimestamp(ca / 1000, tz=timezone.utc).strftime("%Y-%m-%d") if ca else ""
            else:
                m = re.search(r"jobs\.ashbyhq\.com/([^/]+)/([0-9a-f-]{20,})", url)
                if m:
                    # Ashby publica el tablero completo (no hay endpoint por id): buscamos el id.
                    d = json.loads(_get(f"https://api.ashbyhq.com/posting-api/job-board/{m.group(1)}"))
                    for j in d.get("jobs", []):
                        if m.group(2).lower() in (j.get("jobUrl") or "").lower() or str(j.get("id")) == m.group(2):
                            loc = j.get("location") or ""
                            txt = j.get("descriptionPlain") or ""
                            fecha = (j.get("publishedAt") or j.get("createdAt") or "")[:10]
                            break
    except Exception:
        return None, ""
    if loc is not None or txt:
        cache[url] = dict(loc=loc, txt=txt[:4000], fecha=(fecha or "")[:10])
        _ats_guardar()
    return loc, txt

def _es_url_ats(url):
    """True si la URL es una pagina de ATS legible directamente (Greenhouse board o gh_jid propio,
    Lever, Ashby). No incluye bolsas (RemoteOK, WWR...)."""
    if not url:
        return False
    if re.search(r"(job-boards|boards)\.greenhouse\.io/|jobs\.lever\.co/|jobs\.ashbyhq\.com/", url):
        return True
    return bool(re.search(r"[?&]gh_jid=\d+", url))

def _fecha_ats(url, empresa=None, titulo=None):
    """Fecha de publicacion en el ATS (Greenhouse first_published, Ashby publishedAt, Lever createdAt).
    Usa el cache poblado en _ats_info / src_watchlist. Devuelve '' si no aplica o no se pudo leer."""
    if not url:
        return ""
    # 1) link directo a un ATS (incluye dominio propio con gh_jid): leer del cache si esta, o pedirlo
    if _es_url_ats(url):
        _ats_info(url)  # puebla cache[fecha]
        f = (_ats_cache().get(url) or {}).get("fecha", "")
        if f:
            return f
        # sin fecha en el job puntual: buscar en la pizarra de la empresa
        alt = _ats_por_empresa(empresa, titulo)
        if alt and alt[1]:
            _ats_info(alt[1])
            return (_ats_cache().get(alt[1]) or {}).get("fecha", "")
        return ""
    # 2) enlace intermedio (WWR/bolsa): resolver al ATS real y pedir su fecha
    real = _resolver_url_ats(url)
    if real and _es_url_ats(real):
        _ats_info(real)
        f = (_ats_cache().get(real) or {}).get("fecha", "")
        if f:
            return f
    # 3) WWR esconde el link al ATS: buscar la vacante en la pizarra de la empresa por titulo.
    alt = _ats_por_empresa(empresa, titulo)
    if alt and alt[1]:
        _ats_info(alt[1])
        return (_ats_cache().get(alt[1]) or {}).get("fecha", "")
    return ""

CODIGOS_PAIS = {"au": "australia", "us": "united states", "usa": "united states", "ca": "canada",
                "uk": "united kingdom", "gb": "united kingdom", "in": "india", "ph": "philippines",
                "br": "brazil", "de": "germany", "pl": "poland", "ro": "romania", "pt": "portugal",
                "es": "spain", "jp": "japan", "sg": "singapore", "ng": "nigeria", "ke": "kenya",
                "za": "south africa", "ie": "ireland", "fr": "france", "it": "italy", "nl": "netherlands",
                "ar": "argentina", "cl": "chile", "pe": "peru", "cr": "costa rica", "mx": "mexico",
                "co": "colombia", "latam": "latam", "amer": "americas"}

def _resolver_url_ats(url):
    """WWR y bolsas intermedias enlazan a su propia pagina: hay que sacar el link real al ATS."""
    if not url:
        return None
    if re.search(r"(job-boards|boards)\.greenhouse\.io/|jobs\.lever\.co/|jobs\.ashbyhq\.com/|apply\.workable\.com/", url):
        return url
    cache = _ats_cache()
    k = url + "#res"
    if k in cache:
        return cache[k].get("loc")
    destino = None
    try:
        html = _get(url)
        for m in re.finditer(r"https?://[^\"'\s<>]+", html):
            u = html_unescape(m.group(0))
            if re.search(r"(job-boards|boards)\.greenhouse\.io/|jobs\.lever\.co/|jobs\.ashbyhq\.com/|apply\.workable\.com/", u):
                destino = u
                break
    except Exception:
        return None
    cache[k] = dict(loc=destino, txt="")
    _ats_guardar()
    return destino

def _slug(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())

def _ats_por_empresa(empresa, titulo):
    """Cuando la bolsa esconde el link al ATS (WWR pide login), busca la vacante en la
    pizarra publica de Greenhouse/Lever con el nombre de la empresa y el titulo."""
    if not empresa or not titulo:
        return None
    cache = _ats_cache()
    k = f"emp::{_slug(empresa)}"
    if k in cache and cache[k].get("txt"):
        board = json.loads(cache[k]["txt"])
    else:
        board = []
        for slug in (_slug(empresa), _slug(empresa.replace("Inc.", "").replace("Inc", ""))):
            try:
                d = json.loads(_get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"))
                board = [[j.get("title"), (j.get("location") or {}).get("name"), j.get("absolute_url")]
                         for j in d.get("jobs", [])]
                break
            except Exception:
                continue
        cache[k] = dict(loc=None, txt=json.dumps(board, ensure_ascii=False))
        _ats_guardar()
    if not board:
        return None
    t = set(re.findall(r"[a-z]{3,}", (titulo or "").lower()))
    mejor, mejor_punt = None, 0.0
    for tit, loc, url in board:
        s = set(re.findall(r"[a-z]{3,}", (tit or "").lower()))
        if not t or not s:
            continue
        punt = len(t & s) / len(t | s)
        if punt > mejor_punt:
            mejor, mejor_punt = (loc or "", url), punt
    if mejor and mejor_punt >= 0.55:
        return mejor
    return None

PAISES_ELEGIBLES = ["mexico", "méxico", "latam", "latin america", "americas", "south america",
                    "central america", "worldwide", "anywhere", "global", "world wide"]
PAISES_OTROS = ["united states", "usa", "canada", "australia", "new zealand", "united kingdom", "ireland",
                "india", "philippines", "spain", "france", "germany", "italy", "netherlands", "poland",
                "portugal", "romania", "brazil", "brasil", "argentina", "chile", "peru", "perú", "colombia",
                "costa rica", "nigeria", "kenya", "south africa", "japan", "singapore", "china", "taiwan",
                "korea", "vietnam", "thailand", "indonesia", "malaysia", "turkey", "israel", "egypt",
                "pakistan", "bangladesh", "ukraine", "serbia", "bulgaria", "czech", "hungary", "greece"]

def _paises_en(texto):
    """Saca los paises mencionados en una cadena tipo 'REMOTE, AU' o 'Remote, Brazil; Remote, Mexico'."""
    l = (texto or "").lower()
    hallados = set()
    for p in PAISES_ELEGIBLES + PAISES_OTROS:
        if re.search(r"\b" + re.escape(p) + r"\b", l):
            hallados.add(p)
    for t in re.findall(r"[a-z]{2}", l):
        if t in CODIGOS_PAIS and not any(CODIGOS_PAIS[t] in h for h in hallados):
            hallados.add(CODIGOS_PAIS[t])
    return hallados

def gate_ats(v):
    """El anuncio debe declarar pais elegible en su propio ATS.
    La etiqueta de la bolsa miente: Smartsheet decia 'Anywhere in the World' y el ATS decia 'REMOTE, AU'."""
    u = (v["ubicacion"] or "").lower()
    if not re.search(r"anywhere|worldwide|world wide|global|remote|latam|latin america|^$", u):
        return True, ""
    real = _resolver_url_ats(v.get("url") or "")
    if real and v.get("empresa"):
        s = _slug(v["empresa"])[:8]
        if s and s not in _slug(real):
            real = None      # era un enlace de patrocinador en la pagina, no el ATS de la vacante
    loc, _ = _ats_info(real or "")
    if not loc:
        alt = _ats_por_empresa(v.get("empresa"), v.get("titulo"))
        if alt:
            loc = alt[0]
    if not loc:
        v["_ats_sin_verificar"] = True
        return True, ""
    paises = _paises_en(loc)
    if paises & set(PAISES_ELEGIBLES):
        return True, ""
    otros = paises - set(PAISES_ELEGIBLES)
    if otros:
        return False, f"el ATS la ubica en {loc.strip()[:40]}"
    return True, ""


# --- Ciudades/municipios donde un puesto presencial o hibrido SI le sirve (#5):
# CDMX + municipios conurbados del Edomex con traslado <=45 min.
CDMX_EDOMEX = ["cdmx", "ciudad de mexico", "ciudad de méxico", "mexico city", "distrito federal", " df ",
               "naucalpan", "tlalnepantla", "ecatepec", "huixquilucan", "atizapan", "atizapán",
               "cuautitlan izcalli", "cuautitlán izcalli", "tultitlan", "tultitlán", "nezahualcoyotl",
               "nezahualcóyotl", "chimalhuacan", "chimalhuacán", "ixtapaluca", "valle de chalco",
               "tecamac", "tecamac", "tecamác", "coacalco", "nicolas romero", "nicolás romero",
               "estado de mexico", "estado de méxico", "edomex", "toluca"]
# Otras ciudades de Mexico donde un presencial NO le sirve (fuera de CDMX/Edomex).
CIUDADES_MX_FUERA = ["guadalajara", "monterrey", "queretaro", "querétaro", "puebla", "tijuana", "merida",
                     "mérida", "leon", "león", "cancun", "cancún", "aguascalientes", "chihuahua", "hermosillo",
                     "culiacan", "culiacán", "morelia", "oaxaca", "veracruz", "saltillo", "torreon", "torreón",
                     "san luis potosi", "san luis potosí", "mexicali", "tampico", "villahermosa", "tuxtla"]

def _es_cdmx_edomex(texto):
    t = " " + (texto or "").lower() + " "
    if any(k in t for k in ("cdmx", "ciudad de mexico", "ciudad de méxico", "mexico city",
                            "estado de mexico", "estado de méxico", "edomex")) and \
       not any(" " + c + " " in t for c in ("guadalajara", "monterrey", "puebla", "tijuana")):
        return True
    if any(" " + c + " " in t for c in ["naucalpan", "tlalnepantla", "ecatepec", "huixquilucan", "atizapan",
                                        "atizapán", "cuautitlan izcalli", "cuautitlán izcalli", "tultitlan",
                                        "tultitlán", "nezahualcoyotl", "nezahualcóyotl", "chimalhuacan",
                                        "chimalhuacán", "ixtapaluca", "valle de chalco", "tecamac", "tecamac",
                                        "tecamác", "coacalco", "nicolas romero", "nicolás romero", "toluca"]):
        return True
    return False

def gate_ubicacion_presencial(v, motivo):
    """presencial/hibrido: SOLO pasa si es CDMX o municipio conurbado del Edomex.
    Si es otra ciudad de Mexico, o la ubicacion no confirma CDMX/Edomex, muere."""
    u = (v["ubicacion"] or "")
    if _es_cdmx_edomex(u):
        return True, ""
    if any(c in u.lower() for c in CIUDADES_MX_FUERA):
        return False, f"presencial/hibrido fuera de CDMX ({u[:28]})"
    # ubicacion generica ("Hybrid", "On-site", "Mexico" sin ciudad): no es CDMX confirmada -> muere
    return False, f"presencial/hibrido sin sede CDMX/Edomex ({u[:28] or 'n/d'})"

def gate_remoto(v):
    """LinkedIn ignora f_WT=2 en la API de invitado: el remoto se verifica aqui.
    Presencial/hibrido YA NO muere en bloque: solo pasa si es CDMX o municipio del Edomex (#5).
    B3: una ubicacion de ATS que lista solo la ciudad (sin 'remote' ni 'hybrid') NO muere por
    'no declara remoto': si es CDMX/Edomex vive; si es otra ciudad MX muere con motivo claro."""
    u = (v["ubicacion"] or "").lower()
    d = (v["desc"] or "").lower()
    if re.search(r"remote|remoto|home office|teletrabajo|anywhere|worldwide|world wide|global", u):
        return True, ""
    if re.search(r"fully remote|100% remote|remote[- ]first|fully-remote|trabajo remoto|posicion remota|puesto remoto", d):
        return True, ""
    if re.search(r"\bhybrid|hibrido|híbrido|on-?site|presencial", d) or \
       re.search(r"\bhybrid|hibrido|híbrido|on-?site|presencial", u):
        return gate_ubicacion_presencial(v, "presencial o hibrido")
    # sin modalidad explicita: decidir por la ciudad de la ubicacion
    if _es_cdmx_edomex(u):
        return True, ""  # presencial/hibrido en CDMX o conurbado Edomex: servible
    if any(c in u for c in CIUDADES_MX_FUERA):
        return False, f"presencial fuera de CDMX ({v['ubicacion'][:28]})"
    return False, "no declara remoto"

# --- Excluir vacantes a las que el candidato YA aplico (#2). Match tolerante: mismo id/slug de ATS en la URL,
#     o misma empresa + titulo normalizado (sin acentos, sin stopwords, sin seniority).
APLICADAS = os.path.join(BASE, "aplicadas.json")
_APLICADAS_MEM = None

def _norm_titulo(t):
    t = (t or "").lower()
    t = "".join(c for c in __import__("unicodedata").normalize("NFKD", t) if not __import__("unicodedata").combining(c))
    t = re.sub(r"\b(senior|sr|jr|junior|lead|ii|iii|i|remote|remoto|full time|full-time|part time)\b", " ", t)
    return re.sub(r"[^a-z0-9]", "", t)

def _norm_empresa(e):
    e = (e or "").lower()
    e = "".join(c for c in __import__("unicodedata").normalize("NFKD", e) if not __import__("unicodedata").combining(c))
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\b(inc|llc|ltd|corp|sa|s a|the)\b", "", e))

def _url_ats_key(u):
    """id/slug estable de una URL de ATS para comparar aunque cambien parametros/utm."""
    if not u:
        return ""
    m = re.search(r"(greenhouse\.io/[^/]+/jobs/\d+|lever\.co/[^/]+/[0-9a-f-]{20,}|ashbyhq\.com/[^/]+/[0-9a-f-]{20,})", u, re.I)
    return m.group(1).lower() if m else ""

def _aplicadas():
    global _APLICADAS_MEM
    if _APLICADAS_MEM is None:
        try:
            _APLICADAS_MEM = json.load(open(APLICADAS))
        except Exception:
            _APLICADAS_MEM = []
    return _APLICADAS_MEM

def gate_aplicada(v):
    """Si la vacante ya fue enviada (misma URL de ATS, o misma empresa+titulo), la marca y la saca de candidatas."""
    urls_ap = {_url_ats_key(a.get("url")) for a in _aplicadas() if a.get("url")}
    urls_ap.discard("")
    ukey = _url_ats_key(v.get("url") or "")
    if ukey and ukey in urls_ap:
        v["_ya_aplicada"] = True
        return False, "YA APLICADA"
    emp = _norm_empresa(v.get("empresa")); tit = _norm_titulo(v.get("titulo"))
    if emp and tit:
        for a in _aplicadas():
            if _norm_empresa(a.get("empresa")) == emp and _norm_titulo(a.get("puesto")) == tit:
                v["_ya_aplicada"] = True
                return False, "YA APLICADA"
    return True, ""

GATES = [("ubicacion", gate_ubicacion), ("remoto", gate_remoto), ("idioma", gate_idioma), ("titulo", gate_titulo),
         ("base_pais", gate_base_pais), ("horas", gate_horas), ("ventas", gate_ventas), ("turnos", gate_turnos),
         ("salida", gate_salida), ("anios", gate_anios), ("aplicada", gate_aplicada),
         ("paga", gate_paga), ("ats", gate_ats)]

# ---------------------------------------------------------------- score
GRUPOS = {
    "soporte al cliente": ["customer support", "customer service", "support representative", "help desk", "inbox", "customer experience"],
    "colas y tickets": ["ticket", "queue", "zendesk", "caseload", "backlog", "sla"],
    "escalamiento": ["escalat", "de-escalat", "incident", "complaint"],
    "cobros y reembolsos": ["billing", "refund", "chargeback", "payment", "invoice", "reconcil"],
    "pedidos y logistica": ["order", "fulfillment", "shipment", "delivery", "logistics"],
    "documentacion y procesos": ["sop", "documentation", "knowledge base", "process improvement", "runbook", "playbook", "macro"],
    "coordinacion": ["coordinat", "cross-functional", "stakeholder", "vendor"],
    "reportes y metricas": ["report", "dashboard", "metrics", "kpi", "google sheets", "excel"],
    "IA y evaluacion": ["ai-powered", "ai tools", "ai ", "artificial intelligence", "model output", "annotat", "evaluat", "labeling"],
    "dispatch y rutas": ["dispatch", "routing", "scheduling"],
}

def score_vacante(v):
    texto = (v["titulo"] + " " + (v["desc"] or "")[:3000]).lower()
    fam = familia_titulo(v["titulo"]) or ""
    # responsabilidades
    hallados = [g for g, kws in GRUPOS.items() if any(k in texto for k in kws)]
    s_resp = min(1.0, len(hallados) / 6.0)
    # herramientas
    tools = [t for t in PERFIL["herramientas"] if t in texto]
    s_tools = min(1.0, len(tools) / 3.0)
    # seniority (ignora frases de edad/tamano de la empresa como "in business for 30 years")
    m = None
    for cand in re.finditer(r"(\d+)\+?\s*(?:-\s*\d+\s*)?years?", texto):
        ctx = texto[max(0, cand.start() - 40):cand.end() + 20]
        if re.search(r"in business|founded|established|since \d{4}|history", ctx):
            continue
        m = cand
        break
    req = int(m.group(1)) if m else 0
    if req and req > 8:
        s_sen = 0.3
    elif req and req > 5:
        s_sen = 0.7
    elif req:
        s_sen = 1.0
    else:
        s_sen = 0.75
    # idioma / mercado
    if any(k in texto for k in ["bilingual", "spanish", "español", "latam", "latin america"]):
        s_lang = 1.0
    elif "english" in texto:
        s_lang = 0.85
    else:
        s_lang = 0.6
    w = PERFIL["pesos_score"]
    score = round(100 * (w["responsabilidades"] * s_resp + w["herramientas"] * s_tools +
                         w["seniority"] * s_sen + w["idioma_mercado"] * s_lang))
    razones = ([f"familia: {fam}"] if fam else []) + hallados[:3] + ([f"herramientas: {', '.join(tools[:3])}"] if tools else [])
    riesgos = []
    if req and req > 5 and gate_anios(v)[0] is not False:
        # solo avisar si el "N años" NO es un requisito irreal ya filtrado y no es edad de empresa
        riesgos.append(f"pide {req}+ anios")
    if any(k in texto for k in ["night shift", "overnight", "rotating", "24/7", "on-call"]):
        riesgos.append("turnos / on-call")
    if any(k in texto for k in ["pacific time", "pst", "est ", "eastern time"]):
        riesgos.append("zona horaria de EE.UU. (verificar hora de salida)")
    if re.search(r",\s*(ca|ny|tx|wa|ma|il|co|ga|az|or|fl|nc|tn|ut|pa|oh|mi|mn|mo|va|md|nj)\b",
                 (v["ubicacion"] or "").lower()):
        riesgos.append("sede en EE.UU. (remoto no confirmado)")
    if not v.get("sal_min"):
        riesgos.append("salario no publicado")
    if "degree" in texto or "bachelor" in texto:
        riesgos.append("pide titulo universitario")
    if "salesforce" in texto and "salesforce" not in [t for t in tools]:
        riesgos.append("maneja Salesforce (no esta en tu CV)")
    if not re.search(r"\b(remote|remoto|home office|teletrabajo|anywhere|work from home|distancia)\b", texto) \
       and not _es_cdmx_edomex(v.get("ubicacion")):
        riesgos.append("no declara remoto (verificar)")
    return score, razones, riesgos, dict(resp=round(s_resp*100), tools=round(s_tools*100),
                                         sen=round(s_sen*100), lang=round(s_lang*100))

# ---------------------------------------------------------------- utilidades
def dias_desde(fecha):
    try:
        d = datetime.strptime(fecha, "%Y-%m-%d").date()
        return (datetime.now().date() - d).days
    except Exception:
        return None

VENTANA_DIAS = 3  # regla por defecto: no se trabaja una vacante pasados 3 dias de publicado (configurable)

def fuera_ventana(dias):
    """True si la vacante ya supero la ventana de trabajo de 72h (>3 dias desde publicacion).
    None (sin fecha) NO se considera fuera de ventana: no se inventa antiguedad."""
    return dias is not None and dias > VENTANA_DIAS

def semaforo(dias, score):
    if dias is None:
        return "sin fecha"
    if dias <= 1:
        return "VERDE"
    if dias <= 3:
        return "AMBAR"
    return "ROJO"

def salario_txt(v):
    lo, hi = v.get("sal_min") or 0, v.get("sal_max") or 0
    if not lo and not hi:
        return "no publicado"
    suf = "/anio" if v.get("escala") == "anual" else ""
    if lo and hi:
        return f"{v.get('moneda','USD')} {lo:,.0f}-{hi:,.0f}{suf}"
    return f"{v.get('moneda','USD')} {lo or hi:,.0f}{suf}"

def _seg_elegible(seg):
    """True si un segmento de ubicacion es elegible para el candidato (Mexico/LATAM/CDMX/Edomex remoto o presencial)."""
    l = (seg or "").lower()
    if any(k in l for k in ("mexico", "méxico", "latam", "latin america", "americas", "south america",
                            "central america")) or _es_cdmx_edomex(l):
        return not _seccion_usa(l, l)
    return False

def ubicacion_txt(v, ancho=60):
    """Columna Ubicacion: si hay segmento(s) elegible(s), los muestra primero y resume el resto con '(+N)'.
    Ej. Dropbox 'Remote - Canada: ...; Remote - Mexico City, Mexico; Remote - US: ...' ->
        'Remote - Mexico City, Mexico (+2)'. Si no hay elegible, la ubicacion original tal cual.
    Trunca a `ancho` (45-60). No inventa: solo resume lo que trae la fuente."""
    full = re.sub(r"\s+", " ", (v.get("ubicacion") or "").strip())
    if not full:
        return "n/d"
    segs = _segmentos_ubic(full)
    if len(segs) <= 1:
        return full[:ancho]
    eleg = [s for s in segs if _seg_elegible(s)]
    if not eleg:
        return full[:ancho]
    resto = len(segs) - len(eleg)
    base = "; ".join(eleg)
    suf = f" (+{resto})" if resto else ""
    if len(base) + len(suf) <= ancho:
        return base + suf
    # el segmento elegible mas corto (mas legible) + sufijo
    base = min(eleg, key=len)
    return (base[:ancho - len(suf) - 4] + "..." + suf) if len(base) + len(suf) > ancho else base + suf

def _split_motivos(s):
    """Parte un motivo compuesto por '; ' SOLO a nivel de parentesis 0, para no romper
    'pais no elegible (San Francisco, CA; Seattle, WA)'. Robusto ante parentesis sin cerrar."""
    partes, buf, prof = [], [], 0
    i = 0
    while i < len(s):
        c = s[i]
        if c == "(":
            prof += 1
        elif c == ")":
            prof = max(0, prof - 1)
        if c == ";" and prof == 0 and s[i:i + 2] == "; ":
            partes.append("".join(buf)); buf = []; i += 2; continue
        buf.append(c); i += 1
    if buf:
        partes.append("".join(buf))
    return [p for p in partes if p.strip()]

def _bucket_motivo(motivo):
    """Categoria legible del motivo, sin el detalle de ubicacion (evita el bug 'pais no elegible  Remote)').
    Si el motivo es un detalle ('el ATS la ubica en X', 'la vacante se basa en X') se colapsa a su prefijo."""
    m = re.sub(r"\s+", " ", (motivo or "").strip())
    for pref in ("el ats la ubica en", "la vacante se basa en"):
        if m.lower().startswith(pref):
            return pref
    m = re.split(r"\s*\(|\s*:\s*", m, 1)[0].strip()
    return m if m else ""

def key_dedupe(v):
    emp = re.sub(r"\W+", "", (v["empresa"] or "").lower())
    tit = re.sub(r"\W+", "", (v["titulo"] or "").lower())[:40]
    if not emp:
        return ("url", v.get("url") or tit)
    return (emp, tit)

# ---------------------------------------------------------------- main
def main():
    # --help: muestra la ayuda del docstring y sale sin tocar el perfil ni la red.
    if "--help" in sys.argv or "-h" in sys.argv:
        print(__doc__.strip())
        return
    # --perfil RUTA: perfil alterno. Prioridad: --perfil > RADAR_PERFIL > perfil.json del script.
    ruta_perfil = None
    if "--perfil" in sys.argv:
        i = sys.argv.index("--perfil")
        if i + 1 >= len(sys.argv):
            print("Falta la ruta despues de --perfil.", file=sys.stderr)
            sys.exit(1)
        ruta_perfil = sys.argv[i + 1]
    cargar_perfil(ruta_perfil, strict=True)
    extra = []
    if "--extra" in sys.argv:
        extra = json.load(open(sys.argv[sys.argv.index("--extra") + 1]))
    crudo, errores = [], {}
    fuentes = dict(FUENTES)
    if "--sin-linkedin" in sys.argv:
        fuentes.pop("LinkedIn", None)
    for nombre, fn in fuentes.items():
        try:
            r = fn()
            crudo += r
            print(f"  {nombre:<10} {len(r):>4} vacantes")
        except Exception as e:
            errores[nombre] = f"{type(e).__name__}: {e}"
            print(f"  {nombre:<10} ERROR {errores[nombre][:60]}")
    if extra:
        crudo += extra
        print(f"  {'Manual':<10} {len(extra):>4} vacantes")

    vistas, unicas = set(), []
    for v in crudo:
        k = key_dedupe(v)
        if k in vistas:
            continue
        vistas.add(k)
        unicas.append(v)

    vivas, muertas, ya_aplicadas = [], [], []
    # candidatas: vacantes que ya pasaron ubicacion y remoto (son para LATAM) aunque despues mueran
    # por preferencias del perfil (paga, familia de titulo, anios). Es el universo que consume el
    # exportador web (exportar_web.py), no cambia ningun gate ni el orden.
    candidatas = []
    for v in unicas:
        motivos = []
        for nombre_gate, g in GATES:  # corta en el primer motivo: evita pedir el ATS de lo ya descartado
            ok, m = g(v)
            if not ok:
                motivos.append(m)
                break
            if nombre_gate == "remoto":
                candidatas.append(v)
        if motivos:
            motivo = "; ".join(motivos)
            # las ya aplicadas no son descarte: van a su propia seccion al final (#2)
            if v.get("_ya_aplicada"):
                ya_aplicadas.append(dict(titulo=v["titulo"], empresa=v["empresa"], ubicacion=v["ubicacion"],
                                         url=v["url"], motivo=motivo))
                continue
            muertas.append(dict(titulo=v["titulo"], empresa=v["empresa"], motivo=motivo, url=v["url"]))
            continue
        score, razones, riesgos, desglose = score_vacante(v)
        # #3: la fecha de 'Dias' manda el ATS cuando la URL resuelve a uno; la pizarra es respaldo.
        fecha_ats = _fecha_ats(v.get("url") or "", v.get("empresa"), v.get("titulo"))
        fecha_usada = fecha_ats or v["fecha"]
        if fecha_ats:
            v["fecha_ats"] = fecha_ats
        d = dias_desde(fecha_usada)
        # #5: si NO se declara horario, dejar pasar pero avisarlo en Riesgo
        desc_l = (v.get("desc") or "").lower()
        if not _declara_horario(desc_l):
            riesgos.append("horario no declarado, preguntar en entrevista")
        if v.get("_presencial_sin_cdmx"):
            riesgos.append("presencial/hibrido sin CDMX confirmada")
        # ventana de 72h: marca explicita, sin tocar semaforo ni score
        if fuera_ventana(d):
            riesgos.insert(0, f"fuera de ventana ({d} dias)")
        if fecha_ats and v["fecha"] and fecha_ats != v["fecha"]:
            riesgos.insert(0, f"fecha ATS {fecha_ats}")
        v = dict(v, score=score, razones=razones, riesgos=riesgos, desglose=desglose,
                 dias=d, semaforo=semaforo(d, score))
        vivas.append(v)

    vivas.sort(key=lambda x: ({"VERDE": 0, "AMBAR": 1, "ROJO": 2}.get(x["semaforo"], 3), -x["score"]))
    top = vivas[:12]

    sello = datetime.now().strftime("%Y-%m-%d_%H%M")
    os.makedirs(os.path.join(BASE, "corridas"), exist_ok=True)

    lineas = [f"# Radar de vacantes - {datetime.now().strftime('%d %b %Y %H:%M')}", "",
              f"Fuentes: {', '.join(fuentes)} + manual | Crudas: {len(crudo)} | Unicas: {len(unicas)} | "
              f"Pasan filtros: {len(vivas)} | Descartadas: {len(muertas)} | Ya aplicadas excluidas: {len(ya_aplicadas)}", ""]

    def _fila(i, v):
        raz = "; ".join(v["razones"])[:120]
        rie = "; ".join(v["riesgos"])[:200] or "ninguno detectado"
        return (f"| {i} | {v['semaforo']} | {v['dias'] if v['dias'] is not None else '?'} | {v['empresa'][:22]} | "
                f"[{v['titulo'][:42]}]({v['url']}) | {ubicacion_txt(v)} | {salario_txt(v)} | "
                f"**{v['score']}** | {raz} | {rie} |")

    _cab = ["| # | Sem | Dias | Empresa | Puesto | Ubicacion | Salario | Score | Por que encaja | Riesgo |",
            "|---|-----|------|---------|--------|-----------|---------|-------|----------------|--------|"]

    frescas = [v for v in top if not fuera_ventana(v["dias"])]
    fuera = [v for v in top if fuera_ventana(v["dias"])]

    lineas.append(f"## Frescas (≤{VENTANA_DIAS} dias)")
    lineas.append("")
    if frescas:
        lineas += _cab
        for i, v in enumerate(frescas, 1):
            lineas.append(_fila(i, v))
    else:
        lineas.append("_Ninguna vacante dentro de la ventana de 72h en este corte._")

    if fuera:
        lineas += ["", f"## Fuera de ventana (> {VENTANA_DIAS} dias - publicadas hace tiempo, revisar antes de invertir tiempo)", ""]
        lineas += _cab
        for i, v in enumerate(fuera, 1):
            lineas.append(_fila(i, v))

    lineas += ["", "## Embudo de descartes (por que no)", ""]
    conteo = {}
    for m in muertas:
        for motivo in _split_motivos(m["motivo"]):
            clave = _bucket_motivo(motivo)
            if not clave:
                continue
            conteo[clave] = conteo.get(clave, 0) + 1
    for k, n in sorted(conteo.items(), key=lambda x: -x[1]):
        lineas.append(f"- {n:>3}  {k}")
    # #2: vacantes ya enviadas -> seccion aparte al final, NO en la tabla de candidatas
    if ya_aplicadas:
        lineas += ["", "## Ya aplicadas (enviadas antes, no repetir)", ""]
        for a in ya_aplicadas:
            lineas.append(f"- {a['empresa']} | {a['titulo']} | {a['ubicacion'] or 'n/d'} | {a['url']}")

    md = "\n".join(lineas)
    open(os.path.join(BASE, "corridas", f"{sello}.md"), "w").write(md)
    # candidatas sin el HTML de la descripcion (infla el archivo y el producto web no lo usa)
    candidatas_json = [{k: x for k, x in c.items() if k != "desc"} for c in candidatas]
    json.dump(dict(fecha=sello, total=len(unicas), vivas=vivas, muertas=muertas,
                   ya_aplicadas=ya_aplicadas, candidatas=candidatas_json, errores=errores),
              open(os.path.join(BASE, "corridas", f"{sello}.json"), "w"), ensure_ascii=False, indent=1)
    print("\n" + md)

if __name__ == "__main__":
    main()
