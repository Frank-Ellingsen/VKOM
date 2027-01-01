"use strict";
const $ = (id) => document.getElementById(id);
const MND = ["januar", "februar", "mars", "april", "mai", "juni", "juli", "august", "september", "oktober", "november", "desember"];
const EKSEMPLER = ["Hvilke enheter har størst merforbruk?", "Lønn i skolene i mars", "Prognose per funksjon", "Hvor fort må et underskudd dekkes inn?", "koml § 14-11"];
const DIM = { enhet: "Enhet", funksjon: "Funksjon", konto: "Konto" };
// All tekst fra serveren escapes før den settes inn i siden.
const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const nf = new Intl.NumberFormat("nb-NO", { maximumFractionDigits: 0 });
const kr = (v) => nf.format(Math.round(v) || 0);
const avvik = (v) => `<span class="${Math.round(v) > 0 ? "mer" : "mindre"}">${Math.round(v) > 0 ? "+" : ""}${kr(v)}</span>`;
let svarer = null, svarrunde = 0;
let runde = 0, avbryter = null, ordTid = null, betydningTid = null;

async function api(sti, q, signal, ekstra = "") {
  let svar;
  try { svar = await fetch(`/api/oppslag/${sti}?q=${encodeURIComponent(q)}${ekstra}`, { signal }); }
  catch (e) { if (e.name === "AbortError") throw e; throw new Error("Får ikke kontakt med serveren. Kontroller at den kjører."); }
  const data = await svar.json().catch(() => ({}));
  if (!svar.ok) throw new Error(typeof data.detail === "string" ? data.detail : `Serveren svarte med feil ${svar.status}.`);
  return data;
}

function tegnTall({ svar: s, ms }) {
  $("tall-status").textContent = s ? `Beløp i kroner, funnet på ${ms} ms` : "Spørsmålet ser ikke ut til å gjelde tall.";
  if (!s) { $("tall").innerHTML = `<p>Nevn en enhet, funksjon, konto eller måned for å få tall.</p>`; return; }
  const m = s.maaned_alene, navn = MND[s.maaned - 1];
  const rad = (x, navnefelt) => `<tr><td>${navnefelt}</td><td>${kr(x.regnskap)}</td><td>${kr(x.budsjett)}</td><td>${avvik(x.avvik)}</td><td>${avvik(x.arsavvik)}</td></tr>`;
  $("tall").innerHTML = `<p class="gjelder">${esc(s.gjelder)}</p><p class="konklusjon">${esc(s.konklusjon)}</p>`
    + s.merknader.map((t) => `<p class="merknad">${esc(t)}</p>`).join("")
    + (m ? `<p class="mnd">Bare ${navn}: regnskap ${kr(m.regnskap)}, budsjett ${kr(m.budsjett)}, avvik ${avvik(m.avvik)}.</p>` : "")
    + (s.total ? `<div class="rull"><table><thead><tr><th>${DIM[s.dimensjon]}</th><th>Regnskap t.o.m. ${navn}</th><th>Budsjett</th><th>Avvik</th><th>Årsavvik, lineært</th></tr></thead>
      <tbody>${s.linjer.map((x) => rad(x, `${esc(x.kode)} ${esc(x.navn)}`)).join("")}</tbody>
      <tfoot>${rad(s.total, s.flere ? `Sum, også ${s.flere} som ikke vises` : "Sum")}</tfoot></table></div>
      <p class="dempet">Positivt avvik er merforbruk.</p>` : "");
}

function ordmonster(q) {
  const ord = [...new Set(q.toLowerCase().match(/[a-zæøå0-9]{4,}/g) || [])].filter((o) => !["hvor", "hvem", "hvilke", "hvilken", "hvordan", "skal", "ikke", "eller"].includes(o));
  return ord.length ? new RegExp(`((?<![a-zæøå0-9])(?:${ord.join("|")})[a-zæøå]*)`, "gi") : null;
}
// PDF-teksten har linjeskift midt i setningene, og punkttegnet står ofte alene på en linje.
const flyt = (t) => t.replace(/([•–])\s*\n/g, "$1 ").replace(/([^.:;\n])\n(?=[a-zæøå(§0-9])(?!\d+\.)/g, "$1 ");
// Utdraget starter ved linjen der flest av ordene i spørsmålet står samlet.
function utdrag(tekst, q) {
  if (tekst.length <= 420) return tekst;
  const re = ordmonster(q);
  let start = 0, best = 0;
  if (re) for (const m of tekst.matchAll(/^/gm)) {
    const ulike = new Set((tekst.slice(m.index, m.index + 400).match(re) || []).map((o) => o.toLowerCase())).size;
    if (ulike > best) { best = ulike; start = m.index; }
  }
  const del = tekst.slice(start, start + 420), hel = start + 420 >= tekst.length;
  return `${start ? "… " : ""}${hel ? del : `${del.slice(0, del.lastIndexOf(" "))} …`}`;
}
function uthev(tekst, q) {
  const re = ordmonster(q);
  if (!re) return esc(tekst);
  return tekst.split(re).map((d, i) => (i % 2 ? `<mark>${esc(d)}</mark>` : esc(d))).join("");
}
function tegnRegler({ treff, merknader, ms }, q, ferdig) {
  $("regler-status").textContent = `${treff.length} treff på ${ms} ms${ferdig ? "" : ", ser etter flere"}${merknader.length ? `. ${merknader.join(" ")}` : ""}`;
  const aapne = new Set([...document.querySelectorAll(".treff details[open]")].map((e) => e.dataset.id));
  $("regler").innerHTML = treff.map((t) => {
    // Overskriften står allerede over utdraget.
    const tekst = flyt(t.tekst.startsWith(t.sted) ? t.tekst.slice(t.sted.length).trim() : t.tekst), id = `${t.dokument}|${t.sted}|${t.sider}`;
    const kort = utdrag(tekst, q);
    return `<article class="treff"><h3>${esc(t.sted)}</h3>
      <p class="dempet kilde">${esc(t.dokument)}${t.sider ? `, side ${esc(t.sider)}` : ""}${t.versjon ? `, versjon ${esc(t.versjon)}` : ""}</p>
      ${t.advarsel ? `<p class="merknad">${esc(t.advarsel)}</p>` : ""}
      ${kort !== tekst ? `<details data-id="${esc(id)}"${aapne.has(id) ? " open" : ""}><summary>Hele teksten</summary><p class="hele">${uthev(tekst, q)}</p></details>` : ""}
      <p class="utdrag">${uthev(kort, q)}</p></article>`;
  }).join("") || "<p>Ingen treff i regelverket. Prøv andre ord.</p>";
}
function feil(id, e) { if (e.name !== "AbortError") { $(`${id}-status`).textContent = e.message; $(id).innerHTML = ""; } }

// Tall og ordtreff vises først. Betydningssøket bytter ut regelverkstreffene når det er klart.
function slaaOpp(straks) {
  const q = $("q").value.trim(), nr = ++runde;
  nullstillSvar(q);
  clearTimeout(ordTid); clearTimeout(betydningTid); avbryter?.abort();
  history.replaceState(null, "", q ? `?q=${encodeURIComponent(q)}` : location.pathname);
  if (q.length < 2) { for (const id of ["tall", "regler"]) { $(id).innerHTML = ""; $(`${id}-status`).textContent = ""; } return; }
  const { signal } = (avbryter = new AbortController());
  let ferdig = false;
  ordTid = setTimeout(() => {
    api("tall", q, signal).then((d) => nr === runde && tegnTall(d)).catch((e) => feil("tall", e));
    api("regelverk", q, signal).then((d) => nr === runde && !ferdig && tegnRegler(d, q, false)).catch((e) => feil("regler", e));
  }, straks ? 0 : 120);
  betydningTid = setTimeout(() => {
    api("regelverk", q, signal, "&betydning=true").then((d) => { if (nr === runde) { ferdig = true; tegnRegler(d, q, true); } }).catch((e) => feil("regler", e));
  }, straks ? 0 : 350);
}

/* ---------- Formulert svar fra Claude eller Gemini ---------- */
const AI_INFO = "Sender spørsmålet, tallene og utdragene til leverandøren. Enhetsnavn byttes ut med nøytrale nøkler. Ikke skriv personopplysninger.";
let modeller = [];
function modellvalg() {
  const m = modeller.find((x) => x.id === $("modell").value);
  $("ai-start").disabled = !m?.klar || Boolean(svarer);
  if (!svarer) $("ai-status").textContent = m?.klar ? AI_INFO : "Modellen mangler API-nøkkel på denne maskinen.";
}
function nullstillSvar(q) {
  svarer?.abort(); svarer = null; svarrunde++;
  $("ai").hidden = q.length < 2 || !modeller.length; $("ai-tekst").innerHTML = ""; modellvalg();
}
async function lagSvar() {
  const q = $("q").value.trim(), nr = ++svarrunde, start = performance.now(), navn = $("modell").selectedOptions[0].textContent;
  svarer = new AbortController(); modellvalg();
  $("ai-status").textContent = `${navn} skriver …`; $("ai-tekst").innerHTML = '<p class="svartekst"></p>';
  const felt = $("ai-tekst").firstChild;
  let tekst = "", nokler = {}, kilder = [], merknader = [], problem = null;
  const tegn = () => { felt.textContent = tekst.replace(/\bE\d+\b/g, (k) => nokler[k] ?? k).replace(/\*\*/g, ""); };
  try {
    const svar = await fetch("/api/oppslag/svar", { method: "POST", signal: svarer.signal, headers: { "Content-Type": "application/json" }, body: JSON.stringify({ q, modell: $("modell").value }) });
    if (!svar.ok) throw new Error((await svar.json().catch(() => ({}))).detail || `Serveren svarte med feil ${svar.status}.`);
    const leser = svar.body.pipeThrough(new TextDecoderStream()).getReader();
    for (let rest = ""; ;) {
      const { value, done } = await leser.read();
      if (nr !== svarrunde) return;
      if (done) break;
      const linjer = (rest + value).split("\n"); rest = linjer.pop();
      for (const l of linjer.filter(Boolean).map((x) => JSON.parse(x))) {
        if (l.type === "start") ({ nokler, kilder } = l);
        else if (l.type === "tekst") tekst += l.tekst;
        else if (l.type === "merknad") merknader.push(l.tekst);
        else if (l.type === "feil") problem = l.tekst;
      }
      tegn();
    }
    const brukt = kilder.map((k, i) => [i + 1, k]).filter(([n]) => new RegExp(`\\[[\\d, ]*\\b${n}\\b[\\d, ]*\\]`).test(tekst));
    $("ai-tekst").insertAdjacentHTML("beforeend", merknader.map((t) => `<p class="merknad">${esc(t)}</p>`).join("")
      + (brukt.length ? `<ol class="kilder">${brukt.map(([n, k]) => `<li value="${n}">${esc(k.dokument)}, ${esc(k.sted)}${k.sider ? `, side ${esc(k.sider)}` : ""}</li>`).join("")}</ol>` : ""));
    $("ai-status").textContent = problem || `${navn}, ${((performance.now() - start) / 1000).toLocaleString("nb-NO", { maximumFractionDigits: 1 })} s. Kontroller svaret mot tallene og utdragene under.`;
  } catch (e) {
    if (nr === svarrunde) $("ai-status").textContent = e.name === "TypeError" ? "Får ikke kontakt med serveren. Kontroller at den kjører." : e.message;
  } finally { if (nr === svarrunde) { svarer = null; $("ai-start").disabled = false; } }
}
$("ai-start").onclick = lagSvar;
$("modell").onchange = () => { localStorage.setItem("oppslag-modell", $("modell").value); modellvalg(); };
fetch("/api/oppslag/modeller").then((r) => r.json()).then((m) => {
  modeller = m;
  $("modell").innerHTML = m.map((x) => `<option value="${esc(x.id)}">${esc(x.navn)}</option>`).join("");
  const sist = localStorage.getItem("oppslag-modell");
  $("modell").value = (m.find((x) => x.id === sist) || m.find((x) => x.klar) || m[0]).id;
  $("ai").hidden = $("q").value.trim().length < 2; modellvalg();
}).catch(() => { $("ai").hidden = true; });

$("eksempler").innerHTML = EKSEMPLER.map((t) => `<button type="button">${esc(t)}</button>`).join("");
$("eksempler").onclick = (e) => { const b = e.target.closest("button"); if (b) { $("q").value = b.textContent; slaaOpp(true); } };
$("q").oninput = () => slaaOpp(false);
$("sok").onsubmit = (e) => { e.preventDefault(); slaaOpp(true); };
$("q").value = new URLSearchParams(location.search).get("q") || "";
if ($("q").value) slaaOpp(true);
