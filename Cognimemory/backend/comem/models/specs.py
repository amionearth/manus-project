"""Static catalogue of the Liquid AI models used by Cognimemory.

Every entry here was checked against the Hugging Face Hub before being added
(`scripts/model_audit.py` prints the live availability/licence table).  The
licence string is stored verbatim from the model card; "other" means Liquid's
custom licence, which must be shown to the user before downloading.

Nothing is downloaded by importing this module.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Role = Literal[
    "main", "vision_small", "vision_large", "vision_extract", "embedding",
    "transcript", "pii", "optional_consolidation", "optional_alt_main",
    "optional_router", "optional_audio",
]


@dataclass(frozen=True)
class ModelSpec:
    key: str
    hf_id: str
    role: Role
    responsibility: str
    runtime: str = "transformers"          # transformers | llama_cpp
    quant: str = "auto"                    # bf16/fp16 for transformers, Q4_K_M etc. for GGUF
    approximate_mb: int = 0                # published size of the files we install
    required: bool = True
    notes: str = ""
    files: tuple[str, ...] = ()            # empty = whole repo snapshot
    architecture: str = "causal"           # causal | image_text | embedding | token_classification
    licence: str = "other"
    licence_url: str = ""
    chat_template: bool = True
    max_context: int = 32768

    @property
    def display_name(self) -> str:
        return self.hf_id.split("/")[-1]


REQUIRED_MODELS: tuple[ModelSpec, ...] = (
    ModelSpec(
        key="brain",
        hf_id="LiquidAI/LFM2.5-1.2B-Instruct",
        role="main",
        responsibility="Main AI brain: intent, memory questions, task extraction, routing, short answers",
        approximate_mb=2400,
        max_context=32768,
    ),
    ModelSpec(
        key="vision_small",
        hf_id="LiquidAI/LFM2.5-VL-450M",
        role="vision_small",
        responsibility="Background photo captions, object descriptions, visual event metadata",
        architecture="image_text",
        approximate_mb=1000,
        max_context=32768,
    ),
    ModelSpec(
        key="vision_large",
        hf_id="LiquidAI/LFM2.5-VL-1.6B",
        role="vision_large",
        responsibility="Live 'what is this?' image understanding for the patient",
        architecture="image_text",
        approximate_mb=3300,
        max_context=32768,
    ),
    ModelSpec(
        key="vision_extract",
        hf_id="LiquidAI/LFM2.5-VL-1.6B-Extract",
        role="vision_extract",
        responsibility="Extract text from labels, bills and packaging",
        architecture="image_text",
        approximate_mb=3300,
        notes="Not publicly listed on the Hub under this exact name as of 2026-12-13; "
              "kept disabled until Liquid publishes it.",
    ),
    ModelSpec(
        key="embedding",
        hf_id="LiquidAI/LFM2.5-Embedding-350M",
        role="embedding",
        responsibility="Semantic embeddings for memories, transcripts and event descriptions",
        architecture="embedding",
        approximate_mb=720,
        chat_template=False,
        max_context=8192,
    ),
    ModelSpec(
        key="transcript",
        hf_id="LiquidAI/LFM2-2.6B-Transcript",
        role="transcript",
        responsibility="Summarise long conversations into concise event summaries",
        approximate_mb=5200,
        max_context=32768,
    ),
    ModelSpec(
        key="pii",
        hf_id="LiquidAI/LFM2.5-Encoder-350M-PII-Detector",
        role="pii",
        responsibility="Detect personal information before family summaries and exports",
        architecture="token_classification",
        approximate_mb=720,
        chat_template=False,
        max_context=8192,
    ),
)

OPTIONAL_MODELS: tuple[ModelSpec, ...] = (
    ModelSpec(
        key="consolidation",
        hf_id="LiquidAI/LFM2.5-8B-A1B",
        role="optional_consolidation",
        responsibility="Idle-time memory consolidation and daily review (hardware permitting)",
        required=False,
        approximate_mb=16900,
        notes="~17 GB at bf16; only loaded on machines that can hold it, never at startup.",
    ),
    ModelSpec(
        key="alt_brain",
        hf_id="LiquidAI/LFM3-1.7B",
        role="optional_alt_main",
        responsibility="Alternative main brain to benchmark against LFM2.5-1.2B-Instruct",
        required=False,
        approximate_mb=3400,
    ),
    ModelSpec(
        key="router",
        hf_id="LiquidAI/d1-omni-600M",
        role="optional_router",
        responsibility="Lightweight decision/classification routing",
        required=False,
        approximate_mb=1200,
    ),
    ModelSpec(
        key="audio",
        hf_id="LiquidAI/LFM3-Audio-2B",
        role="optional_audio",
        responsibility="End-to-end audio candidate, benchmarked against the STT/TTS pipeline",
        required=False,
        approximate_mb=4000,
    ),
)

EXCLUDED_MODELS: tuple[str, ...] = (
    "LiquidAI/LFM2.5-24B-A2B (excluded: too large for target hardware)",
    "LiquidAI/LFM2.5-ColBERT-350M (excluded: no defined task)",
    "LiquidAI/LFM2.5-1.2B-JP and other Japanese-specific models",
    "Math, longevity and deprecated models",
)

ALL_MODELS: tuple[ModelSpec, ...] = REQUIRED_MODELS + OPTIONAL_MODELS


def by_key(key: str) -> ModelSpec:
    for spec in ALL_MODELS:
        if spec.key == key:
            return spec
    raise KeyError(key)


def by_role(role: Role) -> ModelSpec:
    for spec in ALL_MODELS:
        if spec.role == role:
            return spec
    raise KeyError(role)
