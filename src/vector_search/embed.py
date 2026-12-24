"""Embedding via lokal Ollama. Ingen tekst sendes ut av maskinen."""

import json
import logging
import urllib.error
import urllib.request
from typing import Protocol

logger = logging.getLogger(__name__)


class EmbeddingError(Exception):
    """Embedding kunne ikke beregnes."""


class Embedder(Protocol):
    modell: str
    dimensjon: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class OllamaEmbedder:
    def __init__(self, url: str, modell: str, dimensjon: int, timeout: float = 300,
                 hold_lastet: str | None = None) -> None:
        self.url = url.rstrip("/")
        self.modell = modell
        self.dimensjon = dimensjon
        self.timeout = timeout
        self.hold_lastet = hold_lastet

    @classmethod
    def from_settings(cls, settings: dict) -> "OllamaEmbedder":
        o = settings["ollama"]
        return cls(o["url"], o["modell"], o["dimensjon"], o["timeout_sekunder"])

    def embed(self, texts: list[str]) -> list[list[float]]:
        body = {"model": self.modell, "input": texts, "truncate": True}
        if self.hold_lastet:
            body["keep_alive"] = self.hold_lastet
        payload = json.dumps(body).encode("utf-8")
        request = urllib.request.Request(f"{self.url}/api/embed", payload, {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                vectors = json.load(response)["embeddings"]
        except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError) as exc:
            raise EmbeddingError(f"Ollama ({self.url}, {self.modell}): {exc}") from exc
        if len(vectors) != len(texts) or any(len(v) != self.dimensjon for v in vectors):
            raise EmbeddingError(f"Uventet svar fra Ollama: {len(vectors)} vektorer for {len(texts)} tekster")
        return vectors
