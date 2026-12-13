"""voice_labeler: label every sentence of an audio file with WHO said it.

Public API
----------
    lab = VoiceLabeler()                      # reads config.yaml
    lab.enroll("ami", "self", "clip.wav")
    result = lab.process_audio("visit.wav", captured_at="2026-12-12T18:30:00")
    lab.rename_person("p_unknown_voice_1", "nik", "friend of ami")
    lab.delete_person(person_id)
    lab.list_people()
    lab.calibrate()

Every heavy model is loaded once and reused. `process_audio` checks an optional
`cancel_event` (threading.Event) between stages and raises `CancelledError`
without leaving half-written state behind.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from . import audio as audio_mod
from .config import Config
from .db import VoiceStore, normalize
from .embeddings import SpeakerEmbedder
from .matcher import Matcher, display_label
from .models import ModelManager
from .stt import transcribe
from .utterances import build_utterances, turns_from_annotation

log = logging.getLogger("voice_labeler")

VERSION = "0.1"
MODULE = "voice_labeler"


class CancelledError(RuntimeError):
    """Raised when a caller cancels processing between stages."""


class StageError(RuntimeError):
    """Raised when one pipeline stage fails; names the stage."""

    def __init__(self, stage: str, cause: Exception):
        super().__init__(f"stage '{stage}' failed: {cause!r}")
        self.stage = stage
        self.cause = cause


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _setup_logging(cfg: Config) -> None:
    level = getattr(logging, str(cfg.get("logging.level", "INFO")).upper(), logging.INFO)
    root = logging.getLogger("voice_labeler")
    if root.handlers:
        root.setLevel(level)
        return
    root.setLevel(level)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S")
    stream = logging.StreamHandler()
    stream.setFormatter(fmt)
    root.addHandler(stream)
    log_file = cfg.get("logging.file")
    if log_file:
        try:
            fh = logging.FileHandler(cfg.path("logging.file"), encoding="utf-8")
            fh.setFormatter(fmt)
            root.addHandler(fh)
        except OSError as exc:
            root.warning("cannot open log file: %s", exc)


class VoiceLabeler:
    def __init__(self, config_path: str | Path | None = None):
        self.cfg = Config.load(config_path)
        _setup_logging(self.cfg)
        self.store = VoiceStore(self.cfg.path("storage.db_path"))
        self.models = ModelManager.get(self.cfg)
        self.embedder = SpeakerEmbedder(self.cfg, self.models)
        self.matcher = Matcher(self.cfg, self.store)
        self.last_json_path: Path | None = None
        log.info("voice_labeler %s ready (db=%s)", VERSION, self.store.db_path)

    # ------------------------------------------------------------------ helpers
    def preload(self) -> dict[str, float]:
        """Load all models up front (so the first real call is not slow)."""
        return self.models.preload()

    @staticmethod
    def _check_cancel(cancel_event: threading.Event | None, stage: str) -> None:
        if cancel_event is not None and cancel_event.is_set():
            log.warning("cancelled before stage '%s'", stage)
            raise CancelledError(f"cancelled before stage '{stage}'")

    @staticmethod
    def _audio_dict(audio: np.ndarray, sr: int) -> dict[str, Any]:
        import torch

        return {"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": sr}

    def _crop_to_speech(self, audio: np.ndarray, sr: int, segments: list[dict]) -> np.ndarray:
        if not segments:
            return audio
        pieces = [audio[int(s["start"] * sr): int(s["end"] * sr)] for s in segments]
        return np.concatenate(pieces) if pieces else audio

    # ------------------------------------------------------------------- enroll
    def enroll(self, name: str, relation: str, audio_path: str | Path) -> dict:
        name = (name or "").strip()
        relation = (relation or "").strip() or ("self" if name.lower() == "ami" else "")
        if not name:
            raise ValueError("name is required")
        path = Path(audio_path)
        t0 = time.perf_counter()
        audio, sr = audio_mod.load_audio(path)
        duration = len(audio) / sr
        vad_cfg = self.cfg.data["vad"]
        speech = audio_mod.detect_speech(audio, sr, vad_cfg)
        speech_s = audio_mod.total_speech_s(speech)
        log.info("enroll: %.1fs audio, %.1fs speech detected", duration, speech_s)
        if speech_s < 2.0:
            raise ValueError(
                f"only {speech_s:.1f}s of speech in {path.name}; record a clean 20-30s clip"
            )
        if speech_s < 10.0:
            log.warning("enroll: only %.1fs of speech (20-30s recommended)", speech_s)

        clean = self._crop_to_speech(audio, sr, speech)
        embedding = self.embedder.embed_whole(self._audio_dict(clean, sr))

        person = self.store.find_person_by_name(name)
        if person:
            person_id = person["person_id"]
            self.store.rename_person(person_id, name, relation)
            log.info("enroll: adding voiceprint to existing person %s", person_id)
        else:
            person_id = self.store.add_person(name=name, relation=relation, kind="known")
            log.info("enroll: new person %s", person_id)
        self.store.add_voiceprint(person_id, embedding, source=str(path), quality=speech_s)

        elapsed = time.perf_counter() - t0
        log.info("enroll: done in %.1fs", elapsed)
        return {
            "person_id": person_id,
            "name": name,
            "relation": relation,
            "display_label": display_label(name, relation),
            "speech_s": round(speech_s, 2),
            "n_voiceprints": self.store.count_voiceprints(person_id),
            "embedding_model": self.models.embedding_model_name,
            "enroll_s": round(elapsed, 2),
        }

    # ------------------------------------------------------------------ process
    def process_audio(
        self,
        audio_path: str | Path,
        captured_at: str | None = None,
        cancel_event: threading.Event | None = None,
        output_path: str | Path | None = None,
    ) -> dict:
        path = Path(audio_path)
        if not path.exists():
            raise FileNotFoundError(f"audio file not found: {path}")
        t_start = time.perf_counter()
        errors: list[dict] = []
        timings = {"vad_s": 0.0, "diarization_s": 0.0, "stt_s": 0.0, "matching_s": 0.0}
        log.info("process: %s", path.name)

        # ---------------------------------------------------------- stage: load
        t0 = time.perf_counter()
        try:
            sha = audio_mod.sha256_file(path)
            audio, sr = audio_mod.load_audio(path)
            duration = len(audio) / sr
        except Exception as exc:  # noqa: BLE001
            raise StageError("load", exc) from exc
        log.info("stage load: %.2fs (duration %.2fs, sha %s...)", time.perf_counter() - t0, duration, sha[:12])

        # ----------------------------------------------------------- stage: VAD
        t0 = time.perf_counter()
        try:
            speech = audio_mod.detect_speech(audio, sr, self.cfg.data["vad"])
            speech_s = audio_mod.total_speech_s(speech)
        except Exception as exc:  # noqa: BLE001
            raise StageError("vad", exc) from exc
        timings["vad_s"] = round(time.perf_counter() - t0, 3)
        log.info("stage vad: %.2fs (speech %.2fs)", timings["vad_s"], speech_s)

        if speech_s < 0.3:
            # Nothing but silence: skip every heavy model.
            log.info("process: no speech found, skipping diarization/stt")
            result = self._empty_result(path, captured_at, duration, sha, timings, t_start)
            self._save(result, path, output_path)
            return result
        self._check_cancel(cancel_event, "diarization")

        # --------------------------------------------------- stage: diarization
        t0 = time.perf_counter()
        try:
            regular, exclusive = self._diarize(audio, sr)
        except Exception as exc:  # noqa: BLE001
            raise StageError("diarization", exc) from exc
        timings["diarization_s"] = round(time.perf_counter() - t0, 3)
        speakers_found = sorted({t[2] for t in regular})
        log.info(
            "stage diarization: %.2fs (%d turns, %d speakers: %s)",
            timings["diarization_s"], len(regular), len(speakers_found), ", ".join(speakers_found),
        )
        self._check_cancel(cancel_event, "stt")

        # ----------------------------------------------------------- stage: STT
        t0 = time.perf_counter()
        stt: dict = {"words": [], "text": "", "language": None}
        try:
            stt = transcribe(self.models.whisper(), audio, self.cfg)
        except Exception as exc:  # noqa: BLE001
            # A transcription failure must not lose the speaker information.
            log.error("stage stt failed: %r", exc)
            errors.append({"stage": "stt", "error": repr(exc)})
        timings["stt_s"] = round(time.perf_counter() - t0, 3)
        log.info("stage stt: %.2fs (%d words)", timings["stt_s"], len(stt["words"]))
        self._check_cancel(cancel_event, "matching")

        # ------------------------------------------- stage: embeddings+matching
        t0 = time.perf_counter()
        try:
            speakers = self._match_speakers(regular, speech, audio, sr)
        except Exception as exc:  # noqa: BLE001
            raise StageError("matching", exc) from exc
        timings["matching_s"] = round(time.perf_counter() - t0, 3)
        log.info("stage matching: %.2fs", timings["matching_s"])
        self._check_cancel(cancel_event, "utterances")

        # ----------------------------------------------------- stage: utterances
        status_by_key = {s["speaker_key"]: s for s in speakers}
        try:
            utterances = build_utterances(stt["words"], exclusive, regular, status_by_key, self.cfg)
        except Exception as exc:  # noqa: BLE001
            log.error("stage utterances failed: %r", exc)
            errors.append({"stage": "utterances", "error": repr(exc)})
            utterances = []

        elapsed = time.perf_counter() - t_start
        result = {
            "module": MODULE,
            "version": VERSION,
            "source": {
                "audio_path": str(path.resolve()),
                "captured_at": captured_at,
                "duration_s": round(duration, 3),
                "sha256": sha,
            },
            "speakers": speakers,
            "utterances": utterances,
            "timings": {
                **timings,
                "realtime_factor": round(elapsed / duration, 3) if duration > 0 else 0.0,
            },
            "errors": errors,
        }
        log.info(
            "process: done in %.2fs (RTF %.2f), %d speakers, %d utterances",
            elapsed, result["timings"]["realtime_factor"], len(speakers), len(utterances),
        )
        self._save(result, path, output_path)
        return result

    def _match_speakers(self, regular, speech, audio, sr) -> list[dict]:
        all_segments = [(t[0], t[1]) for t in regular]
        by_speaker: dict[str, list[tuple[float, float]]] = {}
        for s, e, label in regular:
            by_speaker.setdefault(label, []).append((s, e))

        speakers: list[dict] = []
        for key in sorted(by_speaker, key=lambda k: min(s for s, _ in by_speaker[k])):
            segments = by_speaker[key]
            # only keep speech the VAD agrees with
            speech_s = audio_mod.total_speech_s(
                [{"start": s, "end": e} for s, e in segments if self._vad_agrees(s, e, speech)]
            )
            embedding, used_s = self.embedder.embed_speaker(
                self._audio_dict(audio, sr), segments, all_segments
            )
            match = self.matcher.match(embedding, speech_s if speech_s > 0 else used_s)
            if match["status"] == "identified" and match["person_id"]:
                self.matcher.maybe_adapt(match["person_id"], match["match_score"], embedding)
            speakers.append(
                {
                    "speaker_key": key,
                    "person_id": match["person_id"],
                    "name": match["name"],
                    "relation": match["relation"],
                    "display_label": match["display_label"],
                    "status": match["status"],
                    "match_score": round(float(match["match_score"]), 4),
                    "best_guess": match["best_guess"],
                    "total_speech_s": round(float(speech_s if speech_s > 0 else used_s), 3),
                }
            )
            log.info(
                "speaker %s -> %s [%s] score=%.3f speech=%.1fs",
                key, match["display_label"], match["status"], match["match_score"], speech_s,
            )
        return speakers

    # ------------------------------------------------------------- diarization
    def _diarize(self, audio: np.ndarray, sr: int) -> tuple[list, list]:
        """Run the pipeline, with a correction for under-counted speakers.

        community-1 sometimes merges two people into one cluster on short clips
        (measured here: 1 speaker for a two-person test clip). When that happens
        and the config allows it, the per-turn embeddings are clustered with the
        WeSpeaker model and the pipeline is re-run with the estimated count.
        """
        pipeline = self.models.pipeline()
        audio_dict = self._audio_dict(audio, sr)
        kwargs: dict[str, Any] = {}
        if self.cfg.get("diarization.min_speakers"):
            kwargs["min_speakers"] = int(self.cfg.get("diarization.min_speakers"))
        if self.cfg.get("diarization.max_speakers"):
            kwargs["max_speakers"] = int(self.cfg.get("diarization.max_speakers"))

        output = pipeline(audio_dict, **kwargs)
        regular = turns_from_annotation(output.speaker_diarization)

        if (
            self.cfg.get("diarization.split_single_speaker", True)
            and len({t[2] for t in regular}) == 1
            and "num_speakers" not in kwargs
        ):
            estimate = self._estimate_speaker_count(audio_dict, regular)
            if estimate > 1:
                log.info("diarization found 1 speaker but embeddings suggest %d; re-running", estimate)
                retry = dict(kwargs)
                retry["num_speakers"] = estimate
                output = pipeline(audio_dict, **retry)
                regular = turns_from_annotation(output.speaker_diarization)

        exclusive_ann = getattr(output, "exclusive_speaker_diarization", None)
        if self.cfg.get("diarization.use_exclusive", True) and exclusive_ann is not None:
            exclusive = turns_from_annotation(exclusive_ann)
        else:
            exclusive = regular
        return regular, exclusive

    def _estimate_speaker_count(self, audio_dict: dict, regular: list) -> int:
        """Cluster per-turn embeddings to guess how many people are really there."""
        min_turn = float(self.cfg.get("diarization.split_min_turn_s", 0.8))
        threshold = float(self.cfg.get("diarization.split_similarity_threshold", 0.30))
        min_speech = float(self.cfg.get("diarization.split_min_cluster_speech_s", 2.0))
        max_speakers = int(self.cfg.get("diarization.max_speakers_auto", 4))

        turns = [(s, e) for s, e, _ in regular if e - s >= min_turn]
        if len(turns) < 3:
            return 1
        try:
            vecs = np.stack([self.embedder._embed_segment(audio_dict, s, e) for s, e in turns])
        except Exception as exc:  # noqa: BLE001
            log.warning("speaker-count estimate failed: %r", exc)
            return 1
        vecs = np.stack([normalize(v) for v in vecs])
        from scipy.cluster.hierarchy import fcluster, linkage
        from scipy.spatial.distance import pdist

        distances = pdist(vecs, metric="cosine")
        if distances.size == 0:
            return 1
        labels = fcluster(linkage(distances, method="average"), t=1.0 - threshold, criterion="distance")
        clusters: dict[int, list[int]] = {}
        for idx, label in enumerate(labels):
            clusters.setdefault(int(label), []).append(idx)
        valid = {
            k: idxs for k, idxs in clusters.items()
            if sum(turns[i][1] - turns[i][0] for i in idxs) >= min_speech
        }
        # guard against splitting one person by prosody: every pair of cluster
        # centroids must be clearly different, otherwise keep fewer speakers
        centroids = {k: normalize(vecs[idxs].mean(axis=0)) for k, idxs in valid.items()}
        keys = list(centroids)
        for i, a in enumerate(keys):
            for b in keys[i + 1:]:
                if float(np.dot(centroids[a], centroids[b])) >= threshold:
                    log.info("speaker-count estimate: clusters %s/%s too similar; keeping %d", a, b, len(keys) - 1)
                    valid.pop(b, None)
        count = len(valid)
        log.info(
            "speaker-count estimate: %d clusters, %d with >=%.1fs speech -> %d",
            len(clusters), count, min_speech, min(max(count, 1), max_speakers),
        )
        return min(max(count, 1), max_speakers)

    @staticmethod
    def _vad_agrees(start: float, end: float, speech: list[dict]) -> bool:
        for seg in speech:
            if min(end, seg["end"]) - max(start, seg["start"]) > 0.1:
                return True
        return False

    def _empty_result(self, path, captured_at, duration, sha, timings, t_start) -> dict:
        elapsed = time.perf_counter() - t_start
        return {
            "module": MODULE,
            "version": VERSION,
            "source": {
                "audio_path": str(path.resolve()),
                "captured_at": captured_at,
                "duration_s": round(duration, 3),
                "sha256": sha,
            },
            "speakers": [],
            "utterances": [],
            "timings": {**timings, "realtime_factor": round(elapsed / duration, 3) if duration else 0.0},
            "errors": [],
        }

    def _save(self, result: dict, source_path: Path, output_path: str | Path | None) -> Path:
        if output_path is not None:
            out = Path(output_path)
        else:
            out_dir = self.cfg.path("storage.output_dir")
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            out = out_dir / f"{source_path.stem}_{stamp}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)
        self.last_json_path = out
        log.info("process: transcript saved to %s", out)
        return out

    # ----------------------------------------------------------- read-time labels
    def render_transcript(self, json_path: str | Path) -> dict:
        """Re-resolve every label from the database at read time.

        Transcripts store person_id only, so after `rename_person` the same file
        shows the new name without being reprocessed.
        """
        path = Path(json_path)
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        labels: dict[str, dict] = {}
        for speaker in data.get("speakers", []):
            pid = speaker.get("person_id")
            person = self.store.get_person(pid) if pid else None
            if person:
                labels[pid] = {
                    "name": person["name"],
                    "relation": person["relation"],
                    "display_label": display_label(person["name"], person["relation"])
                    if person["kind"] == "known"
                    else (person["name"] or "unknown"),
                    "status": "identified" if person["kind"] == "known" else "unknown",
                }
            elif pid:
                labels[pid] = {"name": "", "relation": "", "display_label": "deleted person", "status": "unknown"}
            if pid and pid in labels:
                speaker.update(labels[pid])
                speaker["status"] = labels[pid]["status"]
        for utt in data.get("utterances", []):
            pid = utt.get("person_id")
            if pid in labels:
                utt["display_label"] = labels[pid]["display_label"]
        return data

    # ------------------------------------------------------------- people admin
    def rename_person(self, person_id: str, name: str, relation: str) -> dict:
        person = self.store.get_person(person_id)
        if not person:
            raise KeyError(f"unknown person_id: {person_id}")
        self.store.rename_person(person_id, name, relation)
        log.info("renamed %s -> %s (%s)", person_id, name, relation)
        return {
            "person_id": person_id,
            "name": name,
            "relation": relation,
            "display_label": display_label(name, relation),
            "was": person["name"] or person["kind"],
        }

    def delete_person(self, person_id: str) -> dict:
        person = self.store.get_person(person_id)
        if not person:
            raise KeyError(f"unknown person_id: {person_id}")
        self.store.delete_person(person_id)
        log.info("deleted person %s and all their voiceprints", person_id)
        return {"person_id": person_id, "deleted": True, "name": person["name"]}

    def list_people(self) -> list[dict]:
        people = self.store.list_persons()
        for p in people:
            p["display_label"] = (
                display_label(p["name"], p["relation"]) if p["kind"] == "known" else p["name"]
            )
        return people

    # ------------------------------------------------------------------ calibrate
    def calibrate(self) -> dict:
        """Same-speaker vs different-speaker similarity ranges."""
        prints = self.store.voiceprints()
        known = [p for p in prints if (self.store.get_person(p["person_id"]) or {}).get("kind") == "known"]
        same: list[float] = []
        different: list[float] = []
        by_person: dict[str, list[np.ndarray]] = {}
        for p in known:
            by_person.setdefault(p["person_id"], []).append(normalize(p["embedding"]))
        pids = list(by_person)
        for i, pid in enumerate(pids):
            vecs = by_person[pid]
            for a in range(len(vecs)):
                for b in range(a + 1, len(vecs)):
                    same.append(float(np.dot(vecs[a], vecs[b])))
            for other in pids[i + 1:]:
                for va in vecs:
                    for vb in by_person[other]:
                        different.append(float(np.dot(va, vb)))

        def stats(values: list[float]) -> dict:
            if not values:
                return {"n": 0}
            arr = np.asarray(values)
            return {
                "n": len(values),
                "min": round(float(arr.min()), 3),
                "median": round(float(np.median(arr)), 3),
                "max": round(float(arr.max()), 3),
            }

        same_stats, diff_stats = stats(same), stats(different)
        suggestion = None
        if same and different:
            suggestion = round((same_stats["min"] + diff_stats["max"]) / 2, 3)
        report = {
            "people": len(pids),
            "voiceprints": len(known),
            "same_speaker": same_stats,
            "different_speaker": diff_stats,
            "current_thresholds": {
                "identified": self.cfg.get("matching.identified_threshold"),
                "uncertain": self.cfg.get("matching.uncertain_threshold"),
            },
            "suggested_identified_threshold": suggestion,
        }
        if same_stats.get("n") == 0:
            report["note"] = "enroll at least two clips of the same person to measure same-speaker similarity"
        return report
