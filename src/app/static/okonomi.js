"use strict";
const $ = (id) => document.getElementById(id);
const MND = ["januar", "februar", "mars", "april", "mai", "juni", "juli", "august", "september", "oktober", "november", "desember"];
const SIDER = ["status", "prognose", "detaljer", "simulering", "anbefalinger"];
const RAG = { gronn: "I rute", gul: "Følg opp", rod: "Merforbruk" };
const tilstand = { meta: null, rapport: null, tiltak: null, ai: null, jobb: null, fra: null, hent: 0 };

// All tekst fra server og modell escapes før den settes inn i siden.
const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const nf = new Intl.NumberFormat("nb-NO", { maximumFractionDigits: 0 });
const kr = (v) => `${nf.format(Math.round(v) || 0)} kr`;
const tkr = (v) => nf.format(Math.round(v / 1000) || 0);
const avvik = (v) => `${Math.round(v) > 0 ? "+" : ""}${tkr(v)}`;
const pst = (v, d = 1) => (v == null ? "–" : `${(v * 100).toLocaleString("nb-NO", { minimumFractionDigits: d, maximumFractionDigits: d })} %`);
const farge = (v) => (Math.round(v) > 0 ? "mer" : "mindre");
const stor = (s) => s[0].toUpperCase() + s.slice(1);

async function api(sti, valg) {
  let svar;
  try { svar = await fetch(sti, valg); } catch { throw new Error("Får ikke kontakt med serveren. Kontroller at den kjører."); }
  const data = await svar.json().catch(() => ({}));
  if (!svar.ok) throw new Error(typeof data.detail === "string" ? data.detail : `Serveren svarte med feil ${svar.status}.`);
  return data;
}
function visFeil(e) { $("feil").textContent = e ? e.message : ""; $("feil").hidden = !e; }
const sporring = (o) => new URLSearchParams(Object.entries(o).filter(([, v]) => v !== "" && v != null)).toString();
const valg = () => ({ enhet: $("enhet").value, maaned: $("maaned").value });

/* ---------- Diagrammer ---------- */
function visTips(tekst, x, y) {
  const t = $("tips");
  t.textContent = tekst; t.hidden = false;
  t.style.left = `${Math.min(x + 14, innerWidth - t.offsetWidth - 8)}px`;
  t.style.top = `${Math.max(8, Math.min(y + 14, innerHeight - t.offsetHeight - 8))}px`;
}
const skjulTips = () => { $("tips").hidden = true; };

function linje(id, serie, medPrognose) {
  const B = 640, H = 300, v = 46, h = 70, o = 14, n = 28;
  const punkter = serie.filter((p) => medPrognose || p.regnskap != null);
  const maks = Math.max(...punkter.flatMap((p) => [p.budsjett, p.regnskap ?? 0, medPrognose ? p.prognose ?? 0 : 0])) / 1e6;
  const raa = maks / 4, mag = 10 ** Math.floor(Math.log10(raa || 1));
  const steg = [1, 2, 2.5, 5, 10].map((s) => s * mag).find((s) => s >= raa) || 1;
  const topp = steg * Math.ceil(maks / steg || 1);
  const x = (i) => v + (punkter.length < 2 ? 0 : (i * (B - v - h)) / (punkter.length - 1));
  const y = (k) => H - n - ((k / 1e6) / topp) * (H - n - o);
  const bane = (felt) => punkter.map((p, i) => (p[felt] == null ? null : `${x(i)},${y(p[felt])}`)).filter(Boolean).join(" ");
  let s = "";
  for (let t = 0; t <= topp + 1e-9; t += steg) {
    s += `<line x1="${v}" x2="${B - h}" y1="${y(t * 1e6)}" y2="${y(t * 1e6)}" stroke="#e6dfcd"/><text x="${v - 8}" y="${y(t * 1e6) + 4}" text-anchor="end">${t.toLocaleString("nb-NO", { maximumFractionDigits: 2 })}</text>`;
  }
  punkter.forEach((p, i) => { s += `<text x="${x(i)}" y="${H - 8}" text-anchor="middle">${MND[p.maaned - 1].slice(0, 3)}</text>`; });
  const strek = 'fill="none" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"';
  s += `<polyline points="${bane("budsjett")}" ${strek} stroke="#7a7666"/>`;
  if (medPrognose) s += `<polyline points="${bane("prognose")}" ${strek} stroke="#2a6db0" stroke-dasharray="6 4"/>`;
  s += `<polyline points="${bane("regnskap")}" ${strek} stroke="#2a6db0"/>`;
  const siste = punkter.length - 1, p = punkter[siste], verdi = medPrognose ? p.prognose : p.regnskap;
  if (verdi != null) s += `<circle cx="${x(siste)}" cy="${y(verdi)}" r="5" fill="#2a6db0" stroke="#fffdf8" stroke-width="2"/><text class="sluttverdi" x="${x(siste) + 10}" y="${y(verdi) + 4}">${(verdi / 1e6).toLocaleString("nb-NO", { maximumFractionDigits: 1 })}</text>`;
  s += `<line class="kryss" y1="${o}" y2="${H - n}" stroke="#1c1f26" visibility="hidden"/>`;
  const nokkel = [["#7a7666", "solid", "Budsjett"], ["#2a6db0", "solid", "Regnskap"]].concat(medPrognose ? [["#2a6db0", "dashed", "Prognose"]] : []);
  $(id).innerHTML = `<p class="tegnforklaring">${nokkel.map(([f, t, e]) => `<span><i style="border-color:${f};border-top-style:${t}"></i>${e}</span>`).join("")}<span class="dempet">mill. kr, akkumulert</span></p>
    <svg viewBox="0 0 ${B} ${H}" role="img" aria-label="Linjediagram over budsjett og regnskap per måned">${s}</svg>`;
  const svg = $(id).querySelector("svg"), kryss = svg.querySelector(".kryss");
  svg.onpointermove = (e) => {
    const r = svg.getBoundingClientRect(), px = ((e.clientX - r.left) / r.width) * B;
    const i = Math.max(0, Math.min(siste, Math.round((px - v) / ((B - v - h) / (siste || 1))))), q = punkter[i];
    kryss.setAttribute("x1", x(i)); kryss.setAttribute("x2", x(i)); kryss.setAttribute("visibility", "visible");
    const r2 = q.regnskap ?? q.prognose;
    visTips(`${stor(MND[q.maaned - 1])}\nBudsjett: ${kr(q.budsjett)}${r2 == null ? "" : `\n${q.regnskap == null ? "Prognose" : "Regnskap"}: ${kr(r2)}\nAvvik: ${kr(r2 - q.budsjett)}`}`, e.clientX, e.clientY);
  };
  svg.onpointerleave = () => { kryss.setAttribute("visibility", "hidden"); skjulTips(); };
}

// Stolper fra en felles nullinje. Rødt til høyre er merforbruk, grønt til venstre er mindreforbruk.
function stolper(id, rader, klikk) {
  if (!rader.length) { $(id).innerHTML = "<p>Ingen tall i utvalget.</p>"; return; }
  const min = Math.min(0, ...rader.map((r) => r.fra ?? 0), ...rader.map((r) => r.til)), maks = Math.max(0, ...rader.map((r) => r.fra ?? 0), ...rader.map((r) => r.til));
  const pos = (t) => ((t - min) / (maks - min || 1)) * 100;
  $(id).innerHTML = rader.map((r) => {
    const a = Math.min(r.fra ?? 0, r.til), b = Math.max(r.fra ?? 0, r.til);
    return `<div class="stolpe" data-tips="${esc(r.tips)}"><span>${klikk && r.kode ? `<button class="lenke" data-enhet="${esc(r.kode)}">${esc(r.navn)}</button>` : esc(r.navn)}</span>
      <span class="spor" style="--null:${pos(0)}%"><b class="${r.navy ? "navy" : r.verdi < 0 ? "neg" : ""}" style="left:${pos(a)}%;width:${pos(b) - pos(a)}%"></b></span><span>${avvik(r.verdi)}</span></div>`;
  }).join("") + '<p class="dempet">Tusen kr. Positivt tall er merforbruk.</p>';
}
const tilStolper = (linjer, felt) => linjer.map((l) => ({ kode: l.kode, navn: l.navn, til: l[felt], verdi: l[felt], tips: `${l.kode} ${l.navn}\nRegnskap: ${kr(l.regnskap)}\nBudsjett: ${kr(l.budsjett)}\nAvvik: ${kr(l[felt])}` }));

const merke = (k, t) => `<span class="merke m-${esc(k)}">${esc(t)}</span>`;
function tabell(id, linjer, kolonner, total, klikk) {
  const celle = (l, k) => `<td>${k.vis(l)}</td>`;
  $(id).innerHTML = `<table><thead><tr><th scope="col">Navn</th>${kolonner.map((k) => `<th scope="col">${k.navn}</th>`).join("")}</tr></thead>
    <tbody>${linjer.map((l) => `<tr><td>${klikk ? `<button class="lenke" data-enhet="${esc(l.kode)}">${esc(l.kode)} ${esc(l.navn)}</button>` : `${esc(l.kode)} ${esc(l.navn)}`}</td>${kolonner.map((k) => celle(l, k)).join("")}</tr>`).join("")}</tbody>
    ${linjer.length > 1 ? `<tfoot><tr><td>Sum</td>${kolonner.map((k) => celle(total, k)).join("")}</tr></tfoot>` : ""}</table>`;
}
const K = {
  regnskap: { navn: "Regnskap, tkr", vis: (l) => tkr(l.regnskap) }, budsjett: { navn: "Budsjett, tkr", vis: (l) => tkr(l.budsjett) },
  avvik: { navn: "Avvik, tkr", vis: (l) => `<span class="${farge(l.avvik)}">${avvik(l.avvik)}</span>` }, andel: { navn: "Avvik %", vis: (l) => pst(l.avvik_andel) },
  rag: { navn: "Status", vis: (l) => merke(l.rag, RAG[l.rag]) }, arsbud: { navn: "Årsbudsjett, tkr", vis: (l) => tkr(l.arsbudsjett) },
  prognose: { navn: "Årsprognose, tkr", vis: (l) => tkr(l.prognose) }, arsavvik: { navn: "Årsavvik, tkr", vis: (l) => `<span class="${farge(l.arsavvik)}">${avvik(l.arsavvik)}</span>` },
};
const tall = (rader) => rader.map(([navn, verdi, k]) => `<div class="tall"><span>${navn}</span><strong class="${k || ""}">${verdi}</strong></div>`).join("");

/* ---------- Rapportsider ---------- */
function tegnRapport() {
  const r = tilstand.rapport, t = r.total, igjen = 12 - r.maaned;
  $("undertittel").textContent = `Oppvekst og inkludering ${r.aar}. Regnskap til og med ${MND[r.maaned - 1]}.`;
  $("status-tall").innerHTML = tall([["Regnskap hittil i år", kr(t.regnskap)], ["Budsjett hittil i år", kr(t.budsjett)], ["Avvik", kr(t.avvik), farge(t.avvik)], ["Avvik i prosent", pst(t.avvik_andel), farge(t.avvik)]]);
  const topp = (l) => l.filter((x) => x.avvik > 0).slice(0, 3).map((x) => `${x.navn} (${tkr(x.avvik)})`).join(", ");
  $("status-tekst").textContent = t.avvik > 0
    ? `Merforbruket er ${kr(t.avvik)}. ${r.enhet ? "" : `Størst er det hos ${topp(r.per_enhet)}. `}Kontoene som driver det mest, er ${topp(r.per_konto)}. Tall i parentes er tusen kr.`
    : "Regnskapet er innenfor budsjettet hittil i år.";
  linje("status-linje", r.serie, false);
  stolper("status-stolper", tilStolper(r.per_enhet, "avvik"), true);
  tabell("status-tabell", r.per_enhet, [K.regnskap, K.budsjett, K.avvik, K.andel, K.rag], t, true);

  $("prognose-tall").innerHTML = tall([["Årsbudsjett", kr(t.arsbudsjett)], ["Årsprognose", kr(t.prognose)], ["Forventet årsavvik", kr(t.arsavvik), farge(t.arsavvik)], [`Nødvendig innsparing per måned${igjen ? `, ${igjen} mnd.` : ""}`, igjen ? kr(Math.max(0, t.arsavvik) / igjen) : "–"]]);
  linje("prognose-linje", r.serie, true);
  stolper("prognose-metoder", r.metoder.map((m) => ({ navn: m.navn, til: m.arsavvik, verdi: m.arsavvik, tips: `${m.navn}\n${kr(m.arsavvik)}` })));
  tabell("prognose-tabell", [...r.per_enhet].sort((a, b) => b.arsavvik - a.arsavvik), [K.arsbud, K.prognose, K.arsavvik], t, true);

  stolper("detalj-funksjon", tilStolper(r.per_funksjon, "avvik"));
  stolper("detalj-konto", tilStolper(r.per_konto, "avvik"));
  tabell("detalj-funksjonstabell", r.per_funksjon, [K.regnskap, K.budsjett, K.avvik, K.andel, K.rag, K.arsavvik], t);
  tabell("detalj-kontotabell", r.per_konto, [K.regnskap, K.budsjett, K.avvik, K.andel, K.rag, K.arsavvik], t);
}

async function simuler() {
  const andeler = {};
  for (const n of ["variabel_lonn", "innkjop", "vakanse"]) {
    andeler[n] = $(`sim-${n}`).value / 100;
    $(`ut-${n}`).textContent = pst(andeler[n], n === "vakanse" ? 1 : 0);
  }
  const s = await api(`/api/simuler?${sporring({ ...valg(), fra_maaned: tilstand.fra, ...andeler })}`);
  $("sim-maaneder").textContent = s.maaneder ? `Tiltakene virker i ${s.maaneder} ${s.maaneder === 1 ? "måned" : "måneder"}.` : "Ingen måneder igjen av året. Innsparingen blir 0.";
  const rader = [{ navn: "Uten tiltak", fra: 0, til: s.uten, verdi: s.uten, navy: true }];
  let niva = s.uten;
  for (const [n, e] of [["variabel_lonn", "Variabel lønn"], ["innkjop", "Innkjøp"], ["vakanse", "Vakanser"]]) {
    rader.push({ navn: e, fra: niva, til: niva - s.deler[n], verdi: -s.deler[n] });
    niva -= s.deler[n];
  }
  rader.push({ navn: "Med tiltak", fra: 0, til: s.med, verdi: s.med, navy: true });
  stolper("sim-resultat", rader.map((r) => ({ ...r, tips: `${r.navn}\n${kr(r.verdi)}` })));
}

/* ---------- Anbefalinger ---------- */
function balanse(tittel, b, tekst) {
  return `<div class="balanse"><dl><div><dt>${tittel}</dt><dd>${kr(b.behov)}</dd></div><div><dt>Dekket av tiltak</dt><dd>${kr(b.dekket)}</dd></div><div><dt>Ikke dekket</dt><dd>${kr(b.udekket)}</dd></div></dl>${tekst ? `<p>${esc(tekst)}</p>` : ""}</div>`;
}
function tiltakskort(a) {
  const k = a.kontroll, b = a.budsjett;
  const hoyre = b ? Object.entries(b.belop).map(([aar, v]) => `${aar}: ${kr(v)}`).join("<br>") : a.belop ? `${kr(a.belop)}${a.andel ? ` (${pst(a.andel)})` : ""}` : "Ikke tallfestet";
  const enheter = a.enheter.length ? `<details><summary>Fordelt på ${a.enheter.length} ${a.enheter.length === 1 ? "enhet" : "enheter"}</summary><ul>${a.enheter.map((e) => `<li>${esc(e.navn)}: ${kr(e.belop)} (${pst(e.andel)})</li>`).join("")}</ul></details>`
    : a.gjelder_navn ? `<p class="dempet">Gjelder ${esc(a.gjelder_navn.join(", "))}.</p>` : "";
  const hjemler = k.hjemler.map((h) => `<li><strong>${esc(h.dokument)} ${esc(h.sted)}</strong>${h.side ? `, s. ${h.side}` : ""}${h.versjon ? ` (versjon ${esc(h.versjon)})` : ""}${h.bekreftet ? "" : " – <span class='mer'>ikke bekreftet i indeksen</span>"}<br><q>${esc(h.sitat)}</q>${h.advarsel ? `<br><span class="dempet">${esc(h.advarsel)}</span>` : ""}</li>`).join("");
  const rel = k.relaterte.length ? `<p><strong>Andre treff i regelverkssøket</strong></p><ul>${k.relaterte.map((r) => `<li>${esc(r.dokument)}, ${esc(r.seksjon)}, s. ${esc(r.side)}<br><q>${esc(r.utdrag.replace(/\s+/g, " ").slice(0, 260))} …</q></li>`).join("")}</ul>` : "";
  return `<article class="tiltak er-${esc(k.status)}"><header><h3>${esc(a.tittel)}</h3><strong>${hoyre}</strong></header>
    <p>${esc(a.tekst)}</p>${b ? `<p class="dempet">Kilde: ${esc(b.fil)}, side ${b.side}: «${esc(b.sitat)}»</p>` : ""}${a.risiko ? `<p>Risiko: ${esc(a.risiko)}</p>` : ""}
    ${merke(k.status, k.etikett)}<p class="organ">Besluttes av: ${esc(k.organ)}</p>${a.merknader.map((m) => `<p class="dempet">${esc(m)}</p>`).join("")}${enheter}
    <details><summary>Lovlighetskontroll og hjemler</summary><ul>${k.begrunnelse.map((g) => `<li>${esc(g)}</li>`).join("")}</ul><ul>${hjemler}</ul>${rel}</details></article>`;
}
function tegnTiltak() {
  const { kort, lang, indeks } = tilstand.tiltak, gruppe = (t, l) => (l.length ? `<h4>${t}</h4>${l.map(tiltakskort).join("")}` : "");
  visFeil(indeks ? null : new Error("Regelverksindeksen er ikke tilgjengelig. Ingen hjemler er kontrollert."));
  $("kort-balanse").innerHTML = balanse("Behov i år", kort, kort.behov <= 0.5 ? "Ingen enheter i utvalget har forventet merforbruk."
    : !kort.maaneder ? "Driftstiltak rekker ikke å virke i år. Det som gjenstår, er refusjoner, enhetens fond og budsjettendring."
      : kort.udekket > 0.5 ? `Med ${kort.maaneder} ${kort.maaneder === 1 ? "måned" : "måneder"} igjen dekker tiltakene ikke hele behovet.` : `Null avvik er mulig med ${kort.maaneder} måneder igjen, hvis tiltakene gjennomføres fullt ut.`);
  $("lang-balanse").innerHTML = balanse(`Behov ${tilstand.meta.aar + 1}`, lang, `Behovet er driftsnivået over rammen (${kr(lang.strukturelt)}) og inndekning av årets underskudd (${kr(lang.inndekning)}).`);
  $("kort-regel").innerHTML = gruppe("Regelbaserte tiltak", kort.tiltak);
  $("lang-regel").innerHTML = gruppe("Regelbaserte tiltak", lang.tiltak.filter((a) => a.kilde === "regel"));
  const forslag = lang.tiltak.filter((a) => a.kilde === "budsjettforslag");
  $("lang-forslag").innerHTML = forslag.length ? `<h4>Kommunedirektørens budsjettforslag ${tilstand.meta.aar + 1}–${tilstand.meta.aar + 4}</h4>
    <p class="dempet">${lang.forslag_vedtatt ? "Vedtatt i kommunestyret." : `Til behandling i kommunestyret ${new Date(lang.behandling).toLocaleDateString("nb-NO")}. Vedtaket er ikke registrert i appen.`} Beløpene er samlet for området. Kuttene senker rammene og er derfor ikke regnet som dekning av behovet over. Forslaget har også et generelt krav på 1,5 % per år, som tilsvarer ${kr(lang.generelt_krav)} for utvalget.</p>${forslag.map(tiltakskort).join("")}` : "";
  tegnAi();
}
function tegnAi() {
  const r = tilstand.ai?.resultat;
  for (const h of ["kort", "lang"]) {
    const l = r ? r.tiltak.filter((a) => a.horisont === h) : [];
    $(`${h}-ai`).innerHTML = r ? `<h4>AI-forslag, ${esc(r.modell)}</h4><p class="dempet">Alternativ til de regelbaserte tiltakene, skal ikke legges sammen med dem. Dekker ${kr(r.balanse[h].dekket)} av ${kr(r.balanse[h].behov)}.</p>${l.length ? l.map(tiltakskort).join("") : "<p>Modellen ga ingen gyldige forslag her.</p>"}` : "";
  }
}

const AI_NOKKEL = "okonomi-ai";
const aiValg = () => ({ ...valg(), enhet: $("enhet").value || null, maaned: Number($("maaned").value), fra_maaned: Number(tilstand.fra), niva: $("niva").value, inndekning_aar: Number($("inndekning").value) });
const sammeValg = (v) => Object.entries(aiValg()).every(([k, x]) => (v[k] || null) === (x || null));
function modellinfo() {
  const m = tilstand.meta.modeller.find((x) => x.id === $("modell").value);
  $("ai-info").textContent = !m.klar ? "Modellen mangler API-nøkkel på denne maskinen."
    : m.sky ? "Sender summer per enhet til Anthropic med nøytrale nøkler (E1, E2 …), uten navn og koder. Bruken koster penger."
      : "Kjører på egen maskin uten at tall sendes ut. Regn med 10–15 minutter.";
  $("ai-start").disabled = !m.klar || Boolean(tilstand.jobb);
}
async function folg(id) {
  tilstand.jobb = id; modellinfo(); $("ai-avbryt").hidden = false;
  try {
    for (;;) {
      const j = await api(`/api/anbefalinger/${id}`);
      if (j.status !== "kjorer") {
        $("ai-status").textContent = j.status === "ferdig" ? ["Ferdig.", ...j.resultat.merknader].join(" ") : j.feil;
        if (j.status === "ferdig") {
          if (sammeValg(j.valg)) { tilstand.ai = j; tegnAi(); }
          else $("ai-status").textContent = "Forslagene er ferdige, men gjelder et annet utvalg enn det som vises nå.";
        }
        break;
      }
      const s = Math.max(0, Math.round((Date.now() - new Date(j.startet)) / 1000));
      $("ai-status").textContent = `${j.steg} … ${Math.floor(s / 60)} min ${s % 60} s`;
      await new Promise((r) => setTimeout(r, 2000));
    }
  } catch (e) { $("ai-status").textContent = e.message; } finally { tilstand.jobb = null; $("ai-avbryt").hidden = true; modellinfo(); }
}
async function startAi() {
  $("ai-start").disabled = true; tilstand.ai = null; tegnAi(); $("ai-status").textContent = "Starter …";
  try {
    const j = await api("/api/anbefalinger", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...aiValg(), modell: $("modell").value }) });
    localStorage.setItem(AI_NOKKEL, j.id);
    await folg(j.id);
  } catch (e) { $("ai-status").textContent = e.message; modellinfo(); }
}

function notat() {
  const r = tilstand.rapport, { kort, lang } = tilstand.tiltak, ai = tilstand.ai?.resultat;
  const enhet = $("enhet").selectedOptions[0].textContent, ut = [];
  const punkt = (a) => {
    const k = a.kontroll, b = a.budsjett;
    ut.push(`### ${a.tittel}`, "", a.tekst, "", `- Beløp: ${b ? Object.entries(b.belop).map(([x, v]) => `${x}: ${kr(v)}`).join(", ") : a.belop ? kr(a.belop) : "ikke tallfestet"}`,
      `- Lovlighet: ${k.etikett}`, `- Besluttes av: ${k.organ}`, ...k.begrunnelse.map((g) => `- ${g}`),
      ...k.hjemler.map((h) => `- Hjemmel: ${h.dokument} ${h.sted}${h.bekreftet ? "" : " (ikke bekreftet)"}: «${h.sitat}»`), "");
  };
  const del = (t, b, l) => { ut.push(`## ${t}`, "", `Behov ${kr(b.behov)}. Dekket ${kr(b.dekket)}. Ikke dekket ${kr(b.udekket)}.`, ""); l.forEach(punkt); };
  ut.push("# Utkast: tiltak for økonomisk balanse", "", `Utvalg: ${enhet}. Regnskap til og med ${MND[r.maaned - 1]} ${r.aar}. Laget ${new Date().toLocaleDateString("nb-NO")}.`, "",
    "Dette er beslutningsstøtte. Innholdet må vurderes faglig og godkjennes av rett myndighet.", "", "## Økonomisk status", "",
    `Avvik hittil i år: ${kr(r.total.avvik)}. Forventet årsavvik: ${kr(r.total.arsavvik)}. Positivt tall er merforbruk.`, "",
    "## Delegert myndighet", "", "Formannskapets myndighet følger av § 4-1 i delegeringsreglementet for Vennesla kommune. Beslutningsnivå står under hvert tiltak.", "");
  del("Kort sikt, regelbasert", kort, kort.tiltak);
  del(`Lengre sikt, regelbasert og budsjettforslag ${r.aar + 1}`, lang, lang.tiltak);
  if (ai) for (const [h, t] of [["kort", "AI-forslag på kort sikt"], ["lang", "AI-forslag på lengre sikt"]]) del(t, ai.balanse[h], ai.tiltak.filter((a) => a.horisont === h && a.kontroll.status !== "stanset"));
  const url = URL.createObjectURL(new Blob([ut.join("\n")], { type: "text/markdown;charset=utf-8" }));
  Object.assign(document.createElement("a"), { href: url, download: `tiltak_${r.aar}_${String(r.maaned).padStart(2, "0")}${r.enhet ? `_${r.enhet}` : ""}.md` }).click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/* ---------- Oppstart og hendelser ---------- */
function fyllFra() {
  const siste = Number($("maaned").value), naa = new Date(tilstand.meta.i_dag), aar = tilstand.meta.aar;
  const idag = naa.getFullYear() > aar ? 13 : naa.getFullYear() < aar ? siste + 1 : Math.max(siste + 1, naa.getMonth() + (naa.getDate() <= 15 ? 1 : 2));
  const behold = tilstand.fra && tilstand.fra > siste ? Number(tilstand.fra) : idag;
  const linjer = [];
  for (let m = siste + 1; m <= 12; m++) linjer.push(`<option value="${m}">${stor(MND[m - 1])}${m === idag ? " (fra i dag)" : ""}</option>`);
  linjer.push(`<option value="13">Neste år${idag === 13 ? " (fra i dag)" : ""}</option>`);
  document.querySelectorAll("[data-fra]").forEach((s) => { s.innerHTML = linjer.join(""); s.value = behold; });
  tilstand.fra = behold;
}
async function hentAlt() {
  const nr = ++tilstand.hent;
  try {
    const [rapport, tiltak] = await Promise.all([api(`/api/rapport?${sporring(valg())}`),
      api(`/api/tiltak?${sporring({ ...valg(), fra_maaned: tilstand.fra, niva: $("niva").value, inndekning_aar: $("inndekning").value })}`)]);
    if (nr !== tilstand.hent) return; // et nyere valg er allerede på vei
    Object.assign(tilstand, { rapport, tiltak });
    if (tilstand.ai && !sammeValg(tilstand.ai.valg)) { tilstand.ai = null; if (!tilstand.jobb) $("ai-status").textContent = "Utvalget er endret. Lag nye AI-forslag."; }
    tegnRapport(); tegnTiltak(); await simuler();
  } catch (e) { if (nr === tilstand.hent) visFeil(e); }
}
function visSide(navn, fokus) {
  if (!SIDER.includes(navn)) navn = "status";
  for (const s of SIDER) {
    const valgt = s === navn;
    $(`side-${s}`).hidden = !valgt; $(`fane-${s}`).setAttribute("aria-selected", valgt); $(`fane-${s}`).tabIndex = valgt ? 0 : -1;
  }
  if (fokus) $(`fane-${navn}`).focus();
  history.replaceState(null, "", `#${navn}`);
}

async function start() {
  visSide(location.hash.slice(1));
  try { tilstand.meta = await api("/api/meta"); } catch (e) { visFeil(e); $("undertittel").textContent = ""; return; }
  const m = tilstand.meta;
  $("enhet").innerHTML += m.enheter.map((e) => `<option value="${esc(e.kode)}">${esc(e.kode)} ${esc(e.navn)}</option>`).join("");
  $("maaned").innerHTML = Array.from({ length: m.siste_maaned }, (_, i) => `<option value="${i + 1}">${stor(MND[i])} ${m.aar}</option>`).join("");
  $("maaned").value = m.siste_maaned;
  $("modell").innerHTML = m.modeller.map((x) => `<option value="${esc(x.id)}">${esc(x.navn)}</option>`).join("");
  $("modell").value = m.standardmodell;
  fyllFra(); modellinfo();

  SIDER.forEach((s, i) => {
    $(`fane-${s}`).onclick = () => visSide(s);
    $(`fane-${s}`).onkeydown = (e) => {
      const steg = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
      if (steg) visSide(SIDER[(i + steg + SIDER.length) % SIDER.length], true);
    };
  });
  $("enhet").onchange = hentAlt;
  $("maaned").onchange = () => { fyllFra(); hentAlt(); };
  $("niva").onchange = hentAlt; $("inndekning").onchange = hentAlt; $("modell").onchange = modellinfo;
  document.querySelectorAll("[data-fra]").forEach((s) => { s.onchange = () => { tilstand.fra = Number(s.value); fyllFra(); hentAlt(); }; });
  let vent;
  ["variabel_lonn", "innkjop", "vakanse"].forEach((n) => { $(`sim-${n}`).oninput = () => { clearTimeout(vent); vent = setTimeout(() => simuler().catch(visFeil), 80); }; });
  $("sim-nullstill").onclick = () => { ["variabel_lonn", "innkjop", "vakanse"].forEach((n) => { $(`sim-${n}`).value = 0; }); simuler().catch(visFeil); };
  $("ai-start").onclick = startAi;
  $("ai-avbryt").onclick = () => tilstand.jobb && api(`/api/anbefalinger/${tilstand.jobb}/avbryt`, { method: "POST" }).catch((e) => { $("ai-status").textContent = e.message; });
  $("notat").onclick = () => tilstand.tiltak && notat();
  document.addEventListener("click", (e) => { const b = e.target.closest("[data-enhet]"); if (b) { $("enhet").value = b.dataset.enhet; visSide("detaljer"); hentAlt(); } });
  document.addEventListener("pointermove", (e) => {
    const t = e.target.closest?.("[data-tips]");
    if (t) visTips(t.dataset.tips, e.clientX, e.clientY); else if (!e.target.closest?.("svg")) skjulTips();
  });
  await hentAlt();
  const forrige = localStorage.getItem(AI_NOKKEL);
  if (forrige) {
    const j = await api(`/api/anbefalinger/${forrige}`).catch(() => null);
    if (j?.status === "kjorer") folg(forrige);
    else if (j?.status === "ferdig" && sammeValg(j.valg)) { tilstand.ai = j; tegnAi(); $("ai-status").textContent = `Viser forslag laget ${new Date(j.ferdig).toLocaleString("nb-NO")}.`; }
  }
}
start();
