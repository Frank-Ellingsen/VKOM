"""Felles inngang til språkmodeller med skjemastyrt svar og revisjonslogg."""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

import anthropic
import httpx

from src.okonomi.config import ROOT, load_llm

logger = logging.getLogger(__name__)


class LLMFeil(Exception):
    """Modellen svarte ikke, eller svaret kunne ikke brukes."""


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
        except anthropic.AuthenticationError as exc:
            raise LLMFeil("Claude avviste påloggingen. Kontroller API-nøkkelen.") from exc
        except anthropic.RateLimitError as exc:
            raise LLMFeil("Claude har nådd bruksgrensen. Prøv igjen senere.") from exc
        except anthropic.APIStatusError as exc:
            if "credit balance" in str(exc).lower():
                raise LLMFeil("API-kontoen hos Anthropic mangler kreditt. Fyll på i Claude Console, eller bruk lokal modell.") from exc
            raise LLMFeil(f"Claude svarte med feil {exc.status_code}: {exc.message}") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMFeil("Fikk ikke kontakt med Claude. Kontroller nettverket.") from exc
        except anthropic.AnthropicError as exc:
            raise LLMFeil("Claude er ikke satt opp på denne maskinen.") from exc
        finally:
            _logg("anthropic", c["modell"], status, getattr(bruk, "input_tokens", None),
                  getattr(bruk, "output_tokens", None))
        if r.stop_reason == "refusal":
            raise LLMFeil("Claude avslo forespørselen.")
        if r.stop_reason == "max_tokens":
            raise LLMFeil("Svaret fra Claude ble avkortet. Øk maks_tokens i config/llm_routing.yaml.")
        return _les_json("".join(b.text for b in r.content if b.type == "text"))


def lag_modell(leverandor: str) -> Modell:
    cfg = load_llm()["leverandorer"]
    if leverandor not in cfg:
        raise ValueError(f"Ukjent modell: {leverandor}")
    return ClaudeModell(cfg[leverandor]) if leverandor == "claude" else OllamaModell(cfg[leverandor])
