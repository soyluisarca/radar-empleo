// filtro.js - logica pura de filtrado del radar de empleo. Sin DOM, testeable con node.
//
// Perfil esperado:
//   {paises:[...], salida:17, pagaMin:1500, familias:[...], herramientas:[...], anios:3,
//    evita:{ventas:true, nocturno:true}, idioma:"es"}
//
// Reglas (en orden; si una vacante no cumple, se descarta):
//   1. Pais     2. Familia   3. Herramientas   4. Salario   5. Antiguedad   6. Score

// Registro de pais -> tokens que reconoce la ubicacion. La clave es el nombre que manda la pagina.
const PAISES = {
  mexico: ["mexico", "méxico", "cdmx", "ciudad de mexico", "ciudad de méxico", "mx"],
  argentina: ["argentina", "buenos aires"],
  colombia: ["colombia", "bogota", "bogotá"],
  chile: ["chile", "santiago de chile"],
  peru: ["peru", "perú", "lima"],
  espana: ["spain", "españa", "madrid"],
  otro: [],
};

// Paises que NO son elegibles si la ubicacion no menciona tambien un pais elegido.
const BLOQUEO = ["united states", "usa", "canada", "europe", "uk", "india", "brazil", "argentina",
  "colombia", "chile", "peru", "spain", "germany", "poland", "philippines",
  // regionales que excluyen a LATAM aunque no nombren un pais
  "north america", "americas only"];

// Ubicaciones genericas que aceptan a cualquier pais.
const GLOBALES = ["remote", "latam", "anywhere", "worldwide"];

// "Remote - FL", "Remote - GA; Remote - NC": estados de EE.UU. que no son elegibles desde LATAM.
const ESTADOS_US = /\b(?:remote|based|location)\s*[-–,]?\s*(?:al|ak|az|ar|ca|co|ct|de|fl|ga|hi|id|il|ia|ks|ky|la|me|md|ma|mi|mn|ms|mo|mt|ne|nv|nh|nj|nm|ny|nc|nd|oh|ok|or|pa|ri|sc|sd|tn|tx|ut|vt|va|wa|wv|wi|wy)\b/;

// Paises que reconocemos aunque no sean los elegidos: si la vacante nombra uno distinto
// ("Mexico City" para alguien en Argentina), se descarta.
const OTROS_PAISES = ["mexico", "méxico", "cdmx", "ciudad de mexico", "ciudad de méxico",
  "guadalajara", "monterrey", "jalisco", "queretaro", "querétaro", "puebla", "tijuana", "merida", "mérida",
  "spain", "españa", "madrid", "barcelona", "valencia",
  "argentina", "buenos aires", "colombia", "bogota", "bogotá", "chile",
  "santiago de chile", "peru", "perú", "lima", "uruguay", "montevideo", "ecuador", "quito",
  "brasil", "brazil", "sao paulo", "são paulo", "costa rica", "panama", "panamá", "guatemala",
  "republica dominicana", "república dominicana", "canada", "canadá", "toronto", "vancouver",
  "india", "bangalore", "hyderabad", "australia", "sydney", "japan", "tokyo", "singapore",
  "philippines", "manila", "poland", "warsaw", "germany", "berlin", "ireland", "dublin",
  "israel", "tel aviv", "united kingdom", "london", "portugal", "lisbon"];

// Familias que manda el formulario (slugs exactos de web/index.html y de la clave "fam" en los datos).
const FAMILIAS_PAGINA = ["soporte", "datos", "ingenieria", "producto", "diseno", "marketing",
  "finanzas", "rrhh", "operaciones", "ventas"];

function tokensPais(pais) {
  return PAISES[pais] || [];
}

function contiene(texto, token) {
  // palabra completa para tokens cortos ("mx" no debe pegar en "maximum"); subcadena para frases
  if (token.length <= 3) {
    return new RegExp("(^|[^a-z0-9])" + token + "([^a-z0-9]|$)").test(texto);
  }
  return texto.includes(token);
}

function menciona(texto, tokens) {
  return tokens.some((t) => contiene(texto, t));
}

function pasaPais(u, perfil, t) {
  const paises = perfil.paises || [];
  const tokenPais = [];
  for (const p of paises) tokenPais.push(...tokensPais(p));
  // tambien aceptamos el nombre tal cual venga en el perfil (por si llega "Mexico")
  for (const p of paises) tokenPais.push(String(p).toLowerCase());

  const eligio = menciona(u, tokenPais);
  if (eligio) return true;

  // el titulo tambien delata el pais: "Sales Rep (US/CA)", "Billing Specialist - USA", "US only!"
  const texto = u + " " + (t || "");
  const esGlobal = GLOBALES.some((g) => u.includes(g));
  // bloqueo: solo pesa cuando menciona un pais bloqueado Y no hay pais elegido (ya salio arriba)
  // "\\bus\\b" atrapa "Remote - US", "US only", "Anywhere in the US" sin pegar en "Austin" ni "business".
  const bloqueada = BLOQUEO.some((b) => texto.includes(b)) || /\b(us|usa|u\.s\.)\b/.test(texto) ||
    ESTADOS_US.test(u);

  if (bloqueada) return false;
  // menciona un pais concreto que NO es el elegido (ej. "Remote - Mexico" para alguien en Argentina):
  // pesa mas que la palabra "remote", porque la vacante esta atada a ese pais.
  if (tokenPais.length > 0 && OTROS_PAISES.some((x) => contiene(u, x))) return false;
  // sin pais especifico o global -> acepta
  if (esGlobal) return true;
  // si eligio "Otro" (sin tokens), cualquier ubicacion que no sea de bloqueo pasa
  if (tokenPais.length === 0) return true;
  // ubicacion vaga ("n/d", "home based"): acepta, el usuario decide
  return true;
}

function pasaFamilia(fam, perfil) {
  const familias = perfil.familias || [];
  if (familias.includes("todas")) return true;
  if (familias.length === 0) return true;
  return familias.includes(fam);
}

function escribirSalida(u) {
  // El motor acepta presencial/hibrido en CDMX; el perfil lo puede rechazar.
  const evita = u.evita || {};
  if (evita.presencial) {
    const presencial = /\b(on-?site|presencial|hybrid|h[ií]brido)\b/.test(u) ||
      /\bcdmx\b|mexico city|ciudad de m[eé]xico/.test(u);
    const remoto = GLOBALES.some((g) => u.includes(g)) || /remoto|remote/.test(u);
    if (presencial && !remoto) return false;
  }
  return true;
}

function pasaVentasNoc(t, u, perfil) {
  const evita = u.evita || {};
  if (evita.ventas) {
    if (/\b(sales|sdr|account executive|business development|inside sales)\b/.test(t)) return false;
  }
  if (evita.nocturno) {
    if (/\b(night|overnight|nocturno|graveyard)\b/.test(t + " " + u)) return false;
  }
  return true;
}

/**
 * filtra vacantes contra un perfil. Devuelve un array ordenado por _score desc, d asc.
 * Marca cada resultado con _sin_tags / _sin_salario cuando aplica.
 */
export function filtrar(vacantes, perfil) {
  const herramientas = (perfil.herramientas || []).map((h) => String(h).toLowerCase());
  const familias = perfil.familias || [];
  const primeraFamilia = familias.length ? familias[0] : null;
  const paises = perfil.paises || [];
  const primerPais = paises.length ? paises[0] : null;
  const tokensPrimerPais = primerPais ? [...tokensPais(primerPais), String(primerPais).toLowerCase()] : [];
  const pagaMin = Number(perfil.pagaMin) || 0;
  const ventasNoc = !!(perfil.evita && (perfil.evita.ventas || perfil.evita.nocturno));

  const res = [];
  for (const v of vacantes) {
    const u = String(v.u || "").toLowerCase();
    const t = String(v.t || "").toLowerCase();

    // 1. pais
    if (!pasaPais(u, perfil, t)) continue;
    // filtros de "que NO acepto" (ventas / nocturno / presencial) sobre el mismo texto
    if (!escribirSalida(u)) continue;
    if (ventasNoc && !pasaVentasNoc(t, u, perfil)) continue;
    // 2. familia
    if (!pasaFamilia(v.fam, perfil)) continue;

    // 3. herramientas: los tags son incompletos (pocas vacantes los traen), asi que NUNCA descartan.
    //    Si el usuario marco alguna y la vacante no comparte ninguna, se queda con _sin_tags = true.
    const comparte = (v.tags || []).filter((x) => herramientas.includes(x));
    const sinTags = herramientas.length > 0 && comparte.length === 0;

    // 5. no descartamos por antiguedad: una vacante de 45 dias puede seguir abierta.
    //    La frescura solo suma al score y se muestra como etiqueta en la tarjeta.

    // 4. salario
    const conSalario = Array.isArray(v.sal) && v.sal.length === 2 && (v.sal[0] || v.sal[1]);
    let sinSalario = false;
    if (conSalario) {
      const max = v.sal[1] || v.sal[0];
      if (pagaMin > 0 && max < pagaMin) continue;
    } else {
      sinSalario = true;
    }

    // 6. score
    let score = 0;
    if (comparte.length >= 3) score += 40;
    else if (comparte.length >= 1) score += 25;
    if (primeraFamilia && v.fam === primeraFamilia) score += 20;
    if (v.d !== null && v.d !== undefined && v.d <= 3) score += 15;
    if (conSalario) score += 10;
    if (tokensPrimerPais.length && menciona(u, tokensPrimerPais)) score += 15;

    const copia = Object.assign({}, v, {_score: score});
    if (sinTags) copia._sin_tags = true;
    if (sinSalario) copia._sin_salario = true;
    res.push(copia);
  }

  res.sort((a, b) => {
    if (b._score !== a._score) return b._score - a._score;
    const da = a.d === null || a.d === undefined ? 9999 : a.d;
    const db = b.d === null || b.d === undefined ? 9999 : b.d;
    return da - db;
  });
  return res;
}

/**
 * conta(vacantes, perfil): numero de resultados para el perfil (sin ordenar todo).
 */
export function contar(vacantes, perfil) {
  return filtrar(vacantes, perfil).length;
}
