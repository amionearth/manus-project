from __future__ import annotations

import argparse
from collections import defaultdict
from pathlib import Path
import json
import math
import signal
import sys
import time

import numpy as np

from .core import FaceIdentifier
from .db import normalize_embedding


def _print(value: object) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str))


def command_enroll(args: argparse.Namespace, identifier: FaceIdentifier) -> int:
    image = Path(args.image).expanduser().resolve()
    try:
        enrolled = identifier.enroll_image(image, args.name, args.relation or "", args.notes or "", args.face_index)
    except ValueError as exc:
        _print({"error": str(exc)})
        return 2
    print(f"Enrolled {args.name!r} as {enrolled['person_id']} with 1 normalized gallery embedding.")
    return 0


def command_camera(args: argparse.Namespace, identifier: FaceIdentifier) -> int:
    from .camera_ui import run_camera_ui
    return run_camera_ui(identifier, args.index)


def command_identify(args: argparse.Namespace, identifier: FaceIdentifier) -> int:
    result = identifier.identify(args.image)
    if args.output:
        path = Path(args.output).expanduser().resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    _print(result)
    return 0 if "errors" not in result else 1


def command_resolve_json(args: argparse.Namespace, identifier: FaceIdentifier) -> int:
    source = Path(args.json_file).expanduser().resolve()
    result = json.loads(source.read_text(encoding="utf-8"))
    refreshed = identifier.resolve_result_labels(result)
    if args.output:
        destination = Path(args.output).expanduser().resolve()
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(refreshed, ensure_ascii=False, indent=2), encoding="utf-8")
    _print(refreshed)
    return 0


def command_process_folder(args: argparse.Namespace, identifier: FaceIdentifier) -> int:
    from threading import Event
    cancel = Event()
    previous = signal.getsignal(signal.SIGINT)
    signal.signal(signal.SIGINT, lambda *_: cancel.set())
    try:
        results = identifier.process_folder(args.folder, args.output, cancel)
    finally:
        signal.signal(signal.SIGINT, previous)
    _print({"processed": len(results), "results": results})
    return 0


def command_process_video(args: argparse.Namespace, identifier: FaceIdentifier) -> int:
    from threading import Event
    cancel = Event()
    previous = signal.getsignal(signal.SIGINT)
    signal.signal(signal.SIGINT, lambda *_: cancel.set())
    try:
        result = identifier.process_video(args.video, args.output, cancel)
    finally:
        signal.signal(signal.SIGINT, previous)
    _print(result)
    return 0


def command_list(args: argparse.Namespace, identifier: FaceIdentifier) -> int:
    if args.embeddings:
        rows = [dict(row) for row in identifier.db.conn.execute(
            "SELECT embedding_id,person_id,created_at,quality_score,source_file,snapshot_path FROM embeddings WHERE person_id=? ORDER BY created_at,embedding_id",
            (args.embeddings,),
        )]
        if args.json:
            _print(rows)
        else:
            for row in rows:
                print(f"{row['embedding_id']:6} {row['created_at']} quality={row['quality_score']} source={row['source_file']} snapshot={row['snapshot_path']}")
        return 0
    rows = identifier.db.list_people(include_unknown=not args.people_only)
    if args.json:
        _print(rows)
    else:
        if not rows:
            print("No profiles")
        for row in rows:
            count = identifier.db.conn.execute("SELECT COUNT(*) FROM embeddings WHERE person_id=?", (row["person_id"],)).fetchone()[0]
            print(f"{row['person_id']:20} {row['kind']:7} {row['name']} | relation={row['relation']} | seen={row['times_seen']} | gallery={count}")
    return 0


def command_calibrate(args: argparse.Namespace, identifier: FaceIdentifier) -> int:
    same, different = identifier.db.calibration_scores()
    def stats(values: list[float]) -> dict[str, float | int | None]:
        if not values:
            return {"count": 0, "min": None, "p05": None, "median": None, "p95": None, "max": None}
        a = np.asarray(values, dtype=np.float64)
        return {"count": int(a.size), "min": float(a.min()), "p05": float(np.percentile(a, 5)), "median": float(np.median(a)), "p95": float(np.percentile(a, 95)), "max": float(a.max())}
    output = {"metric": "cosine similarity of normalized gallery vectors", "same_person": stats(same), "different_people": stats(different), "note": "Calibration ranges are descriptive. Choose thresholds using representative held-out data at the required false-accept rate."}
    if args.json:
        _print(output)
    else:
        print(json.dumps(output, indent=2))
    return 0


def command_benchmark(args: argparse.Namespace, identifier: FaceIdentifier) -> int:
    root = Path(args.dataset).expanduser().resolve()
    if not root.is_dir():
        raise NotADirectoryError(root)
    image_ext = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}
    known_root = root / "known"
    unknown_root = root / "unknown"
    if not known_root.is_dir():
        raise ValueError("Dataset layout must contain known/<person-name>/*.jpg and optionally unknown/<stranger-id>/*.jpg")
    label_by_name = {p["name"].casefold(): p["person_id"] for p in identifier.db.list_people(include_unknown=False)}
    known_vectors: list[tuple[str, np.ndarray]] = []
    unknown_face_total = 0
    unknown_false_names = 0
    unknown_rejected = 0
    usable_known = 0
    correct_names = 0
    incorrect_names = 0
    uncertain_known = 0
    total_ms = 0.0
    count_faces = 0
    peak_ram_mb = None
    try:
        import psutil
        process = psutil.Process()
    except ImportError:
        process = None
    files = [(path, directory.name) for directory in known_root.iterdir() if directory.is_dir() for path in sorted(directory.rglob("*")) if path.suffix.lower() in image_ext]
    if not files:
        raise ValueError("No known test photos found")
    for image, person_name in files:
        person_id = label_by_name.get(person_name.casefold())
        if not person_id:
            print(f"Skipping {image}: no enrolled profile named {person_name!r}", file=sys.stderr)
            continue
        start = time.perf_counter()
        result, vectors = identifier._analyze(image)
        total_ms += (time.perf_counter() - start) * 1000
        for face, vector in zip(result["faces"], vectors):
            if not face["quality"]["usable"] or vector is None:
                continue
            usable_known += 1
            count_faces += 1
            known_vectors.append((person_id, normalize_embedding(vector)))
            if face["status"] == "identified" and face["person_id"] == person_id:
                correct_names += 1
            elif face["status"] == "identified":
                incorrect_names += 1
            elif face["status"] == "uncertain":
                uncertain_known += 1
        if process:
            peak_ram_mb = max(peak_ram_mb or 0.0, process.memory_info().rss / (1024 * 1024))

    if unknown_root.is_dir():
        for image in sorted(p for p in unknown_root.rglob("*") if p.suffix.lower() in image_ext):
            start = time.perf_counter()
            result = identifier.identify(image)
            total_ms += (time.perf_counter() - start) * 1000
            for face in result["faces"]:
                if not face["quality"]["usable"]:
                    continue
                unknown_face_total += 1
                count_faces += 1
                if face["status"] == "identified":
                    unknown_false_names += 1
                else:
                    unknown_rejected += 1
            if process:
                peak_ram_mb = max(peak_ram_mb or 0.0, process.memory_info().rss / (1024 * 1024))

    genuine_scores: list[float] = []
    impostor_scores: list[float] = []
    for i, (id_a, vector_a) in enumerate(known_vectors):
        for id_b, vector_b in known_vectors[i + 1:]:
            score = float(np.dot(vector_a, vector_b))
            (genuine_scores if id_a == id_b else impostor_scores).append(score)
    far_target = float(args.far)
    max_allowed = int(math.floor(len(impostor_scores) * far_target))
    if impostor_scores:
        descending = sorted(impostor_scores, reverse=True)
        low_far_threshold = float(np.nextafter(descending[max_allowed], math.inf)) if max_allowed < len(descending) else -1.0
    else:
        low_far_threshold = None
    tar_low_far = (sum(score >= low_far_threshold for score in genuine_scores) / len(genuine_scores)) if genuine_scores and low_far_threshold is not None else None
    configured_threshold = float(identifier.config.get("matching", {}).get("cosine_threshold", 0.55))
    output = {
        "dataset": str(root),
        "layout": "known/<enrolled-name>/* plus optional unknown/<stranger-id>/*; test images should be held out from enrollment",
        "faces": {"usable_known": usable_known, "correct_names": correct_names, "incorrect_names": incorrect_names, "uncertain_known": uncertain_known, "usable_unknown": unknown_face_total, "false_names_for_unknowns": unknown_false_names, "unknown_rejection_rate": (unknown_rejected / unknown_face_total if unknown_face_total else None)},
        "pair_metrics": {"genuine_pairs": len(genuine_scores), "impostor_pairs": len(impostor_scores), "far_target": far_target, "low_far_threshold": low_far_threshold, "true_accept_rate_at_low_far": tar_low_far, "impostor_false_accepts_at_configured_threshold": sum(score >= configured_threshold for score in impostor_scores), "configured_cosine_threshold": configured_threshold},
        "performance": {"elapsed_ms": round(total_ms, 3), "mean_ms_per_usable_face": round(total_ms / count_faces, 3) if count_faces else None, "peak_rss_mb_sampled": round(peak_ram_mb, 2) if peak_ram_mb is not None else None},
        "notes": ["No results are generated for images with no detectable usable face.", "Unknown rejection is based on the configured identify decision, which only names enrolled profiles.", "Pair counts and low-FAR operating points are finite-sample estimates; provide enough held-out photos to make them meaningful."]
    }
    _print(output)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="face-identifier", description="Offline face recognition memory module")
    parser.add_argument("--config", default=None, help="Path to config.yaml; defaults to the project config")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("enroll", help="Enroll one person from an image")
    p.add_argument("image")
    p.add_argument("name")
    p.add_argument("--relation", default="")
    p.add_argument("--notes", default="")
    p.add_argument("--face-index", type=int, help="Zero-based index among usable detected faces")
    p.set_defaults(func=command_enroll)
    p = sub.add_parser("camera", help="Open the webcam preview to capture, label, enroll, or identify a face")
    p.add_argument("--index", type=int, default=None, help="Camera device index (defaults to config.yaml)")
    p.set_defaults(func=command_camera)
    p = sub.add_parser("identify", help="Identify faces without writing any data")
    p.add_argument("image")
    p.add_argument("--output")
    p.set_defaults(func=command_identify)
    p = sub.add_parser("resolve-json", help="Refresh names in a saved result using current person profiles")
    p.add_argument("json_file")
    p.add_argument("--output")
    p.set_defaults(func=command_resolve_json)
    p = sub.add_parser("process-folder", help="Process images; Ctrl+C cancels between photos")
    p.add_argument("folder")
    p.add_argument("--output")
    p.set_defaults(func=command_process_folder)
    p = sub.add_parser("process-video", help="Sample a video, track face boxes, and smooth identity labels")
    p.add_argument("video")
    p.add_argument("--output")
    p.set_defaults(func=command_process_video)
    p = sub.add_parser("list", help="List people and unknown-face clusters")
    p.add_argument("--people-only", action="store_true")
    p.add_argument("--json", action="store_true")
    p.add_argument("--embeddings", metavar="PERSON_ID", help="List gallery sample IDs for a person")
    p.set_defaults(func=command_list)
    p = sub.add_parser("rename", help="Rename a person or an unknown-face cluster")
    p.add_argument("person_id")
    p.add_argument("name")
    p.add_argument("--relation")
    p.add_argument("--notes")
    p.set_defaults(func=lambda a, i: (i.db.rename_person(a.person_id, a.name, a.relation, a.notes), print(f"Updated {a.person_id}"), 0)[-1])
    p = sub.add_parser("merge", help="Merge source identity into target identity")
    p.add_argument("source_id")
    p.add_argument("target_id")
    p.set_defaults(func=lambda a, i: (i.db.merge_people(a.source_id, a.target_id), print(f"Merged {a.source_id} into {a.target_id}"), 0)[-1])
    p = sub.add_parser("split", help="Move selected gallery embedding IDs to a new profile")
    p.add_argument("person_id")
    p.add_argument("--embedding-ids", required=True, help="Comma-separated IDs from the embeddings table")
    p.add_argument("--name", required=True)
    def do_split(a, i):
        ids = [int(item.strip()) for item in a.embedding_ids.split(",") if item.strip()]
        new_id = i.db.split_person(a.person_id, ids, a.name)
        print(f"Created {new_id} from {a.person_id}")
        return 0
    p.set_defaults(func=do_split)
    p = sub.add_parser("delete", help="Delete a profile, embeddings, sightings, and managed snapshots")
    p.add_argument("person_id")
    p.add_argument("--yes", action="store_true", help="Skip interactive confirmation")
    def do_delete(a, i):
        if not a.yes and input(f"Permanently delete {a.person_id} and its stored data? [y/N] ").strip().casefold() != "y":
            print("Cancelled")
            return 1
        snapshot_dir = i.paths["snapshots"].resolve()
        for item in i.db.delete_person(a.person_id):
            path = Path(item).resolve()
            if path.is_relative_to(snapshot_dir):
                path.unlink(missing_ok=True)
        print(f"Deleted {a.person_id}")
        return 0
    p.set_defaults(func=do_delete)
    p = sub.add_parser("calibrate", help="Print same-person and different-person cosine score ranges")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=command_calibrate)
    p = sub.add_parser("benchmark", help="Evaluate held-out known and stranger photos")
    p.add_argument("--dataset", required=True)
    p.add_argument("--far", type=float, default=0.001, help="Target impostor-pair false-accept rate; default 0.001")
    p.set_defaults(func=command_benchmark)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    identifier = None
    try:
        identifier = FaceIdentifier(args.config)
        return int(args.func(args, identifier))
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    finally:
        if identifier is not None:
            identifier.close()


if __name__ == "__main__":
    raise SystemExit(main())
