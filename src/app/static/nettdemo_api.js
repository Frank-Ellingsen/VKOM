// Svarer på de samme kallene som server.py, men regner i nettleseren. Brukes bare i nettdemoen (src/app/nettdemo.py).
// Reglene er de samme som i src/okonomi/. tests/test_nettdemo.py sammenligner svarene med Python for alle valg.
const DEMO = JSON.parse(document.getElementById("demodata").textContent);
const demoApi = (() => {
  const KORT = ["variabel_lonn", "innkjop", "vakanse"], LANG = ["variabel_lonn", "innkjop", "bemanningsplan"], C = DEMO.cfg;
  const r2 = (v) => Number(v.toFixed(2)), r4 = (v) => Number(v.toFixed(4));  // runder den lagrede verdien, slik Python gjør
  const sum = (l, f) => l.reduce((s, x) => s + f(x), 0);
  const DIM = { enhet: ["enhet", DEMO.enheter], funksjon: ["funksjon", DEMO.funksjoner], konto: ["konto", DEMO.kontoer] };

  function rag(avvik, budsjett) {
    if (avvik <= 0) return "gronn";
    return avvik <= C.toleranse.kroner || (budsjett && avvik / Math.abs(budsjett) <= C.toleranse.prosent) ? "gul" : "rod";
  }
  function linje(r, b, a, m) {
    const p = (r / m) * 12;
    return { regnskap: r2(r), budsjett: r2(b), avvik: r2(r - b), avvik_andel: b ? r4((r - b) / Math.abs(b)) : null, rag: rag(r - b, b),
      arsbudsjett: r2(a), prognose: r2(p), arsavvik: r2(p - a) };
  }
  const utvalg = (enhet) => DEMO.rader.filter((x) => !enhet || x.enhet === enhet);
  function maanedsvalg(enhet, m) {
    m = Number(m) || DEMO.siste;
    if (m < 1 || m > DEMO.siste) throw new Error(`Måned må være mellom 1 og ${DEMO.siste}`);
    if (enhet && !DEMO.enheter[enhet]) throw new Error("Ukjent enhet");
    return m;
  }
  function rapport(enhet, maaned) {
    const m = maanedsvalg(enhet, maaned), rader = utvalg(enhet), per = {};
    for (const [d, [felt, navn]] of Object.entries(DIM)) {
      const g = {};
      for (const x of rader) { const s = (g[x[felt]] ??= [0, 0, 0]); s[0] += x.r[m - 1]; s[1] += x.b[m - 1]; s[2] += x.a[m - 1]; }
      per[`per_${d}`] = Object.entries(g).map(([kode, s]) => ({ kode, navn: d === "enhet" ? navn[kode].navn : navn[kode], ...linje(...s, m) })).sort((p, q) => q.avvik - p.avvik);
    }
    const e = per.per_enhet, total = linje(sum(e, (x) => x.regnskap), sum(e, (x) => x.budsjett), sum(e, (x) => x.arsbudsjett), m);
    const R = (i) => sum(rader, (x) => x.r[i - 1]), snitt = total.regnskap / m;
    const serie = Array.from({ length: 12 }, (_, i) => i + 1).map((n) => ({ maaned: n, budsjett: r2(sum(rader, (x) => x.b[n - 1])), regnskap: n <= m ? r2(R(n)) : null, prognose: n >= m ? r2(snitt * n) : null }));
    const normale = [];
    for (let n = 1; n <= m; n++) if (![6, 7].includes(n)) normale.push(R(n) - (n > 1 ? R(n - 1) : 0));
    const normal = total.regnskap + (sum(normale, (v) => v) / normale.length) * (12 - m);
    return { aar: DEMO.aar, maaned: m, enhet: enhet || null, total, serie, ...per, metoder: [
      { navn: "Resten av året på budsjett", arsavvik: total.avvik }, { navn: "Lineær framskriving", arsavvik: total.arsavvik },
      { navn: "Normalmåneder uten juni og juli", arsavvik: r2(normal - total.arsbudsjett) }] };
  }
  function grunnlag(m) {
    return Object.entries(DEMO.enheter).map(([kode, e]) => {
      const rader = utvalg(kode), del = (f) => sum(rader.filter(f), (x) => x.r[m - 1]) / m, G = C.grupper;
      const ars = sum(rader, (x) => x.a[m - 1]), avvik = (sum(rader, (x) => x.r[m - 1]) / m) * 12 - ars;
      const fast = del((x) => G.fastlonn.includes(x.art));
      return { kode, navn: e.navn, arsavvik: avvik, arsbudsjett: ars, behov: Math.max(0, avvik), ledig: Math.max(0, -avvik), barnehage: e.barnehage, skole: e.skole,
        base: { variabel_lonn: del((x) => G.variabel_lonn.includes(x.art)), innkjop: del((x) => x.kjop && !G.innkjop_unntatt.includes(x.art)), vakanse: fast, bemanningsplan: fast } };
    });
  }
  function fordel(enheter, behov, typer, satser, mnd) {
    const belop = Object.fromEntries(typer.map((t) => [t, {}])), rest = { ...behov };
    for (const e of enheter) for (const t of typer) {
      const kutt = Math.min(rest[e.kode], e.base[t] * satser[t] * mnd);
      if (kutt > 0.5) { belop[t][e.kode] = kutt; rest[e.kode] -= kutt; }
    }
    return [belop, rest];
  }
  function anbefaling(type, horisont, belop, enheter, mnd = 0, fast = null) {
    const navn = Object.fromEntries(enheter.map((e) => [e.kode, e])), regel = C.typer[type];
    const linjer = Object.entries(belop || {}).map(([k, b]) => ({ kode: k, navn: navn[k].navn, belop: r2(b), andel: mnd && navn[k].base[type] ? r4(b / (navn[k].base[type] * mnd)) : null }));
    const base = sum(linjer, (x) => navn[x.kode].base[type] || 0) * mnd, total = sum(linjer, (x) => x.belop);
    return { type, horisont, kilde: "regel", tittel: regel.tittel, tekst: regel.tekst, enheter: linjer, merknader: [],
      belop: fast ?? (linjer.length ? r2(total) : null), andel: linjer.length && base ? r4(total / base) : null };
  }
  function vurder(a, enheter) {
    const regel = C.typer[a.type], koder = a.enheter.length ? a.enheter.map((x) => x.kode) : enheter.map((e) => e.kode);
    const berort = enheter.filter((e) => koder.includes(e.kode)), navn = [...regel.hjemler], grunner = [];
    let status;
    if (["kommunestyre", "levekar"].includes(regel.organ)) { status = "politisk"; grunner.push("Saken er prinsipiell eller endrer vedtatte rammer, vedtekter eller forskrift."); }
    else if (regel.organ === "omdisponering") { status = "vilkar"; grunner.push("Kommunedirektøren kan flytte budsjett mellom enheter når saken ikke er prinsipiell og ikke strider mot budsjettvedtaket. Ellers avgjør formannskapet."); }
    else { status = "administrativ"; grunner.push("Driftstiltak innenfor vedtatt ramme."); }
    if (regel.bemanning) {
      if (berort.some((e) => e.barnehage)) { navn.push("bhl_26"); grunner.push("Barnehage: grunnbemanningen må være oppfylt etter tiltaket."); }
      if (berort.some((e) => e.skole)) { navn.push("oppl_14_2"); grunner.push("Skole: gruppestørrelsen må være trygg og pedagogisk forsvarlig."); }
      if (status === "administrativ" && berort.some((e) => e.barnehage || e.skole)) status = "vilkar";
    }
    if (["vakanse", "bemanningsplan"].includes(a.type)) grunner.push("Drøfting med tillitsvalgte og stillingsvern må vurderes særskilt. Arbeidsmiljøloven må kontrolleres utenfor appen.");
    const hjemler = [...new Set(navn)].map((n) => C.hjemler[n]), mangler = hjemler.filter((h) => !h.bekreftet);
    if (mangler.length) { status = "avklar"; grunner.push(`Ikke bekreftet i regelverksindeksen: ${mangler.map((h) => `${h.dokument} ${h.sted}`).join(", ")}.`); }
    return { status, etikett: C.status[status], organ: C.organ[regel.organ], begrunnelse: grunner, hjemler, relaterte: [] };
  }
  function plan(v) {
    const m = maanedsvalg(v.enhet, v.maaned), fra = Number(v.fra_maaned) || m + 1, mnd = 13 - fra;
    if (fra <= m || fra > 13) throw new Error(`Tiltak kan tidligst virke fra måned ${m + 1}`);
    const alle = grunnlag(m), enheter = alle.filter((e) => !v.enhet || e.kode === v.enhet), iUtvalg = new Set(enheter.map((e) => e.kode));
    const behov = Object.fromEntries(enheter.map((e) => [e.kode, e.behov]));
    const [belop, rest] = fordel(enheter, behov, KORT, C.satser[v.niva || "tak"], mnd);
    const tiltak = KORT.filter((t) => Object.keys(belop[t]).length).map((t) => anbefaling(t, "kort", belop[t], enheter, mnd));
    const sBehov = sum(enheter, (e) => e.behov), udekket = sum(Object.values(rest), (x) => x), ledig = sum(alle, (e) => e.ledig);
    if (sBehov > 0.5) tiltak.push(anbefaling("refusjonskontroll", "kort", null, enheter));
    if (udekket > 0.5) {
      if (ledig > 0.5) {
        const giver = alle.filter((e) => e.ledig > 0.5 && !iUtvalg.has(e.kode)).map((e) => e.navn).join(", ") || "enheter i utvalget";
        const a = anbefaling("omdisponering", "kort", null, enheter, 0, r2(Math.min(udekket, ledig)));
        a.tekst += ` Ledig ramme finnes hos: ${giver}.`;
        tiltak.push(a);
      }
      tiltak.push(anbefaling("enhetsfond", "kort", null, enheter), anbefaling("budsjettendring", "kort", null, enheter, 0, r2(udekket)));
    }
    return { enheter, rest, kort: { maaneder: mnd, behov: r2(sBehov), dekket: r2(sBehov - udekket), udekket: r2(udekket), ledig: r2(ledig), tiltak, fra_maaned: fra } };
  }
  function tiltak(v) {
    const { enheter, rest, kort } = plan(v), aar = Number(v.inndekning_aar) || 1;
    const behov = Object.fromEntries(enheter.map((e) => [e.kode, e.behov + rest[e.kode] / aar])), sBehov = sum(Object.values(behov), (x) => x);
    const [belop, igjen] = fordel(enheter, behov, LANG, C.satser.lang, 12), udekket = sum(Object.values(igjen), (x) => x), sRest = sum(Object.values(rest), (x) => x);
    const l = LANG.filter((t) => Object.keys(belop[t]).length).map((t) => anbefaling(t, "lang", belop[t], enheter, 12));
    if (sRest / aar > 0.5) l.push(anbefaling("inndekningsavtale", "lang", null, enheter, 0, r2(sRest)));
    if (udekket > 0.5) l.push(anbefaling("rammeendring", "lang", null, enheter, 0, r2(udekket)));
    const lang = { strukturelt: r2(sum(enheter, (e) => e.behov)), inndekning: r2(sRest / aar), inndekning_aar: aar, behov: r2(sBehov), dekket: r2(sBehov - udekket), udekket: r2(udekket), tiltak: l };
    for (const a of [...kort.tiltak, ...l]) a.kontroll = vurder(a, enheter);
    return { kort, lang, indeks: true };
  }
  function simuler(v) {
    const { enheter, kort } = plan({ ...v, niva: "tak" }), uten = sum(enheter, (e) => e.arsavvik);
    const deler = Object.fromEntries(KORT.map((t) => [t, r2(sum(enheter, (e) => e.base[t]) * (Number(v[t]) || 0) * kort.maaneder)])), spart = sum(Object.values(deler), (x) => x);
    return { uten: r2(uten), deler, innsparing: r2(spart), med: r2(uten - spart), maaneder: kort.maaneder };
  }
  return async (sti) => {
    const url = new URL(sti, "http://demo"), v = Object.fromEntries(url.searchParams);
    if (url.pathname === "/api/meta") return { aar: DEMO.aar, siste_maaned: DEMO.siste, i_dag: DEMO.i_dag, standardmodell: "ingen", modeller: [{ id: "ingen", navn: "Ikke med i nettdemoen", sky: false, klar: false }],
      enheter: Object.entries(DEMO.enheter).map(([kode, e]) => ({ kode, navn: e.navn })) };
    if (url.pathname === "/api/rapport") return rapport(v.enhet, v.maaned);
    if (url.pathname === "/api/tiltak") return tiltak(v);
    if (url.pathname === "/api/simuler") return simuler(v);
    throw new Error("Ikke med i nettdemoen");
  };
})();
