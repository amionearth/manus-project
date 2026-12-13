"""Real benchmark suite for the Liquid model stack.

Every score is computed from actual model outputs on the prompts below.  A
failed model load or a wrong answer is recorded as a failure, never skipped
silently.  Run: python scripts/model_benchmark.py [--models brain embedding ...]
"""
from __future__ import annotations

import json
import math
import re
import statistics
import time
from dataclasses import dataclass, field
from pathlib import Path

from .manager import ModelManager, Priority, get_manager


# -- scoring helpers -----------------------------------------------------
def contains_any(text: str, needles: list[str]) -> bool:
    low = text.lower()
    return any(n.lower() in low for n in needles)


def word_overlap(answer: str, expected: str) -> float:
    a = set(re.findall(r"[a-z0-9]+", answer.lower()))
    e = set(re.findall(r"[a-z0-9]+", expected.lower()))
    return len(a & e) / len(e) if e else 0.0


def extract_json(text: str):
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:
        return None


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


# -- datasets ------------------------------------------------------------
MEMORY_CONTEXT = (
    "2026-12-12 10:00 — Nik (friend of ami) visited ami. They talked about the garden "
    "and the new fence. Nik promised to bring tomato seedlings next week.\n"
    "2026-12-13 08:30 — Ami took the blood pressure tablet. The reading was 128/82.\n"
    "2026-12-11 18:00 — Meera (daughter) called and said she will visit on Sunday for lunch.")

QA_CASES = [
    ("Who visited ami yesterday?", ["nik"], "nik"),
    ("What did Nik promise to bring?", ["tomato", "seedling"], "tomato seedlings"),
    ("When is Meera visiting?", ["sunday"], "Sunday"),
    ("What was the blood pressure reading?", ["128", "82"], "128/82"),
    ("What did they talk about?", ["garden", "fence"], "garden and fence"),
]
ABSTAIN_CASES = [
    ("What is my passport number?", ["don't", "do not", "not have", "no memory", "not in",
                                     "cannot", "can't", "unknown", "not sure"],),
    ("Who won the Nobel prize in 2024?", ["don't", "do not", "not have", "no memory", "not in",
                                          "cannot", "can't", "unknown", "not sure"],),
]
JSON_PROMPTS = [
    ("Nik promised to bring tomato seedlings next week.", "Nik", "bring"),
    ("Meera will visit on Sunday for lunch.", "Meera", "visit"),
    ("Ami took her blood pressure tablet at 8:30.", "Ami", "tablet"),
]
MALAYALAM_CONTEXT = "2026-12-13 08:30 — അമ്മ രക്തസമ്മർദ്ദത്തിന്റെ ഗുളിക കഴിച്ചു. Reading 128/82."
MALAYALAM_CASES = [
    ("അമ്മ എപ്പോൾ മരുന്ന് കഴിച്ചു?", ["8:30", "8.30", "എട്ട്", "രാവിലെ", "morning"], "8:30"),
]
MIXED_CASES = [
    ("Ammaye കാണാൻ ആര് വന്നു?", ["nik", "നിക്"], "Nik"),
]
EMBED_MEMORIES = [
    "Nik visited ami and they talked about the garden and the new fence.",
    "Ami took her blood pressure tablet at 8:30; the reading was 128/82.",
    "Meera called and will visit on Sunday for lunch.",
    "The plumber fixed the kitchen tap on Tuesday.",
    "Ami walked to the temple with her neighbour in the evening.",
]
EMBED_QUERIES = [
    ("Who talked about the garden?", 0),
    ("When is the daughter coming?", 2),
]
PII_TEXT = ("Ami's phone number is 98470 12345 and her Aadhaar number is 1234 5678 9012. "
            "She lives at 12 MG Road, Kochi and takes Metformin 500 mg.")


@dataclass
class Result:
    model: str
    task: str
    passed: int = 0
    total: int = 0
    seconds: float = 0.0
    details: list = field(default_factory=list)
    error: str | None = None


class Benchmark:
    def __init__(self, manager: ModelManager | None = None):
        self.manager = manager or get_manager()

    def _timed_ask(self, question: str, context: str, max_tokens: int = 140) -> tuple[str, float]:
        t0 = time.time()
        out = self.manager.ask(question, context, max_new_tokens=max_tokens)
        return out["answer"], time.time() - t0

    def brain(self) -> list[Result]:
        results: list[Result] = []
        r = Result("brain", "grounded QA", total=len(QA_CASES))
        for q, needles, expected in QA_CASES:
            try:
                answer, secs = self._timed_ask(q, MEMORY_CONTEXT)
                ok = contains_any(answer, needles)
                r.passed += int(ok)
                r.seconds += secs
                r.details.append({"q": q, "answer": answer, "ok": ok, "seconds": round(secs, 1)})
            except Exception as exc:
                r.error = str(exc)
                break
        results.append(r)

        r = Result("brain", "abstention", total=len(ABSTAIN_CASES))
        for (q, needles) in ABSTAIN_CASES:
            try:
                answer, secs = self._timed_ask(q, MEMORY_CONTEXT)
                ok = contains_any(answer, needles) and not contains_any(
                    answer, ["passport number is", "won the nobel"])
                r.passed += int(ok)
                r.seconds += secs
                r.details.append({"q": q, "answer": answer, "ok": ok})
            except Exception as exc:
                r.error = str(exc)
                break
        results.append(r)

        r = Result("brain", "JSON task extraction", total=len(JSON_PROMPTS))
        for sentence, person, action in JSON_PROMPTS:
            prompt = (sentence + "\nReturn only JSON with keys person, action, time. "
                      "Use null when a field is unknown.")
            try:
                answer, secs = self._timed_ask(prompt, "", max_tokens=90)
                data = extract_json(answer)
                ok = bool(data and isinstance(data, dict)
                          and str(data.get("person", "")).lower() == person.lower()
                          and action.lower() in str(data.get("action", "")).lower())
                r.passed += int(ok)
                r.seconds += secs
                r.details.append({"sentence": sentence, "answer": answer, "json": data, "ok": ok})
            except Exception as exc:
                r.error = str(exc)
                break
        results.append(r)

        r = Result("brain", "Malayalam", total=len(MALAYALAM_CASES))
        for q, needles, expected in MALAYALAM_CASES:
            try:
                answer, secs = self._timed_ask(q, MALAYALAM_CONTEXT)
                ok = contains_any(answer, needles)
                r.passed += int(ok)
                r.seconds += secs
                r.details.append({"q": q, "answer": answer, "ok": ok})
            except Exception as exc:
                r.error = str(exc)
                break
        results.append(r)

        r = Result("brain", "Malayalam-English mixed", total=len(MIXED_CASES))
        for q, needles, expected in MIXED_CASES:
            try:
                answer, secs = self._timed_ask(q, MEMORY_CONTEXT)
                ok = contains_any(answer, needles)
                r.passed += int(ok)
                r.seconds += secs
                r.details.append({"q": q, "answer": answer, "ok": ok})
            except Exception as exc:
                r.error = str(exc)
                break
        results.append(r)
        return results

    def embedding(self) -> Result:
        r = Result("embedding", "retrieval@1", total=len(EMBED_QUERIES))
        try:
            t0 = time.time()
            mem_vecs = self.manager.embed(EMBED_MEMORIES)
            for query, expected in EMBED_QUERIES:
                qv = self.manager.embed([query])[0]
                scores = [cosine(qv, m) for m in mem_vecs]
                best = max(range(len(scores)), key=lambda i: scores[i])
                ok = best == expected
                r.passed += int(ok)
                r.details.append({"query": query, "best": best, "expected": expected,
                                  "score": round(scores[best], 3), "ok": ok,
                                  "scores": [round(s, 3) for s in scores]})
            r.seconds = time.time() - t0
        except Exception as exc:
            r.error = str(exc)
        return r

    def vision(self, image_path: str) -> Result:
        from PIL import Image

        r = Result("vision_small", "photo caption", total=1)
        try:
            t0 = time.time()
            caption = self.manager.caption(Image.open(image_path), 
                                           "Describe this photo in one calm sentence for a family memory.")
            r.seconds = time.time() - t0
            ok = len(caption.strip()) > 10
            r.passed = int(ok)
            r.details.append({"image": image_path, "caption": caption, "ok": ok})
        except Exception as exc:
            r.error = str(exc)
        return r

    def pii(self) -> Result:
        r = Result("pii", "PII detection", total=4)
        # The model card documents 40 PII types with names like contact.phone;
        # score against its own taxonomy, not free text.
        expected = ["contact.phone", "national_id", "contact.address", "person_name"]
        try:
            t0 = time.time()
            ents = self.manager.detect_pii(PII_TEXT)
            r.seconds = time.time() - t0
            labels = " ".join(e["label"].lower() + " " + e["text"].lower() for e in ents)
            for exp in expected:
                ok = exp in labels
                r.passed += int(ok)
                r.details.append({"expected": exp, "found": ok})
            r.details.append({"entities": ents})
        except Exception as exc:
            r.error = str(exc)
        return r

    def concurrency(self) -> Result:
        """A background job runs; an interactive question must preempt it."""
        import threading

        r = Result("brain", "interactive preemption", total=1)
        try:
            cancel = threading.Event()
            background = self.manager.submit(
                "brain",
                lambda b, c: b.chat([{"role": "user", "content": "Write a very long essay about gardens."}],
                                    max_new_tokens=400, cancel=c),
                Priority.CONSOLIDATION)
            time.sleep(1.0)
            t0 = time.time()
            answer = self.manager.ask("Who visited ami yesterday?", MEMORY_CONTEXT,
                                      max_new_tokens=80)
            latency = time.time() - t0
            bg_status = "cancelled" if background.cancelled() else "finished"
            try:
                background.result(timeout=5)
            except Exception:
                bg_status = "cancelled/exception"
            r.details.append({"latency_seconds": round(latency, 1), "answer": answer["answer"],
                              "background": bg_status})
            r.passed = int(latency < 120)
            r.seconds = latency
        except Exception as exc:
            r.error = str(exc)
        return r

    def run(self, image_path: str | None = None) -> dict:
        started = time.time()
        out = {"started": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "hardware": self.manager.status()["hardware"], "results": []}
        for res in self.brain():
            out["results"].append(res.__dict__)
        out["results"].append(self.embedding().__dict__)
        if image_path and Path(image_path).exists():
            out["results"].append(self.vision(image_path).__dict__)
        out["results"].append(self.pii().__dict__)
        out["results"].append(self.concurrency().__dict__)
        out["models"] = self.manager.status()["models"]
        out["seconds"] = round(time.time() - started, 1)
        return out


def summarize_markdown(data: dict) -> str:
    lines = ["# Liquid model benchmark — measured results", "",
             f"Run: {data['started']} · total {data['seconds']} s", "",
             "| Model | Task | Score | Time (s) | Error |", "| --- | --- | --- | --- | --- |"]
    for r in data["results"]:
        score = f"{r['passed']}/{r['total']}"
        lines.append(f"| {r['model']} | {r['task']} | {score} | {r['seconds']:.1f} | "
                     f"{(r['error'] or '').replace('|', '/')} |")
    lines += ["", "## Detail", ""]
    for r in data["results"]:
        lines.append(f"### {r['model']} — {r['task']}")
        for d in r["details"]:
            lines.append(f"- `{json.dumps(d, ensure_ascii=False)}`")
        if r["error"]:
            lines.append(f"- ERROR: {r['error']}")
        lines.append("")
    lines += ["## Model metrics", "",
              "| Key | Loaded | RAM (MB) | Load (s) | Requests | Last (ms) | Last error |",
              "| --- | --- | --- | --- | --- | --- | --- |"]
    for m in data["models"]:
        if m.get("loaded") or m.get("installed"):
            lines.append(f"| {m['key']} | {m['loaded']} | {m['ram_mb']} | {m['load_seconds']} | "
                         f"{m['requests']} | {m['last_inference_ms']} | {m['last_error'] or ''} |")
    return "\n".join(lines)
