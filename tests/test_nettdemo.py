"""Nettdemoen regner i JavaScript. Svarene skal være like Python-svarene for alle valg, og ingen virkelige navn skal med."""

import json
import re
import shutil
import subprocess

import pytest

from src.app import nettdemo, server
from src.okonomi.rapport import DataFeil, Okonomidata


@pytest.fixture(scope="module")
def demo():
    try:
        d = Okonomidata()
        return d, nettdemo.lag(d), nettdemo.nye_koder(d)
    except (DataFeil, FileNotFoundError) as exc:
        pytest.skip(str(exc))


def test_ingen_virkelige_enheter(demo):
    d, side, _ = demo
    for e in d.enheter():
        assert e["navn"] not in side and e["kode"] not in side
    egennavn = {o for e in d.enheter() for o in re.findall(r"[A-ZÆØÅ]\w{5,}", e["navn"])} - {"Seksjon", "Vennesla"}
    assert not [o for o in egennavn if re.search(rf"\b{o}\b", side) and o != "Enhet"]


@pytest.mark.skipif(not shutil.which("node"), reason="Node mangler")
def test_like_svar_som_python(demo, tmp_path):
    d, side, koder = demo
    data = re.search(r'id="demodata">(.*?)</script>', side, re.S)[1]
    kall, fasit = [], []
    for kode in [None, *koder]:
        ny = koder[kode]["ny"] if kode else ""
        for m in range(1, d.siste_maaned + 1):
            kall.append(f"/api/rapport?enhet={ny}&maaned={m}")
            fasit.append(server.rapport(kode, m))
            for fra in {m + 1, 11, 13}:
                for niva, aar in (("tak", 1), ("realistisk", 3)):
                    kall.append(f"/api/tiltak?enhet={ny}&maaned={m}&fra_maaned={fra}&niva={niva}&inndekning_aar={aar}")
                    fasit.append((kode, m, fra, niva, aar))
                kall.append(f"/api/simuler?enhet={ny}&maaned={m}&fra_maaned={fra}&variabel_lonn=0.2&innkjop=0.1&vakanse=0.03")
                fasit.append(server.simulering(kode, m, fra, 0.2, 0.1, 0.03))
    sok = server.aapne_sok(embedding=False)
    kontroll = server.Kontroll(sok)
    for i, f in enumerate(fasit):
        if isinstance(f, tuple):
            enheter, kort, lang, _ = server.planlegg(server.Valg(enhet=f[0], maaned=f[1], fra_maaned=f[2], niva=f[3], inndekning_aar=f[4]))
            lang["tiltak"] = [a for a in lang["tiltak"] if a["kilde"] == "regel"]
            for a in kort["tiltak"] + lang["tiltak"]:
                a["kontroll"] = kontroll.vurder(a, enheter)
            fasit[i] = {"kort": kort, "lang": lang, "indeks": True}
    sok.con.close()
    skript = tmp_path / "kjor.js"
    skript.write_text(
        "const document = { getElementById: () => ({ textContent: require('fs').readFileSync(process.argv[2], 'utf8') }) };\n"
        + (nettdemo.STATISK / "nettdemo_api.js").read_text(encoding="utf-8")
        + "\n(async () => { const ut = []; for (const k of JSON.parse(require('fs').readFileSync(process.argv[3], 'utf8'))) ut.push(await demoApi(k));"
          " process.stdout.write(JSON.stringify(ut)); })();", encoding="utf-8")
    (tmp_path / "data.json").write_text(data, encoding="utf-8")
    (tmp_path / "kall.json").write_text(json.dumps(kall), encoding="utf-8")
    svar = json.loads(subprocess.run(["node", skript, tmp_path / "data.json", tmp_path / "kall.json"], capture_output=True,
                                     check=True, encoding="utf-8").stdout)
    navn = {k: v["ny"] for k, v in koder.items()} | {e["navn"]: koder[e["kode"]]["navn"] for e in d.enheter()}
    bytt = re.compile("|".join(map(re.escape, sorted(navn, key=len, reverse=True))))

    def lik(js, py, sti):
        if isinstance(js, dict):
            for k in js:
                if k == "belop" and js.get("enheter"):
                    # Summen av avrundede beløp. Hver enhet kan avvike 1 øre når beløpet ligger midt mellom to øre
                    for x, y in zip(js["enheter"], py["enheter"]):
                        assert x["belop"] == pytest.approx(y["belop"], abs=0.0101), sti
                    assert js[k] == pytest.approx(py[k], abs=0.0101 * len(js["enheter"])), f"{sti}.{k}"
                    continue
                lik(js[k], py[k], f"{sti}.{k}")
        elif isinstance(js, list):
            assert len(js) == len(py), sti
            if js and isinstance(js[0], dict) and "avvik" in js[0] and "kode" in js[0]:  # like avvik kan komme i ulik rekkefølge
                js, py = sorted(js, key=lambda x: x["kode"]), sorted(py, key=lambda x: navn.get(x["kode"], x["kode"]))
            for i, (a, b) in enumerate(zip(js, py)):
                lik(a, b, f"{sti}[{i}]")
        elif isinstance(py, float) and js is not None:
            assert js == pytest.approx(py, abs=0.02 if abs(py) > 5 else 0.00011), sti
        else:
            assert js == (bytt.sub(lambda t: navn[t[0]], py) if isinstance(py, str) else py), sti

    assert len(svar) == len(fasit) > 500
    for k, js, py in zip(kall, svar, fasit):
        lik(js, py, k)
