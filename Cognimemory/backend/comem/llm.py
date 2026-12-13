"""Local LLM client.

Talks to a local Ollama server (http://127.0.0.1:11434 by default). No cloud
service is contacted and there is no fabricated fallback: if the model cannot
answer, the caller is told so.
"""
from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


class OllamaClient:
    def __init__(self, base_url: str = "http://127.0.0.1:11434",
                 model: str = "lfm3-omni:latest", timeout: float = 180.0):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    # -- helpers ---------------------------------------------------------
    def _post(self, path: str, payload: dict) -> dict:
        req = urllib.request.Request(
            self.base_url + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:  # model missing etc.
            body = exc.read().decode("utf-8", "replace")[:400]
            raise LLMError(f"Ollama HTTP {exc.code}: {body}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise LLMError(f"Ollama unreachable at {self.base_url}: {exc}") from exc

    def available(self) -> bool:
        try:
            with urllib.request.urlopen(self.base_url + "/api/tags", timeout=3) as resp:
                return resp.status == 200
        except Exception:
            return False

    def models(self) -> list[str]:
        try:
            with urllib.request.urlopen(self.base_url + "/api/tags", timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return [m.get("name", "") for m in data.get("models", [])]
        except Exception:
            return []

    # -- generation ------------------------------------------------------
    def chat(self, messages: list[dict], *, temperature: float = 0.4,
             num_predict: int = 400) -> str:
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "think": False,
            "options": {"temperature": temperature, "num_predict": num_predict,
                        "top_p": 0.9, "repeat_penalty": 1.1},
        }
        data = self._post("/api/chat", payload)
        msg = data.get("message") or {}
        text = (msg.get("content") or "").strip()
        if not text:
            # A thinking model can burn the whole budget without emitting an
            # answer; retry once with a larger budget before giving up.
            payload["options"]["num_predict"] = max(num_predict * 2, 800)
            data = self._post("/api/chat", payload)
            msg = data.get("message") or {}
            text = (msg.get("content") or "").strip()
        if not text:
            raise LLMError("The model returned an empty answer.")
        return text
