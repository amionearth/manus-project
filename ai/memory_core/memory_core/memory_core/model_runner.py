from __future__ import annotations

import ipaddress
import json
import logging
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator, FormatChecker

log = logging.getLogger("memory_core.models")


class ModelUnavailable(RuntimeError):
    pass


class LocalModelRunner:
    """Thin local HTTP adapter for llama.cpp/LM Studio and Ollama.

    The runner deliberately rejects non-loopback hosts by default. Requests never
    include patient source content in logs.
    """
    def __init__(self, config: dict[str, Any]):
        self.config = config
        self.runtime = config.get("runtime", {})
        self.provider = self.runtime.get("provider", "llama_cpp")
        self.timeout = float(self.runtime.get("timeout_seconds", 15))
        self.connect_timeout = float(self.runtime.get("connect_timeout_seconds", 1))
        self.enabled = bool(self.runtime.get("enabled", True))
        self.models = config.get("models", {})
        self.chat_url = self.runtime.get("chat_base_url", "http://127.0.0.1:8080/v1").rstrip("/")
        self.embedding_url = self.runtime.get("embedding_base_url", self.chat_url).rstrip("/")
        if not self.runtime.get("allow_non_loopback", False):
            self._require_loopback(self.chat_url)
            self._require_loopback(self.embedding_url)

    def available(self) -> bool:
        return self._url_available(self.chat_url)

    def embedding_available(self) -> bool:
        return self._url_available(self.embedding_url)

    def _url_available(self, url: str) -> bool:
        if not self.enabled:
            return False
        parsed = urllib.parse.urlparse(url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        try:
            with socket.create_connection((host, port), timeout=self.connect_timeout):
                return True
        except OSError:
            return False

    @staticmethod
    def _require_loopback(url: str) -> None:
        host = urllib.parse.urlparse(url).hostname
        if not host:
            raise ValueError(f"Missing host in local model URL: {url}")
        try:
            local = ipaddress.ip_address(host).is_loopback
        except ValueError:
            local = host == "localhost" or host.endswith(".localhost")
        if not local:
            raise ValueError("Offline-only inference requires a loopback model endpoint")

    @staticmethod
    def _post(url: str, data: dict[str, Any], timeout: float) -> dict[str, Any]:
        req = urllib.request.Request(url, data=json.dumps(data).encode(), headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as res:
                return json.loads(res.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise ModelUnavailable(f"Local model endpoint unavailable: {type(exc).__name__}: {exc}") from exc

    def chat_json(self, prompt: str, schema: dict[str, Any], *, role: str = "main", cancel_event=None) -> dict[str, Any]:
        if not self.available():
            raise ModelUnavailable("No configured local inference server is listening")
        model_info = self.models.get(role, self.models.get("main", {}))
        model_id = model_info.get("served_name", model_info.get("hf_id", "local-model"))
        validator = Draft202012Validator(schema, format_checker=FormatChecker())
        system = "Return exactly one JSON object matching the supplied schema. Use only information present in the input. Do not guess identities or facts."
        user = prompt
        attempts = int(self.config.get("app", {}).get("json_repair_attempts", 1)) + 1
        last_error: Exception | None = None
        for attempt in range(attempts):
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("generation preempted by a live query")
            try:
                if self.provider == "ollama":
                    result = self._post(self.chat_url.removesuffix("/v1") + "/api/chat", {
                        "model": model_id,
                        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                        "stream": False,
                        "format": schema,
                        "options": {"temperature": self.runtime.get("temperature", 0), "num_predict": self.runtime.get("max_tokens", 900)},
                    }, self.timeout)
                    text = result.get("message", {}).get("content", "")
                else:
                    body: dict[str, Any] = {
                        "model": model_id,
                        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                        "temperature": self.runtime.get("temperature", 0),
                        "max_tokens": self.runtime.get("max_tokens", 900),
                    }
                    if self.runtime.get("strict_json_schema", True):
                        body["response_format"] = {"type": "json_schema", "json_schema": {"name": "memory_frame", "strict": True, "schema": schema}}
                    else:
                        body["response_format"] = {"type": "json_object"}
                    result = self._post(self.chat_url + "/chat/completions", body, self.timeout)
                    text = result["choices"][0]["message"]["content"]
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("generation preempted by a live query")
                if isinstance(text, dict):
                    obj = text
                else:
                    obj = json.loads(self._strip_fence(str(text)))
                errors = list(validator.iter_errors(obj))
                if errors:
                    raise ValueError("schema validation: " + "; ".join(e.message for e in errors[:3]))
                return obj
            except ModelUnavailable:
                raise
            except (KeyError, ValueError, TypeError) as exc:
                last_error = exc
                log.warning("model_json_invalid", extra={"role": role, "attempt": attempt + 1, "error": str(exc)[:250]})
                if attempt + 1 < attempts:
                    user = ("Repair the previous response. Return only valid JSON that matches the schema. "
                            f"Validation error: {str(exc)[:500]}\nOriginal task: {prompt}")
            except InterruptedError:
                raise
        raise ValueError(f"Model failed to produce schema-valid JSON after {attempts} attempt(s): {last_error}") from last_error

    def chat_text(self, prompt: str, *, role: str = "main", cancel_event=None) -> str:
        if not self.available():
            raise ModelUnavailable("No configured local inference server is listening")
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("generation preempted by a live query")
        model_id = self.models.get(role, self.models.get("main", {})).get("served_name", self.models.get(role, self.models.get("main", {})).get("hf_id", "local-model"))
        if self.provider == "ollama":
            result = self._post(self.chat_url.removesuffix("/v1") + "/api/chat", {
                "model": model_id, "messages": [{"role": "user", "content": prompt}], "stream": False,
                "options": {"temperature": self.runtime.get("temperature", 0), "num_predict": self.runtime.get("max_tokens", 900)},
            }, self.timeout)
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("generation preempted by a live query")
            return result.get("message", {}).get("content", "")
        result = self._post(self.chat_url + "/chat/completions", {
            "model": model_id, "messages": [{"role": "user", "content": prompt}],
            "temperature": self.runtime.get("temperature", 0), "max_tokens": self.runtime.get("max_tokens", 900),
        }, self.timeout)
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("generation preempted by a live query")
        return str(result["choices"][0]["message"]["content"])

    def embed(self, text: str, *, purpose: str = "document") -> list[float]:
        if not self.embedding_available():
            raise ModelUnavailable("No configured local inference server is listening")
        model_id = self.models.get("embeddings", {}).get("served_name", self.models.get("embeddings", {}).get("hf_id", "local-embedding"))
        url = self.embedding_url
        prefix_key = "embedding_query_prefix" if purpose == "query" else "embedding_document_prefix"
        embedded_text = str(self.runtime.get(prefix_key, "query: " if purpose == "query" else "document: ")) + text
        if self.provider == "ollama":
            result = self._post(url.removesuffix("/v1") + "/api/embed", {"model": model_id, "input": embedded_text}, self.timeout)
            rows = result.get("embeddings", [])
            if not rows:
                raise ModelUnavailable("Local embedding endpoint returned no vector")
            return [float(x) for x in rows[0]]
        result = self._post(url + "/embeddings", {"model": model_id, "input": embedded_text}, self.timeout)
        return [float(x) for x in result["data"][0]["embedding"]]

    def unload(self, role: str = "night_linker") -> None:
        if not self.enabled or self.provider != "ollama":
            return
        model_id = self.models.get(role, {}).get("served_name", self.models.get(role, {}).get("hf_id"))
        if model_id:
            self._post(self.chat_url.removesuffix("/v1") + "/api/generate", {"model": model_id, "keep_alive": 0}, self.timeout)

    @staticmethod
    def _strip_fence(text: str) -> str:
        s = text.strip()
        if s.startswith("```"):
            s = s.split("\n", 1)[-1]
            if s.endswith("```"):
                s = s[:-3]
        return s.strip()


def load_config(path: str | Path) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f) or {}
    return config
