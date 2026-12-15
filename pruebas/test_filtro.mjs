// test_filtro.mjs - prueba el filtro puro con los datos exportados. Uso: node pruebas/test_filtro.mjs
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { filtrar } from "../web/filtro.js";

const aqui = dirname(fileURLToPath(import.meta.url));
const vacantes = JSON.parse(readFileSync(join(aqui, "..", "web", "data", "vacantes.json"), "utf8"));

const base = {paises: ["mexico"], salida: 17, pagaMin: 1500, familias: ["todas"], herramientas: [],
  anios: 3, evita: {ventas: false, nocturno: false, presencial: false}, idioma: "es"};

const perfiles = {
  amplio: {...base},
  imposible: {...base, familias: ["familia_que_no_existe"], pagaMin: 99999},
  realista: {...base, familias: ["soporte"], pagaMin: 1500},
};

const fallos = [];
const report = (n, ok, detalle) => {
  if (!ok) fallos.push(n);
  console.log(`${ok ? "OK  " : "FALLA"} ${n.padEnd(42)} ${detalle}`);
};

console.log(`datos: ${vacantes.length} vacantes\n`);

const a = filtrar(vacantes, perfiles.amplio);
report("(a) amplio > 100", a.length > 100, `= ${a.length}`);

const b = filtrar(vacantes, perfiles.imposible);
report("(b) imposible = 0", b.length === 0, `= ${b.length}`);

const c = filtrar(vacantes, perfiles.realista);
report("(c) realista entre 5 y 300", c.length >= 5 && c.length <= 300, `= ${c.length}`);

const todosRango = a.every((v) => typeof v._score === "number" && v._score >= 0 && v._score <= 100);
let ordenados = true;
for (let i = 1; i < a.length; i++) {
  const p = a[i - 1], q = a[i];
  if (q._score > p._score) { ordenados = false; break; }
  if (q._score === p._score) {
    const dp = p.d === null || p.d === undefined ? 9999 : p.d;
    const dq = q.d === null || q.d === undefined ? 9999 : q.d;
    if (dq < dp) { ordenados = false; break; }
  }
}
report("(d) score en 0..100", todosRango, todosRango ? "si" : "hay fuera de rango");
report("(d) ordenado score desc, d asc", ordenados, ordenados ? "si" : "no");

// pais: "North America Only" no es LATAM; "Anywhere in the World" si
const sinteticas = [
  {t: "Support Agent", e: "X", u: "North America Only", f: "2026-12-10", d: 3, sal: null, mon: "", url: "u", fam: "soporte", rem: true, tags: []},
  {t: "Support Agent", e: "Y", u: "Anywhere in the World", f: "2026-12-10", d: 3, sal: null, mon: "", url: "u", fam: "soporte", rem: true, tags: []},
];
const pa = filtrar(sinteticas, perfiles.realista);
const pasoNA = pa.some((v) => v.e === "X");
const pasoGlobal = pa.some((v) => v.e === "Y");
report("(e) pais: rechaza 'North America Only'", !pasoNA, pasoNA ? "se colo" : "rechazada");
report("(e) pais: acepta 'Anywhere in the World'", pasoGlobal, pasoGlobal ? "aceptada" : "se perdio");

// ------------------------------------------------------------------ familia (espejo de exportar_web.clasificar_familia)
// Mismo ORDEN y mismo regex que exportar_web.py; gana la primera que coincide.
const REGLAS_FAMILIA = [
  ["soporte", /support|customer service|customer success|help ?desk|service desk|cx\b|technical support|client success|customer experience/],
  ["datos", /data (analyst|scientist|engineer|governance|quality)|analytics|business intelligence|\bbi\b|insights|reporting analyst|machine learning|\bml\b/],
  ["ingenieria", /engineer|developer|software|frontend|backend|full ?stack|devops|\bsre\b|site reliability|\bqa\b|architect|programmer/],
  ["producto", /product (manager|owner|lead|analyst)|\bpm\b/],
  ["diseno", /designer|\bux\b|\bui\b|product design|visual design|brand design|creative/],
  ["marketing", /marketing|growth|content|\bseo\b|social media|communications|brand manager|demand gen/],
  ["finanzas", /financ|accounting|accountant|\bfp&a\b|treasury|payroll|billing|revenue|tax/],
  ["rrhh", /recruit|talent|people (ops|operations|partner|team)|\bhr\b|human resources/],
  ["operaciones", /operations|\bops\b|logistics|supply chain|onboarding|implementation|program manager|project manager|business operations|revenue operations|trust (and|&) safety|fraud|risk/],
];
const clasificarFamilia = (titulo) => {
  const t = String(titulo || "").toLowerCase();
  for (const [slug, rx] of REGLAS_FAMILIA) if (rx.test(t)) return slug;
  return "otro";
};
const casosFamilia = [
  ["Data Engineer", "datos"],
  ["Product Designer", "diseno"],
  ["Customer Success Manager", "soporte"],
  ["Software Engineer", "ingenieria"],
  ["Accountant", "finanzas"],
  ["Head of Marketing", "marketing"],
];
console.log("\ncasos de familia:");
for (const [titulo, esperado] of casosFamilia) {
  const got = clasificarFamilia(titulo);
  report(`(f) familia ${titulo} -> ${esperado}`, got === esperado, `= ${got}`);
}

const familiasEspanol = ["Soporte", "Datos", "Ingeniería", "Producto", "Diseño", "Marketing", "Finanzas", "Recursos Humanos", "Operaciones", "Ventas", "Todas"];
const valoresFormulario = ["soporte", "datos", "ingenieria", "producto", "diseno", "marketing", "finanzas", "rrhh", "operaciones", "ventas", "todas"];
console.log("\nfamilias del formulario: " + valoresFormulario.map((v, i) => `${familiasEspanol[i]}(${v})`).join(", "));

console.log(`\nscores del perfil realista: ${c.slice(0, 5).map((v) => v._score).join(", ")} ...`);
console.log("RESULTADO:", fallos.length === 0 ? "TODO VERDE" : `${fallos.length} FALLAS: ${fallos.join(", ")}`);
process.exit(fallos.length === 0 ? 0 : 1);
