// app.js - maneja el formulario, guarda el perfil en localStorage y pinta resultados.
// Sin frameworks, sin CDN. El filtrado lo hace filtro.js (logica pura).
import { filtrar } from "./filtro.js";

const HERRAMIENTAS = ["SQL", "Python", "Excel", "Google Sheets", "Zendesk", "Intercom", "Freshdesk",
  "Salesforce", "HubSpot", "Jira", "Asana", "Trello", "Notion", "Slack", "API", "REST", "HTML", "CSS",
  "JavaScript", "Power BI", "Tableau", "Looker", "SAP", "Oracle", "AWS", "Azure", "GCP", "Linux",
  "Bash", "Git", "Docker", "Kubernetes", "Postman", "Figma"];
const CLAVE_PERFIL = "radar-perfil-v1";

const $ = (sel) => document.querySelector(sel);

let VACANTES = [];

// ------------------------------------------------------------------ utilidades
function capitalizar(n) {
  return n.toLocaleString("es-MX");
}

function diasTexto(d) {
  if (d === null || d === undefined) return "sin fecha";
  if (d <= 0) return "hoy";
  if (d === 1) return "hace 1 día";
  return `hace ${d} días`;
}

function salarioTexto(v) {
  if (!Array.isArray(v.sal) || (!v.sal[0] && !v.sal[1])) return "Salario no publicado";
  const mon = v.mon || "USD";
  const lo = v.sal[0] ? capitalizar(v.sal[0]) : null;
  const hi = v.sal[1] ? capitalizar(v.sal[1]) : null;
  if (lo && hi && lo !== hi) return `${mon} ${lo} - ${hi}`;
  return `${mon} ${lo || hi}`;
}

function esc(t) {
  return String(t == null ? "" : t)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

// ------------------------------------------------------------------ perfil
function leerPerfil() {
  const familias = [...document.querySelectorAll('input[name="familias"]:checked')].map((i) => i.value);
  const evita = { ventas: false, nocturno: false, presencial: false };
  document.querySelectorAll('input[name="evita"]:checked').forEach((i) => { evita[i.value] = true; });
  const herramientas = [...document.querySelectorAll('input[name="herramientas"]:checked')]
    .map((i) => i.value.toLowerCase());
  const idioma = (document.querySelector('input[name="idioma"]:checked') || {}).value || "es";
  return {
    paises: [$("#pais").value],
    salida: parseInt($("#salida").value, 10),
    pagaMin: parseInt($("#pagaMin").value, 10) || 0,
    familias: familias.length ? familias : ["todas"],
    herramientas,
    anios: parseInt($("#anios").value, 10),
    evita,
    idioma,
  };
}

function aplicarPerfil(p) {
  if (!p) return;
  if (p.paises && p.paises[0]) $("#pais").value = p.paises[0];
  if (p.salida) $("#salida").value = String(p.salida);
  if (p.pagaMin !== undefined) $("#pagaMin").value = p.pagaMin;
  if (p.anios !== undefined) $("#anios").value = String(p.anios);
  const fam = new Set((p.familias || []).map(String));
  document.querySelectorAll('input[name="familias"]').forEach((i) => {
    const sel = fam.has("todas") ? true : fam.has(i.value);
    i.checked = sel;
  });
  const herr = new Set((p.herramientas || []).map(String));
  document.querySelectorAll('input[name="herramientas"]').forEach((i) => { i.checked = herr.has(i.value.toLowerCase()); });
  const ev = p.evita || {};
  document.querySelectorAll('input[name="evita"]').forEach((i) => { i.checked = !!ev[i.value]; });
  if (p.idioma) {
    const r = document.querySelector(`input[name="idioma"][value="${p.idioma}"]`);
    if (r) r.checked = true;
  }
}

function guardarPerfil(p) {
  try { localStorage.setItem(CLAVE_PERFIL, JSON.stringify(p)); } catch (e) { /* modo privado: se ignora */ }
}

function cargarPerfil() {
  try { return JSON.parse(localStorage.getItem(CLAVE_PERFIL) || "null"); } catch (e) { return null; }
}

// ------------------------------------------------------------------ chips de herramientas
function construirHerramientas() {
  const cont = $("#chips-herramientas");
  cont.innerHTML = HERRAMIENTAS.map((h) =>
    `<label class="chip"><input type="checkbox" name="herramientas" value="${esc(h)}"><span>${esc(h)}</span></label>`
  ).join("");
}

function agregarHerramientaLibre() {
  const inp = $("#herramienta-libre");
  const v = inp.value.trim();
  if (!v) return;
  const cont = $("#chips-herramientas");
  const norm = v.toLowerCase();
  const existe = [...cont.querySelectorAll('input[name="herramientas"]')].some((i) => i.value.toLowerCase() === norm);
  if (!existe) {
    const lab = document.createElement("label");
    lab.className = "chip";
    lab.innerHTML = `<input type="checkbox" name="herramientas" value="${esc(v)}"><span>${esc(v)}</span>`;
    lab.querySelector("input").checked = true;
    cont.appendChild(lab);
  } else {
    [...cont.querySelectorAll('input[name="herramientas"]')]
      .find((i) => i.value.toLowerCase() === norm).checked = true;
  }
  inp.value = "";
}

// ------------------------------------------------------------------ render
function pintarTarjeta(v) {
  const vieja = v.d !== null && v.d !== undefined && v.d > 7;
  const tags = (v.tags || []).map((t) => `<span class="tag">${esc(t)}</span>`).join("");
  const avisos = [];
  if (v._sin_tags) avisos.push("Menciona pocas herramientas: revisa la vacante.");
  if (v._sin_salario) avisos.push("Sin salario publicado.");
  return `
    <article class="tarjeta">
      <h3>${esc(v.t)}</h3>
      <div class="empresa">${esc(v.e || "Empresa sin nombre")}</div>
      <div class="meta">
        <span>${esc(v.u || "Ubicación no publicada")}</span>
        <span class="dias${vieja ? " vieja" : ""}">${esc(diasTexto(v.d))}</span>
        <span class="salario">${esc(salarioTexto(v))}</span>
      </div>
      ${tags ? `<div class="tags">${tags}</div>` : ""}
      ${avisos.length ? `<div class="aviso">${esc(avisos.join(" "))}</div>` : ""}
      <a class="aplicar" href="${esc(v.url)}" target="_blank" rel="noopener noreferrer">Aplicar</a>
    </article>`;
}

function render(perfil) {
  const res = filtrar(VACANTES, perfil);
  const sec = $("#resultados");
  const lista = $("#lista");
  const vacio = $("#vacio");
  sec.hidden = false;

  $("#contador").textContent = res.length === 1 ? "1 vacante para ti" : `${capitalizar(res.length)} vacantes para ti`;

  if (res.length === 0) {
    lista.innerHTML = "";
    vacio.hidden = false;
  } else {
    vacio.hidden = true;
    lista.innerHTML = res.map(pintarTarjeta).join("");
  }
  sec.scrollIntoView({behavior: "smooth", block: "start"});
}

function relajar() {
  $("#pagaMin").value = 0;
  document.querySelectorAll('input[name="familias"]').forEach((i) => { i.checked = i.value === "todas"; });
  $("#familia-todas").checked = true;
  const p = leerPerfil();
  guardarPerfil(p);
  render(p);
}

// ------------------------------------------------------------------ arranque
async function iniciar() {
  construirHerramientas();
  const guardado = cargarPerfil();
  if (guardado) aplicarPerfil(guardado);

  try {
    const [resVac, resMeta] = await Promise.all([
      fetch("data/vacantes.json", {cache: "no-cache"}),
      fetch("data/meta.json", {cache: "no-cache"}),
    ]);
    VACANTES = await resVac.json();
    const meta = await resMeta.json();
    const total = meta.crudas || meta.elegibles || VACANTES.length;
    $("#total-vacantes").textContent = capitalizar(total);
  } catch (e) {
    $("#total-vacantes").textContent = "Sin datos";
    $("#resultados").hidden = false;
    $("#vacio").hidden = false;
    $("#lista").innerHTML = "";
    $("#contador").textContent = "No pude cargar los datos";
    $("#vacio").querySelector("p").textContent =
      "Los datos no cargaron. Abre la página con un servidor local o vuelve a exportar.";
    console.error(e);
    return;
  }

  $("#form-perfil").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const p = leerPerfil();
    guardarPerfil(p);
    render(p);
  });
  $("#btn-relajar").addEventListener("click", relajar);
  $("#btn-agregar").addEventListener("click", agregarHerramientaLibre);
  $("#herramienta-libre").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") { ev.preventDefault(); agregarHerramientaLibre(); }
  });
}

iniciar();
