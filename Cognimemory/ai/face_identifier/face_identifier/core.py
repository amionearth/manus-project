from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from threading import Event, RLock
from typing import Any
import json
import logging
import math
import time
import uuid

import cv2
import numpy as np

from .config import load_config, resolve_path
from .db import FaceMemoryDB, normalize_embedding

log = logging.getLogger(__name__)
_MODEL_LOCK = RLock()
_MODEL_CACHE: dict[tuple[str, str], tuple[Any, Any]] = {}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _iou(a: list[float], b: list[float]) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    left, top = max(ax, bx), max(ay, by)
    right, bottom = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    inter = max(0.0, right - left) * max(0.0, bottom - top)
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


class FaceIdentifier:
    """Offline YuNet + SFace module with a conservative, persistent gallery."""

    def __init__(self, config_path: str | Path | None = None):
        self.config, self.root = load_config(config_path)
        self.paths = {key: resolve_path(self.root, value) for key, value in self.config.get("paths", {}).items()}
        self.paths.setdefault("captures", resolve_path(self.root, "captures"))
        self.paths["database"].parent.mkdir(parents=True, exist_ok=True)
        self.paths["snapshots"].mkdir(parents=True, exist_ok=True)
        self.paths["captures"].mkdir(parents=True, exist_ok=True)
        self.paths["results"].mkdir(parents=True, exist_ok=True)
        self.paths["models"].mkdir(parents=True, exist_ok=True)
        matching = self.config.get("matching", {})
        self.db = FaceMemoryDB(self.paths["database"], matching.get("gallery_cap_per_person", 20))
        self._detector = None
        self._recognizer = None
        self._guard = RLock()
        self._setup_logging()

    def close(self) -> None:
        self.db.close()

    def _setup_logging(self) -> None:
        settings = self.config.get("logging", {})
        level = getattr(logging, str(settings.get("level", "INFO")).upper(), logging.INFO)
        log_path = resolve_path(self.root, settings.get("file", "logs/face_identifier.log"))
        log_path.parent.mkdir(parents=True, exist_ok=True)
        if not any(getattr(handler, "baseFilename", None) == str(log_path) for handler in log.handlers):
            handler = logging.FileHandler(log_path, encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
            log.addHandler(handler)
        log.setLevel(level)

    def _load_models(self) -> None:
        if self._detector is not None and self._recognizer is not None:
            return
        model_cfg = self.config.get("models", {})
        detector_path = self.paths["yunet_model"]
        recognizer_path = self.paths["sface_model"]
        if not detector_path.is_file() or not recognizer_path.is_file():
            raise FileNotFoundError(
                "YuNet/SFace model files are missing. Run `python -m face_identifier.download_models --config config.yaml` first."
            )
        key = (str(detector_path), str(recognizer_path))
        with _MODEL_LOCK:
            cached = _MODEL_CACHE.get(key)
            if cached is None:
                score = float(model_cfg.get("detector_score_threshold", 0.90))
                nms = float(model_cfg.get("detector_nms_threshold", 0.30))
                top_k = int(model_cfg.get("detector_top_k", 5000))
                detector = cv2.FaceDetectorYN_create(
                    str(detector_path), "", (int(model_cfg.get("input_width", 640)), int(model_cfg.get("input_height", 480))),
                    score, nms, top_k,
                )
                recognizer = cv2.FaceRecognizerSF_create(str(recognizer_path), "")
                _MODEL_CACHE[key] = (detector, recognizer)
                cached = _MODEL_CACHE[key]
            self._detector, self._recognizer = cached
        log.info("stage=model_load status=ok detector=%s recognizer=%s", detector_path.name, recognizer_path.name)

    def _detect_multiscale(self, frame: np.ndarray) -> list[np.ndarray]:
        """Run YuNet at several resolutions and merge results in original coordinates.

        YuNet scores drop for very large close-up faces and for very small distant
        faces, so a single input size misses real faces. Detect on downscaled
        copies (max side 1600 px and 800 px) plus the original when it is small
        enough, map every box back to the original frame, and merge overlaps with
        NMS keeping the most confident box.
        """
        h, w = frame.shape[:2]
        longest = max(h, w)
        scales = [1.0]
        for target in (1600, 800):
            if longest > target:
                scales.append(target / float(longest))
        merged: list[np.ndarray] = []
        for scale in sorted(set(scales), reverse=True):
            if scale >= 1.0:
                work = frame
            else:
                work = cv2.resize(frame, (max(1, int(w * scale)), max(1, int(h * scale))),
                                  interpolation=cv2.INTER_AREA)
            self._detector.setInputSize((int(work.shape[1]), int(work.shape[0])))
            _, detections = self._detector.detect(work)
            if detections is None:
                continue
            for row in detections:
                candidate = np.asarray(row, dtype=np.float32).reshape(-1).copy()
                candidate[:14] = candidate[:14] / scale
                merged.append(candidate)
        if len(merged) <= 1:
            return merged
        boxes = []
        scores = []
        for cand in merged:
            x, y, bw, bh = [float(v) for v in cand[:4]]
            boxes.append([int(round(x)), int(round(y)), int(round(bw)), int(round(bh))])
            scores.append(float(cand[14]))
        keep = cv2.dnn.NMSBoxes(boxes, scores, 0.30, 0.40)
        if keep is None or len(keep) == 0:
            return []
        return [merged[int(i)] for i in np.asarray(keep).reshape(-1)]

    def _read_image(self, image: Any) -> tuple[np.ndarray, str | None]:
        image_path = None
        if isinstance(image, (str, Path)):
            image_path = str(Path(image).expanduser().resolve())
            frame = cv2.imread(image_path, cv2.IMREAD_COLOR)
            if frame is None:
                raise ValueError(f"Could not read image: {image_path}")
        elif isinstance(image, np.ndarray):
            frame = image
            if frame.ndim == 2:
                frame = cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
            elif frame.ndim == 3 and frame.shape[2] == 4:
                frame = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
            if frame.ndim != 3 or frame.shape[2] != 3:
                raise ValueError("Image array must be grayscale, BGR, or BGRA")
            frame = np.ascontiguousarray(frame)
        else:
            # Pillow image objects are accepted without making Pillow a runtime dependency.
            try:
                from PIL import Image
                if isinstance(image, Image.Image):
                    frame = cv2.cvtColor(np.asarray(image.convert("RGB")), cv2.COLOR_RGB2BGR)
                else:
                    raise TypeError
            except (ImportError, TypeError):
                raise TypeError("image must be a path, OpenCV BGR ndarray, or Pillow Image")
        max_mp = float(self.config.get("processing", {}).get("max_image_megapixels", 40))
        if frame.shape[0] * frame.shape[1] > max_mp * 1_000_000:
            raise ValueError(f"Image exceeds configured limit of {max_mp:g} megapixels")
        return frame, image_path

    def _quality(self, frame: np.ndarray, face: np.ndarray) -> dict[str, Any]:
        cfg = self.config.get("quality", {})
        x, y, w, h = [int(round(float(v))) for v in face[:4]]
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(frame.shape[1], x + w), min(frame.shape[0], y + h)
        roi = frame[y0:y1, x0:x1]
        reasons: list[str] = []
        if w < int(cfg.get("min_face_width", 40)) or h < int(cfg.get("min_face_height", 40)):
            reasons.append("face_too_small")
        if roi.size == 0:
            return {"score": 0.0, "usable": False, "reason": "empty_face_crop"}
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        blur = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        brightness = float(gray.mean())
        if blur < float(cfg.get("min_laplacian_variance", 30.0)):
            reasons.append("motion_blur_or_out_of_focus")
        if brightness < float(cfg.get("min_brightness", 35.0)):
            reasons.append("too_dim")
        if brightness > float(cfg.get("max_brightness", 220.0)):
            reasons.append("overexposed")

        roll = 0.0
        yaw_proxy = 0.0
        if len(face) >= 14:
            points = np.asarray(face[4:14], dtype=np.float32).reshape(5, 2)
            eye_delta = points[1] - points[0]
            roll = abs(math.degrees(math.atan2(float(eye_delta[1]), float(eye_delta[0]))))
            eye_mid_x = float((points[0, 0] + points[1, 0]) / 2)
            yaw_proxy = abs(float(points[2, 0]) - eye_mid_x) / max(float(w), 1.0)
            if roll > float(cfg.get("max_roll_degrees", 25.0)):
                reasons.append("excessive_roll")
            if yaw_proxy > float(cfg.get("max_yaw_proxy", 0.22)):
                reasons.append("large_pose_or_side_face")

        size_score = min(1.0, max(0.0, min(w, h) / 160.0))
        blur_score = min(1.0, max(0.0, blur / 180.0))
        light_score = max(0.0, 1.0 - abs(brightness - 125.0) / 125.0)
        pose_score = max(0.0, 1.0 - yaw_proxy / max(float(cfg.get("max_yaw_proxy", 0.22)) * 1.5, 0.01))
        score = round(0.35 * size_score + 0.30 * blur_score + 0.20 * light_score + 0.15 * pose_score, 4)
        return {
            "score": score,
            "usable": not reasons,
            "reason": ";".join(reasons) if reasons else None,
            "metrics": {"blur_variance": round(blur, 2), "brightness": round(brightness, 2), "roll_degrees": round(roll, 2), "yaw_proxy": round(yaw_proxy, 4)},
        }

    def _embed(self, frame: np.ndarray, face: np.ndarray) -> np.ndarray:
        self._load_models()
        face_info = np.asarray(face[:14], dtype=np.float32).reshape(1, 14)
        with self._guard:
            aligned = self._recognizer.alignCrop(frame, face_info)
            feature = self._recognizer.feature(aligned)
            vector = normalize_embedding(np.asarray(feature, dtype=np.float32).reshape(-1))
            if self.config.get("models", {}).get("flip_average_embeddings", False):
                flipped = cv2.flip(aligned, 1)
                feature_flip = self._recognizer.feature(flipped)
                vector = normalize_embedding((vector + normalize_embedding(np.asarray(feature_flip, dtype=np.float32).reshape(-1))) * 0.5)
        return vector

    def _person_threshold(self, person_id: str) -> float:
        overrides = self.config.get("matching", {}).get("person_thresholds", {})
        return float(overrides.get(person_id, self.config.get("matching", {}).get("cosine_threshold", 0.68)))

    def _candidates(self, vector: np.ndarray, gallery: list[dict[str, Any]]) -> list[dict[str, Any]]:
        best: dict[str, tuple[float, dict[str, Any]]] = {}
        query = normalize_embedding(vector)
        for item in gallery:
            score = float(np.clip(np.dot(query, item["vector"]), -1.0, 1.0))
            pid = item["person_id"]
            if pid not in best or score > best[pid][0]:
                best[pid] = (score, item)
        candidates = []
        for pid, (score, item) in best.items():
            candidates.append({
                "person_id": pid,
                "score": round(score, 6),
                "name": item["name"],
                "relation": item["relation"],
                "notes": item["notes"],
                "last_seen": item["last_seen"],
                "times_seen": item["times_seen"],
                "first_seen": item["first_seen"],
                "linked_voice_person_id": item["linked_voice_person_id"],
            })
        return sorted(candidates, key=lambda candidate: candidate["score"], reverse=True)

    def _decision(self, candidates: list[dict[str, Any]]) -> tuple[str, dict[str, Any] | None, float, float]:
        if not candidates:
            return "unknown", None, 0.0, 0.0
        best = candidates[0]
        second = candidates[1]["score"] if len(candidates) > 1 else -1.0
        margin = float(best["score"] - second) if second >= -1.0 else 1.0
        threshold = self._person_threshold(best["person_id"])
        min_margin = float(self.config.get("matching", {}).get("min_margin", 0.06))
        uncertain_band = float(self.config.get("matching", {}).get("uncertain_band", 0.05))
        if best["score"] >= threshold and margin >= min_margin:
            return "identified", best, float(best["score"]), margin
        if best["score"] >= threshold - uncertain_band or margin < min_margin:
            return "uncertain", best, float(best["score"]), margin
        return "unknown", best, float(best["score"]), margin

    def _snapshot(self, frame: np.ndarray, face: np.ndarray) -> str | None:
        if not self.config.get("privacy", {}).get("store_snapshots", True):
            return None
        x, y, w, h = [int(round(float(v))) for v in face[:4]]
        x0, y0, x1, y1 = max(0, x), max(0, y), min(frame.shape[1], x + w), min(frame.shape[0], y + h)
        crop = frame[y0:y1, x0:x1]
        if crop.size == 0:
            return None
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        destination = self.paths["snapshots"] / f"face_{stamp}_{uuid.uuid4().hex[:6]}.jpg"
        ok, encoded = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 90])
        if not ok:
            return None
        destination.write_bytes(encoded.tobytes())
        return str(destination)

    def _empty_result(self, frame: np.ndarray, image_path: str | None, captured_at: str | None) -> dict[str, Any]:
        return {
            "module": "face_identifier",
            "version": "0.1",
            "source": {"image_path": image_path, "captured_at": captured_at, "width": int(frame.shape[1]), "height": int(frame.shape[0])},
            "faces": [],
            "timings": {"detect_ms": 0.0, "embed_ms": 0.0, "match_ms": 0.0},
        }

    def _analyze(self, image: Any, captured_at: str | None = None) -> tuple[dict[str, Any], list[np.ndarray | None]]:
        frame, image_path = self._read_image(image)
        result = self._empty_result(frame, image_path, captured_at)
        vectors: list[np.ndarray | None] = []
        try:
            self._load_models()
            with self._guard:
                start = time.perf_counter()
                detections = self._detect_multiscale(frame)
            result["timings"]["detect_ms"] = round((time.perf_counter() - start) * 1000, 3)
            faces = []
            if detections is not None:
                for row in detections:
                    candidate = np.asarray(row, dtype=np.float32).reshape(-1)
                    # YuNet returns x/y/w/h, five landmark pairs, and confidence.
                    # Never feed placeholder, malformed, or all-zero landmark rows to SFace.
                    if candidate.size < 15 or not np.isfinite(candidate[:15]).all():
                        log.warning("stage=detect status=discard_invalid_row row_size=%d", candidate.size)
                        continue
                    if candidate[2] <= 0 or candidate[3] <= 0 or candidate[14] <= 0:
                        log.warning("stage=detect status=discard_empty_row")
                        continue
                    if not np.any(candidate[4:14] > 0):
                        log.warning("stage=detect status=discard_fake_landmarks")
                        continue
                    faces.append(candidate)
            log.info("stage=detect duration_ms=%.3f faces=%d source=%s", result["timings"]["detect_ms"], len(faces), image_path)
        except Exception as exc:
            log.exception("stage=detect status=error source=%s", image_path)
            result["errors"] = [{"stage": "detect_or_model_load", "error": str(exc)}]
            return result, vectors

        gallery = self.db.gallery(include_unknown=False)
        if image_path:
            current_path = Path(image_path).resolve()
            gallery = [
                item for item in gallery
                if not item.get("source_file") or Path(item["source_file"]).expanduser().resolve() != current_path
            ]
        embed_ms = 0.0
        match_ms = 0.0
        for face_index, face in enumerate(faces, start=1):
            bbox = [float(x) for x in face[:4]]
            quality = self._quality(frame, face)
            log.info("stage=quality face_id=%d usable=%s score=%.4f reason=%s", face_index, quality["usable"], quality["score"], quality.get("reason"))
            entry: dict[str, Any] = {
                "face_id": face_index,
                "bbox": [round(x, 2) for x in bbox],
                "quality": quality,
                "person_id": None,
                "name": None,
                "relation": None,
                "display_label": None,
                "status": "low_quality" if not quality["usable"] else "unknown",
                "match_score": None,
                "margin_to_second": None,
                "best_guess": None,
                "top_k": [],
                "profile": None,
                "linked_voice_person_id": None,
                "snapshot_path": None,
            }
            vector: np.ndarray | None = None
            if quality["usable"]:
                start = time.perf_counter()
                try:
                    vector = self._embed(frame, face)
                    elapsed = (time.perf_counter() - start) * 1000
                    embed_ms += elapsed
                    log.info("stage=embed duration_ms=%.3f face_id=%d", elapsed, face_index)
                except Exception as exc:
                    elapsed = (time.perf_counter() - start) * 1000
                    embed_ms += elapsed
                    entry["status"] = "unknown"
                    entry["errors"] = [{"stage": "embed", "error": str(exc)}]
                    log.exception("stage=embed status=error face_id=%d", face_index)

                if vector is not None:
                    start = time.perf_counter()
                    try:
                        candidates = self._candidates(vector, gallery)
                        status, best, score, margin = self._decision(candidates)
                        match_ms += (time.perf_counter() - start) * 1000
                        entry["status"] = status
                        entry["match_score"] = round(score, 6) if candidates else None
                        entry["margin_to_second"] = round(margin, 6) if candidates else None
                        top_candidates = candidates[:int(self.config.get("matching", {}).get("top_k", 3))]
                        entry["top_k"] = top_candidates if status == "identified" else [{"person_id": item["person_id"], "score": item["score"]} for item in top_candidates]
                        if best:
                            entry["best_guess"] = {"person_id": best["person_id"], "score": best["score"]}
                            if status == "identified":
                                profile = self.db.get_person(best["person_id"])
                                if profile:
                                    entry.update({
                                        "person_id": best["person_id"],
                                        "name": profile["name"],
                                        "relation": profile["relation"],
                                        "display_label": f"{profile['name']} ({profile['relation']})" if profile["relation"] else profile["name"],
                                        "profile": {"times_seen": profile["times_seen"], "first_seen": profile["first_seen"], "last_seen": profile["last_seen"], "notes": profile["notes"]},
                                        "linked_voice_person_id": profile["linked_voice_person_id"],
                                    })
                        log.info("stage=match status=%s duration_ms=%.3f score=%s margin=%s face_id=%d", status, (time.perf_counter() - start) * 1000, entry["match_score"], entry["margin_to_second"], face_index)
                    except Exception as exc:
                        match_ms += (time.perf_counter() - start) * 1000
                        entry["status"] = "unknown"
                        entry["errors"] = entry.get("errors", []) + [{"stage": "match", "error": str(exc)}]
                        log.exception("stage=match status=error face_id=%d", face_index)
            vectors.append(vector)
            result["faces"].append(entry)

        result["timings"]["embed_ms"] = round(embed_ms, 3)
        result["timings"]["match_ms"] = round(match_ms, 3)
        return result, vectors

    def identify(self, image: Any, captured_at: str | None = None) -> dict[str, Any]:
        """Identify faces without writing sightings, snapshots, or gallery updates."""
        result, _ = self._analyze(image, captured_at)
        return result

    def resolve_result_labels(self, result: dict[str, Any]) -> dict[str, Any]:
        """Return a copy of a saved result with labels refreshed from current profiles."""
        refreshed = json.loads(json.dumps(result))
        for face in refreshed.get("faces", []):
            was_identified = face.get("status") == "identified"
            resolved_candidates = []
            for candidate in face.get("top_k", []):
                profile = self.db.get_person(candidate.get("person_id", ""))
                if was_identified and profile and profile["kind"] == "person":
                    candidate.update({"name": profile["name"], "relation": profile["relation"], "notes": profile["notes"], "last_seen": profile["last_seen"], "times_seen": profile["times_seen"], "first_seen": profile["first_seen"], "linked_voice_person_id": profile["linked_voice_person_id"]})
                    resolved_candidates.append(candidate)
                else:
                    resolved_candidates.append({"person_id": candidate.get("person_id"), "score": candidate.get("score")})
            face["top_k"] = resolved_candidates
            person_id = face.get("person_id")
            profile = self.db.get_person(person_id) if person_id else None
            if profile and profile["kind"] == "person" and str(person_id).startswith("unknown_face_") and face.get("status") == "unknown":
                face["status"] = "identified"
            may_display = bool(profile and (profile["kind"] == "person" or (profile["kind"] == "unknown" and profile["name"].startswith("unknown_face_"))))
            if profile and may_display:
                face.update({
                    "name": profile["name"],
                    "relation": profile["relation"],
                    "display_label": f"{profile['name']} ({profile['relation']})" if profile["relation"] else profile["name"],
                    "profile": {"times_seen": profile["times_seen"], "first_seen": profile["first_seen"], "last_seen": profile["last_seen"], "notes": profile["notes"]},
                    "linked_voice_person_id": profile["linked_voice_person_id"],
                })
            elif profile or person_id:
                face.update({"name": None, "relation": None, "display_label": None, "linked_voice_person_id": None})
                if face.get("status") == "identified":
                    face["status"] = "unknown"
                    face["top_k"] = []
        return refreshed

    def enroll_image(
        self,
        image: Any,
        name: str,
        relation: str = "",
        notes: str = "",
        face_index: int | None = None,
    ) -> dict[str, Any]:
        """Enroll one usable face with a user-provided label."""
        name = name.strip()
        if not name:
            raise ValueError("Enter a label before enrolling the captured face")
        result, vectors = self._analyze(image)
        eligible = [(face, vectors[index]) for index, face in enumerate(result["faces"]) if face["quality"]["usable"] and vectors[index] is not None]
        if not eligible:
            raise ValueError("No usable face was detected. Improve light, focus, or distance and try again.")
        if face_index is None and len(eligible) != 1:
            raise ValueError(f"Detected {len(eligible)} usable faces. Choose a zero-based face index.")
        selected = 0 if face_index is None else int(face_index)
        if selected < 0 or selected >= len(eligible):
            raise ValueError(f"Face index must be between 0 and {len(eligible) - 1}")
        face, vector = eligible[selected]
        frame, image_path = self._read_image(image)
        person_id = self.db.create_person(name, relation, notes, kind="person")
        snapshot_path = self._snapshot(frame, np.asarray(face["bbox"], dtype=np.float32))
        embedding_id = self.db.add_embedding(person_id, vector, face["quality"]["score"], snapshot_path, image_path)
        self.db.add_sighting(person_id, _utc_now(), image_path, face["bbox"], face.get("match_score"), snapshot_path, embedding_id, "enrolled")
        return {"person_id": person_id, "name": name, "relation": relation, "embedding_id": embedding_id, "snapshot_path": snapshot_path, "source": result["source"], "face": face}

    def process_image(self, image: Any, captured_at: str | None = None, save_json: str | Path | None = None) -> dict[str, Any]:
        """Analyze and persist sightings; gallery updates happen only after a confident match."""
        result, vectors = self._analyze(image, captured_at)
        observed_at = captured_at or _utc_now()
        source_file = result["source"].get("image_path")
        source_was_enrolled = bool(source_file and self.db.conn.execute("SELECT 1 FROM embeddings WHERE source_file=? LIMIT 1", (source_file,)).fetchone())
        try:
            frame, _ = self._read_image(image)
        except Exception:
            frame = None
        for entry, vector in zip(result["faces"], vectors):
            if frame is not None and entry["quality"]["usable"]:
                entry["snapshot_path"] = self._snapshot(frame, np.asarray(entry["bbox"], dtype=np.float32))
            embedding_id = None
            pending_key = None
            person_id = entry.get("person_id")
            if entry["quality"]["usable"] and vector is not None:
                if entry["status"] == "unknown" and not source_was_enrolled:
                    unknown_id, pending_key = self.db.observe_unknown(
                        vector,
                        float(self.config.get("matching", {}).get("unknown_group_threshold", 0.58)),
                        int(self.config.get("unknowns", {}).get("min_sightings_before_identity", 2)),
                        entry.get("snapshot_path"),
                    )
                    if unknown_id:
                        person_id = unknown_id
                        profile = self.db.get_person(unknown_id)
                        visible_unknown_name = profile["name"] if profile and profile["name"].startswith("unknown_face_") else None
                        entry.update({
                            "person_id": unknown_id,
                            "name": visible_unknown_name,
                            "relation": "",
                            "display_label": visible_unknown_name,
                            "profile": {"times_seen": profile["times_seen"] if profile else 0, "first_seen": profile["first_seen"] if profile else observed_at, "last_seen": profile["last_seen"] if profile else observed_at, "notes": profile["notes"] if profile else ""},
                        })
                    else:
                        entry["person_id"] = None
                        entry["name"] = None
                        entry["display_label"] = None
                elif entry["status"] == "identified" and person_id:
                    profile = self.db.get_person(person_id)
                    update_threshold = float(self.config.get("matching", {}).get("auto_update_threshold", 0.80))
                    diversity_threshold = float(self.config.get("matching", {}).get("gallery_diversity_threshold", 0.985))
                    if profile and float(entry.get("match_score") or 0.0) >= update_threshold:
                        vectors_for_person = [item["vector"] for item in self.db.gallery(include_unknown=False) if item["person_id"] == person_id]
                        closest = max((float(np.dot(vector, existing)) for existing in vectors_for_person), default=-1.0)
                        if closest < diversity_threshold:
                            embedding_id = self.db.add_embedding(person_id, vector, entry["quality"]["score"], entry.get("snapshot_path"), source_file, observed_at)
            self.db.add_sighting(
                person_id=person_id,
                observed_at=observed_at,
                source_file=source_file,
                bbox=entry["bbox"],
                score=entry.get("match_score"),
                snapshot_path=entry.get("snapshot_path"),
                embedding_id=embedding_id,
                status=entry["status"],
                pending_key=pending_key,
            )
        if save_json:
            destination = Path(save_json).expanduser().resolve()
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        return result

    def process_folder(self, folder: str | Path, output_dir: str | Path | None = None, cancel_event: Event | None = None) -> list[dict[str, Any]]:
        root = Path(folder).expanduser().resolve()
        if not root.is_dir():
            raise NotADirectoryError(root)
        extensions = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}
        files = sorted(p for p in root.rglob("*") if p.suffix.lower() in extensions)
        out = Path(output_dir).expanduser().resolve() if output_dir else self.paths["results"]
        out.mkdir(parents=True, exist_ok=True)
        results = []
        for index, path in enumerate(files, start=1):
            if cancel_event and cancel_event.is_set():
                log.info("stage=process_folder status=cancelled completed=%d remaining=%d", len(results), len(files) - len(results))
                break
            relative = path.relative_to(root).with_suffix(".face_identifier.json")
            target = out / relative
            log.info("stage=process_folder item=%d total=%d path=%s", index, len(files), path)
            try:
                results.append(self.process_image(path, save_json=target))
            except Exception as exc:
                log.exception("stage=process_folder status=error path=%s", path)
                results.append({"source": {"image_path": str(path)}, "errors": [{"stage": "process_image", "error": str(exc)}]})
        return results

    def process_video(self, video_path: str | Path, output_dir: str | Path | None = None, cancel_event: Event | None = None) -> dict[str, Any]:
        path = Path(video_path).expanduser().resolve()
        capture = cv2.VideoCapture(str(path))
        if not capture.isOpened():
            raise ValueError(f"Could not open video: {path}")
        stride = max(1, int(self.config.get("processing", {}).get("video_frame_stride", 10)))
        out = Path(output_dir).expanduser().resolve() if output_dir else self.paths["results"]
        out.mkdir(parents=True, exist_ok=True)
        fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
        frame_index = 0
        frame_results: list[dict[str, Any]] = []
        tracks: dict[int, dict[str, Any]] = {}
        next_track = 1
        previous: list[tuple[int, list[float]]] = []
        try:
            while True:
                if cancel_event and cancel_event.is_set():
                    log.info("stage=process_video status=cancelled frames=%d", len(frame_results))
                    break
                ok, frame = capture.read()
                if not ok:
                    break
                current_frame = frame_index
                frame_index += 1
                if current_frame % stride:
                    continue
                result = self.process_image(frame, captured_at=datetime.fromtimestamp(current_frame / fps, tz=timezone.utc).isoformat(timespec="seconds") if fps > 0 else None)
                matched: list[tuple[int, list[float]]] = []
                unused_prev = set(range(len(previous)))
                for face in result["faces"]:
                    bbox = face["bbox"]
                    best_idx, best_iou = None, 0.0
                    for idx in unused_prev:
                        score = _iou(bbox, previous[idx][1])
                        if score > best_iou:
                            best_idx, best_iou = idx, score
                    if best_idx is not None and best_iou >= 0.25:
                        track_id = previous[best_idx][0]
                        unused_prev.remove(best_idx)
                    else:
                        track_id = next_track
                        next_track += 1
                        tracks[track_id] = {"observations": 0, "votes": {}, "bbox": bbox, "person_id": None}
                    track = tracks[track_id]
                    track["observations"] += 1
                    track["bbox"] = bbox
                    pid = face.get("person_id")
                    if face["status"] == "identified" and pid:
                        track["votes"][pid] = track["votes"].get(pid, 0) + 1
                    face["track_id"] = track_id
                    matched.append((track_id, bbox))
                previous = matched
                result["source"]["video_frame_index"] = current_frame
                result["source"]["video_time_seconds"] = round(current_frame / fps, 3) if fps > 0 else None
                frame_results.append(result)
            # Track-level majority vote smooths labels over sampled frames.
            for track_id, track in tracks.items():
                if track["votes"]:
                    voted_id, count = max(track["votes"].items(), key=lambda item: item[1])
                    if count >= max(2, math.ceil(track["observations"] / 2)):
                        track["person_id"] = voted_id
            for result in frame_results:
                for face in result["faces"]:
                    track = tracks.get(face.get("track_id"), {})
                    voted_id = track.get("person_id")
                    if voted_id:
                        profile = self.db.get_person(voted_id)
                        if profile:
                            face.update({"person_id": voted_id, "name": profile["name"], "relation": profile["relation"], "display_label": f"{profile['name']} ({profile['relation']})" if profile["relation"] else profile["name"], "status": "identified", "profile": {"times_seen": profile["times_seen"], "first_seen": profile["first_seen"], "last_seen": profile["last_seen"], "notes": profile["notes"]}})
            for index, result in enumerate(frame_results):
                target = out / f"{path.stem}.frame_{index:06d}.face_identifier.json"
                target.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        finally:
            capture.release()
        return {"module": "face_identifier", "version": "0.1", "source": {"video_path": str(path), "frames_read": frame_index, "sampled_frames": len(frame_results), "fps": fps}, "tracks": [{"track_id": key, "observations": value["observations"], "person_id": value["person_id"], "votes": value["votes"]} for key, value in sorted(tracks.items())], "results": frame_results}
