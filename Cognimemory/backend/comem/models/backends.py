"""Local inference backends for Liquid AI models.

Only real runtimes are used: transformers (installed here) or llama.cpp when
available.  There is no fallback to fabricated outputs - if a model cannot
load, the error is raised and reported by the Model Manager.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any

from .specs import ModelSpec

log = logging.getLogger(__name__)


class BackendError(RuntimeError):
    pass


class CancelledError(RuntimeError):
    pass


@dataclass
class InferenceResult:
    text: str = ""
    data: Any = None
    prompt_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0
    error: str | None = None


def _torch_dtype():
    import torch

    # bfloat16 halves the memory footprint; on CPU it is emulated on older
    # chips (slower) but this machine only has a few GB of free RAM, so the
    # smaller footprint is the difference between running and swapping.
    if torch.cuda.is_available():
        return torch.bfloat16
    return torch.bfloat16


class TransformersBackend:
    """Loads one Hugging Face model and serves its role."""

    def __init__(self, spec: ModelSpec, path: str, device: str = "cpu"):
        self.spec = spec
        self.path = path
        self.device = device
        self.model = None
        self.tokenizer = None
        self.processor = None
        self.load_seconds = 0.0
        self._lock = threading.Lock()

    # -- load / unload ---------------------------------------------------
    def load(self) -> None:
        import torch

        torch.set_num_threads(max(1, min(4, (torch.get_num_threads() or 4))))
        started = time.time()
        arch = self.spec.architecture
        common = {"local_files_only": True, "trust_remote_code": True}
        try:
            from transformers import AutoTokenizer

            self.tokenizer = AutoTokenizer.from_pretrained(self.path, **common)
            if arch == "causal":
                from transformers import AutoModelForCausalLM

                self.model = AutoModelForCausalLM.from_pretrained(
                    self.path, dtype=_torch_dtype(), **common).to(self.device).eval()
            elif arch == "image_text":
                from transformers import AutoModelForImageTextToText, AutoProcessor

                self.processor = AutoProcessor.from_pretrained(self.path, **common)
                self.model = AutoModelForImageTextToText.from_pretrained(
                    self.path, dtype=_torch_dtype(), **common).to(self.device).eval()
            elif arch == "embedding":
                # Liquid publishes this model for sentence-transformers; the
                # custom bidirectional code is not compatible with a plain
                # AutoModel call under transformers 5.x.
                from sentence_transformers import SentenceTransformer
                from transformers.models import lfm2 as _lfm2_module

                # Importing the remote code calls _install_patches(), which
                # replaces LFM2's causal mask and short-conv forward globally.
                # Save the originals and restore them immediately so the brain
                # and VL models keep working; embedding re-applies the patches
                # only for the duration of encode().
                self._lfm2_module = _lfm2_module
                self._lfm2_original = (
                    _lfm2_module.modeling_lfm2.create_causal_mask,
                    _lfm2_module.modeling_lfm2.Lfm2ShortConv.forward,
                    getattr(_lfm2_module.modeling_lfm2.Lfm2ShortConv, "slow_forward", None),
                )
                self.st_model = SentenceTransformer(self.path, trust_remote_code=True,
                                                    local_files_only=True, device=self.device)
                self._restore_lfm2()
                self.model = self.st_model
                # Compatibility shim for Liquid's bidirectional remote code,
                # which was written for transformers 4.x. It is installed only
                # around encode() (see _encode_with_shim): a permanent global
                # patch would drop `cache` for the causal brain and the VL
                # model as well and break their generation.
            elif arch == "token_classification":
                from transformers import AutoModelForTokenClassification
                from transformers.models import lfm2 as _lfm2_module

                # The PII remote code also installs bidirectional LFM2 patches
                # at import time; keep them out of the causal brain.
                self._lfm2_module = _lfm2_module
                self._lfm2_original = (
                    _lfm2_module.modeling_lfm2.create_causal_mask,
                    _lfm2_module.modeling_lfm2.Lfm2ShortConv.forward,
                    getattr(_lfm2_module.modeling_lfm2.Lfm2ShortConv, "slow_forward", None),
                )
                self.model = AutoModelForTokenClassification.from_pretrained(
                    self.path, dtype=_torch_dtype(), **common).to(self.device).eval()
                self._restore_lfm2()
                self._pii_remote = __import__(type(self.model).__module__,
                                              fromlist=["_install_patches"])
            else:
                raise BackendError(f"unsupported architecture {arch}")
        except Exception as exc:
            self.model = None
            raise BackendError(f"load failed for {self.spec.hf_id}: {exc}") from exc
        self.load_seconds = round(time.time() - started, 2)
        log.info("loaded %s in %.1fs on %s", self.spec.hf_id, self.load_seconds, self.device)

    def unload(self) -> None:
        self.model = None
        self.st_model = None
        self.tokenizer = None
        self.processor = None
        try:
            import gc

            import torch

            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

    # -- inference -------------------------------------------------------
    def _chat_prompt(self, messages: list[dict]) -> str:
        tok = self.tokenizer
        if getattr(tok, "chat_template", None):
            return tok.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        text = ""
        for m in messages:
            text += f"<|{m['role']}|>\n{m['content']}\n"
        return text + "<|assistant|>\n"

    def _generate(self, prompt: str, max_new_tokens: int, cancel: threading.Event | None,
                  temperature: float = 0.0) -> InferenceResult:
        import torch
        from transformers import StoppingCriteria, StoppingCriteriaList

        started = time.time()
        inputs = self.tokenizer(prompt, return_tensors="pt").to(self.device)

        class _Stop(StoppingCriteria):
            def __call__(self, input_ids, scores, **kwargs):
                return bool(cancel and cancel.is_set())

        kwargs = dict(max_new_tokens=max_new_tokens, do_sample=temperature > 0,
                      temperature=max(temperature, 0.01),
                      stopping_criteria=StoppingCriteriaList([_Stop()]),
                      pad_token_id=self.tokenizer.eos_token_id or 0)
        with torch.inference_mode():
            out = self.model.generate(**inputs, **kwargs)
        if cancel and cancel.is_set():
            raise CancelledError("inference cancelled")
        new_ids = out[0][inputs["input_ids"].shape[-1]:]
        text = self.tokenizer.decode(new_ids, skip_special_tokens=True).strip()
        secs = time.time() - started
        return InferenceResult(text=text, prompt_tokens=int(inputs["input_ids"].shape[-1]),
                               output_tokens=int(new_ids.shape[-1]), seconds=round(secs, 2))

    def chat(self, messages: list[dict], max_new_tokens: int = 256,
             cancel: threading.Event | None = None, temperature: float = 0.0) -> InferenceResult:
        with self._lock:
            return self._generate(self._chat_prompt(messages), max_new_tokens, cancel, temperature)

    def vision(self, image, question: str, max_new_tokens: int = 200,
               cancel: threading.Event | None = None) -> InferenceResult:
        import torch

        started = time.time()
        with self._lock:
            messages = [{"role": "user", "content": [
                {"type": "image", "image": image},
                {"type": "text", "text": question}]}]
            prompt = self.processor.apply_chat_template(
                messages, tokenize=False, add_generation_prompt=True)
            inputs = self.processor(text=[prompt], images=[image],
                                    return_tensors="pt").to(self.device)
            with torch.inference_mode():
                out = self.model.generate(**inputs, max_new_tokens=max_new_tokens,
                                          do_sample=False,
                                          pad_token_id=self.tokenizer.eos_token_id or 0)
            new_ids = out[0][inputs["input_ids"].shape[-1]:]
            text = self.processor.tokenizer.decode(new_ids, skip_special_tokens=True).strip()
            return InferenceResult(text=text, prompt_tokens=int(inputs["input_ids"].shape[-1]),
                                   output_tokens=int(new_ids.shape[-1]),
                                   seconds=round(time.time() - started, 2))

    def embed(self, texts: list[str], cancel: threading.Event | None = None) -> InferenceResult:
        started = time.time()
        with self._lock:
            if getattr(self, "st_model", None) is not None:
                vecs = self._encode_with_shim(texts)
                return InferenceResult(data=[list(map(float, v)) for v in vecs],
                                       seconds=round(time.time() - started, 2))
            raise BackendError("embedding model was not loaded")

    def _restore_lfm2(self) -> None:
        mod = self._lfm2_module.modeling_lfm2
        mod.create_causal_mask, mod.Lfm2ShortConv.forward, slow = self._lfm2_original
        if slow is None:
            if "slow_forward" in mod.Lfm2ShortConv.__dict__:
                del mod.Lfm2ShortConv.slow_forward
        else:
            mod.Lfm2ShortConv.slow_forward = slow

    def _encode_with_shim(self, texts: list[str]):
        # Re-apply Liquid's bidirectional patches (their own _install_patches),
        # plus the transformers-5 `cache` compatibility wrapper, and restore
        # the causal definitions afterwards.
        remote = None
        try:
            remote = __import__(type(self.st_model[0].auto_model).__module__,
                                fromlist=["_install_patches"])
            remote._PATCHED = False
            remote._install_patches()
        except Exception:
            log.warning("could not apply bidirectional patches", exc_info=True)
        slow = getattr(self._lfm2_module.modeling_lfm2.Lfm2ShortConv, "slow_forward", None)

        def _slow_forward(module, *args, **kwargs):
            kwargs.pop("cache", None)
            return slow(module, *args, **kwargs)

        if slow is not None:
            self._lfm2_module.modeling_lfm2.Lfm2ShortConv.slow_forward = _slow_forward
        # Liquid's _shortconv_forward calls the module-level function directly,
        # so wrap that too (transformers 5 passes a `cache` kwarg).
        orig_nc = getattr(remote, "_noncausal_shortconv_forward", None)
        if orig_nc is not None:
            def _nc_forward(module, *args, **kwargs):
                kwargs.pop("cache", None)
                return orig_nc(module, *args, **kwargs)
            remote._noncausal_shortconv_forward = _nc_forward
        try:
            return self.st_model.encode(texts, normalize_embeddings=True,
                                        batch_size=4, show_progress_bar=False)
        finally:
            if orig_nc is not None:
                remote._noncausal_shortconv_forward = orig_nc
            self._restore_lfm2()

    def token_classify(self, text: str) -> InferenceResult:
        started = time.time()
        with self._lock:
            # The model card ships pii_hybrid_decode.py; its predict() applies
            # the hybrid decode required by this encoder.
            import importlib.util
            import sys

            helper = self.path.rstrip("\\/") + "/pii_hybrid_decode.py"
            if helper not in sys.path:
                sys.path.insert(0, self.path)
            spec = importlib.util.spec_from_file_location("pii_hybrid_decode", helper)
            hd = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(hd)
            remote = getattr(self, "_pii_remote", None)
            if remote is not None:
                remote._PATCHED = False
                remote._install_patches()
            try:
                spans = hd.predict(text, self.tokenizer, self.model)
            finally:
                if remote is not None:
                    self._restore_lfm2()
            entities = [{"label": s.get("type", "pii"), "text": s.get("text", ""),
                         "start": s.get("start"), "end": s.get("end"), "score": None}
                        for s in spans]
            return InferenceResult(data=entities, seconds=round(time.time() - started, 2))


class LlamaCppBackend:
    """GGUF backend used when llama-cpp-python is installed."""

    def __init__(self, spec: ModelSpec, path: str, device: str = "cpu"):
        self.spec = spec
        self.path = path
        self.device = device
        self.llm = None
        self.load_seconds = 0.0

    def load(self) -> None:
        try:
            from llama_cpp import Llama
        except Exception as exc:
            raise BackendError("llama-cpp-python is not installed") from exc
        started = time.time()
        self.llm = Llama(model_path=self.path, n_ctx=min(self.spec.max_context, 8192),
                         n_threads=4, verbose=False)
        self.load_seconds = round(time.time() - started, 2)

    def unload(self) -> None:
        self.llm = None

    def chat(self, messages: list[dict], max_new_tokens: int = 256,
             cancel: threading.Event | None = None, temperature: float = 0.0) -> InferenceResult:
        if not self.llm:
            raise BackendError("model not loaded")
        started = time.time()
        out = self.llm.create_chat_completion(messages=messages, max_tokens=max_new_tokens,
                                              temperature=temperature)
        text = out["choices"][0]["message"]["content"]
        usage = out.get("usage", {})
        return InferenceResult(text=text, prompt_tokens=usage.get("prompt_tokens", 0),
                               output_tokens=usage.get("completion_tokens", 0),
                               seconds=round(time.time() - started, 2))
