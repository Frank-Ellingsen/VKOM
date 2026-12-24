"""Felles inngang til språkmodeller med skjemastyrt svar og revisjonslogg."""

import json
import logging
import os
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

import anthropic
import httpx

from src.okonomi.config import ROOT, load_llm

logger = logging.getLogger(__name__)


class LLMFeil(Exception):
    """Modellen svarte ikke, eller svaret kunne ikke brukes."""


class Overbelastet(LLMFeil):
    """Leverandøren har ikke kapasitet nå. En reservemodell kan svare i stedet."""


class Modell(Protocol):
    navn: str

    async def svar(self, system: str, melding: str, skjema: dict[str, Any]) -> dict[str, Any]: ...


def _logg(leverandor: str, modell: str, status: str, inn: int | None, ut: int | None) -> None:
    """Logger bruk og dataklasse, aldri innholdet."""
    sti: Path = ROOT / load_llm()["logg"]
    sti.parent.mkdir(parents=True, exist_ok=True)
    with sti.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"tid": datetime.now(timezone.utc).isoformat(timespec="seconds"), "leverandor": leverandor,
                            "modell": modell, "dataklasse": "intern, anonymiserte enhetsnøkler", "status": status,
                            "tokens_inn": inn, "tokens_ut": ut}, ensure_ascii=False) + "\n")


def uten_grenser(skjema: Any) -> Any:
    """Claude godtar ikke lengde- og antallsgrenser i skjemaet. De håndheves i agenten."""
    if isinstance(skjema, dict):
        return {k: uten_grenser(v) for k, v in skjema.items() if k not in ("maxItems", "maxLength")}
    if isinstance(skjema, list):
        return [uten_grenser(v) for v in skjema]
    return skjema


def _les_json(tekst: str) -> dict[str, Any]:
    try:
        data = json.loads(tekst)
    except json.JSONDecodeError as exc:
        raise LLMFeil("Modellen ga et ufullstendig svar. Prøv igjen.") from exc
    if not isinstance(data, dict):
        raise LLMFeil("Modellen svarte i feil format.")
    return data


class OllamaModell:
    def __init__(self, cfg: dict) -> None:
        self.cfg, self.navn = cfg, cfg["navn"]

    async def svar(self, system: str, melding: str, skjema: dict[str, Any]) -> dict[str, Any]:
        c = self.cfg
        innhold = {"model": c["modell"], "stream": False, "think": False, "format": skjema, "keep_alive": "10m",
                   "options": {"num_ctx": c["num_ctx"], "num_predict": c["maks_tokens"], "temperature": 0.2},
                   "messages": [{"role": "system", "content": system}, {"role": "user", "content": melding}]}
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(c["timeout_sekunder"], connect=5)) as klient:
                r = await klient.post(f"{c['url'].rstrip('/')}/api/chat", json=innhold)
                r.raise_for_status()
                data = r.json()
        except (httpx.HTTPError, json.JSONDecodeError) as exc:
            _logg("ollama", c["modell"], type(exc).__name__, None, None)
            raise LLMFeil(f"Ollama svarte ikke ({type(exc).__name__}). Kontroller at Ollama kjører.") from exc
        _logg("ollama", c["modell"], data.get("done_reason", "ukjent"), data.get("prompt_eval_count"),
              data.get("eval_count"))
        if data.get("done_reason") == "length":
            raise LLMFeil("Svaret ble avkortet. Øk maks_tokens for lokal modell i config/llm_routing.yaml.")
        return _les_json(data.get("message", {}).get("content", ""))


def _claude_feil(exc: anthropic.AnthropicError) -> LLMFeil:
    if isinstance(exc, anthropic.AuthenticationError):
        return LLMFeil("Claude avviste påloggingen. Kontroller API-nøkkelen.")
    if isinstance(exc, anthropic.RateLimitError):
        return LLMFeil("Claude har nådd bruksgrensen. Prøv igjen senere.")
    if isinstance(exc, anthropic.APIStatusError):
        if "credit balance" in str(exc).lower():
            return LLMFeil("API-kontoen hos Anthropic mangler kreditt. Fyll på i Claude Console, eller bruk lokal modell.")
        return LLMFeil(f"Claude svarte med feil {exc.status_code}: {exc.message}")
    if isinstance(exc, anthropic.APIConnectionError):
        return LLMFeil("Fikk ikke kontakt med Claude. Kontroller nettverket.")
    return LLMFeil("Claude er ikke satt opp på denne maskinen.")


class ClaudeModell:
    def __init__(self, cfg: dict, klient: anthropic.AsyncAnthropic | None = None) -> None:
        self.cfg, self.navn, self.klient = cfg, cfg["navn"], klient

    async def svar(self, system: str, melding: str, skjema: dict[str, Any]) -> dict[str, Any]:
        c = self.cfg
        status, bruk = "feil", None
        try:
            klient = self.klient or anthropic.AsyncAnthropic(timeout=c["timeout_sekunder"])
            r = await klient.beta.messages.create(
                model=c["modell"], max_tokens=c["maks_tokens"], system=system,
                messages=[{"role": "user", "content": melding}],
                output_config={"effort": c["innsats"],
                               "format": {"type": "json_schema", "schema": uten_grenser(skjema)}},
                betas=["server-side-fallback-2026-07-01"], fallbacks="default")
            status, bruk = str(r.stop_reason), r.usage
        except anthropic.AnthropicError as exc:
            raise _claude_feil(exc) from exc
        finally:
            _logg("anthropic", c["modell"], status, getattr(bruk, "input_tokens", None),
                  getattr(bruk, "output_tokens", None))
        if r.stop_reason == "refusal":
            raise LLMFeil("Claude avslo forespørselen.")
        if r.stop_reason == "max_tokens":
            raise LLMFeil("Svaret fra Claude ble avkortet. Øk maks_tokens i config/llm_routing.yaml.")
        return _les_json("".join(b.text for b in r.content if b.type == "text"))


async def strom_claude(c: dict, system: str, melding: str,
                       klient: anthropic.AsyncAnthropic | None = None) -> AsyncIterator[str]:
    status, bruk = "feil", None
    try:
        klient = klient or anthropic.AsyncAnthropic(timeout=c["timeout_sekunder"], max_retries=1)
        async with klient.beta.messages.stream(
                model=c["modell"], max_tokens=c["maks_tokens"], system=system,
                messages=[{"role": "user", "content": melding}], output_config={"effort": c["innsats"]},
                betas=["server-side-fallback-2026-07-01"], fallbacks="default") as strom:
            async for tekst in strom.text_stream:
                yield tekst
            r = await strom.get_final_message()
        status, bruk = str(r.stop_reason), r.usage
    except anthropic.AnthropicError as exc:
        raise _claude_feil(exc) from exc
    finally:
        _logg("anthropic", c["modell"], status, getattr(bruk, "input_tokens", None),
              getattr(bruk, "output_tokens", None))
    if status == "refusal":
        raise LLMFeil("Claude avslo forespørselen.")
    if status == "max_tokens":
        raise LLMFeil("Svaret ble avkortet. Øk maks_tokens under oppslag i config/llm_routing.yaml.")


def gemini_nokkel() -> str | None:
    return os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")


async def strom_gemini(c: dict, system: str, melding: str,
                       transport: httpx.AsyncBaseTransport | None = None) -> AsyncIterator[str]:
    nokkel = gemini_nokkel()
    if not nokkel:
        raise LLMFeil("Gemini mangler API-nøkkel på denne maskinen.")
    innhold = {"systemInstruction": {"parts": [{"text": system}]},
               "contents": [{"role": "user", "parts": [{"text": melding}]}],
               "generationConfig": {"maxOutputTokens": c["maks_tokens"],
                                    "thinkingConfig": {"thinkingLevel": c["innsats"].upper()}}}
    status, bruk, slutt = "feil", {}, None
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(c["timeout_sekunder"], connect=10),
                                     transport=transport) as klient, \
                klient.stream("POST", f"{c['url']}/models/{c['modell']}:streamGenerateContent?alt=sse",
                              json=innhold, headers={"x-goog-api-key": nokkel}) as r:
            if r.status_code != 200:
                await r.aread()
                status = f"HTTP {r.status_code}"
                if r.status_code == 429:
                    raise LLMFeil("Gemini har nådd bruksgrensen. Prøv igjen senere.")
                if r.status_code in (401, 403) or "API_KEY_INVALID" in r.text:
                    raise LLMFeil("Gemini avviste påloggingen. Kontroller API-nøkkelen.")
                if r.status_code in (500, 503, 504):
                    raise Overbelastet("Gemini er overbelastet. Prøv igjen senere.")
                raise LLMFeil(f"Gemini svarte med feil {r.status_code}.")
            async for linje in r.aiter_lines():
                if not linje.startswith("data:"):
                    continue
                data = json.loads(linje[5:])
                bruk = data.get("usageMetadata", bruk)
                slutt = data.get("promptFeedback", {}).get("blockReason") or slutt
                for kandidat in data.get("candidates", [])[:1]:
                    slutt = kandidat.get("finishReason") or slutt
                    for del_ in kandidat.get("content", {}).get("parts", []):
                        if del_.get("text") and not del_.get("thought"):
                            yield del_["text"]
        status = slutt or "ukjent"
    except httpx.TimeoutException as exc:
        raise Overbelastet("Gemini svarte ikke innen fristen. Prøv igjen senere.") from exc
    except (httpx.HTTPError, json.JSONDecodeError) as exc:
        raise LLMFeil(f"Fikk ikke et brukbart svar fra Gemini ({type(exc).__name__}).") from exc
    finally:
        ut = [bruk.get(k) for k in ("candidatesTokenCount", "thoughtsTokenCount") if bruk.get(k) is not None]
        _logg("google", c["modell"], status, bruk.get("promptTokenCount"), sum(ut) if ut else None)
    if status == "MAX_TOKENS":
        raise LLMFeil("Svaret ble avkortet. Øk maks_tokens under oppslag i config/llm_routing.yaml.")
    if status != "STOP":
        raise LLMFeil(f"Gemini fullførte ikke svaret ({status}).")


STROMMER = {"claude": strom_claude, "gemini": strom_gemini}


def lag_modell(leverandor: str) -> Modell:
    cfg = load_llm()["leverandorer"]
    if leverandor not in cfg:
        raise ValueError(f"Ukjent modell: {leverandor}")
    return ClaudeModell(cfg[leverandor]) if leverandor == "claude" else OllamaModell(cfg[leverandor])
