"""Command line interface for voice_labeler.

    python -m voice_labeler enroll  --name ami --relation self --audio clip.wav
    python -m voice_labeler process visit.wav --captured-at 2026-12-12T18:30:00
    python -m voice_labeler process visit.wav --background
    python -m voice_labeler process visit.wav --cancel-file stop.flag
    python -m voice_labeler rename  p_unknown_voice_1 --name nik --relation "friend of ami"
    python -m voice_labeler delete  p_abc12345
    python -m voice_labeler list-people
    python -m voice_labeler calibrate
    python -m voice_labeler render outputs/visit_20261212_183000.json
    python -m voice_labeler preload
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

from .pipeline import CancelledError, VoiceLabeler


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _watch_cancel_file(path: Path, event: threading.Event) -> threading.Thread:
    def loop() -> None:
        while not event.is_set():
            if path.exists():
                event.set()
                return
            time.sleep(0.2)

    thread = threading.Thread(target=loop, daemon=True)
    thread.start()
    return thread


def cmd_enroll(args) -> int:
    lab = VoiceLabeler(args.config)
    _print(lab.enroll(args.name, args.relation, args.audio))
    return 0


def cmd_process(args) -> int:
    if args.background:
        cmd = [sys.executable, "-m", "voice_labeler", "process", str(Path(args.audio).resolve())]
        if args.captured_at:
            cmd += ["--captured-at", args.captured_at]
        if args.out:
            cmd += ["--out", str(Path(args.out).resolve())]
        if args.cancel_file:
            cmd += ["--cancel-file", str(Path(args.cancel_file).resolve())]
        if args.config:
            cmd += ["--config", str(Path(args.config).resolve())]
        log_path = Path(args.background_log or (Path(args.audio).with_suffix(".background.log")))
        creationflags = 0
        if sys.platform == "win32":
            creationflags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        with open(log_path, "ab") as log_fh:
            proc = subprocess.Popen(cmd, stdout=log_fh, stderr=subprocess.STDOUT, creationflags=creationflags)
        _print(
            {
                "status": "started in background",
                "pid": proc.pid,
                "log": str(log_path),
                "cancel_with": str(args.cancel_file) if args.cancel_file else "stop the process",
            }
        )
        return 0

    lab = VoiceLabeler(args.config)
    cancel = threading.Event()
    if args.cancel_file:
        _watch_cancel_file(Path(args.cancel_file), cancel)
    try:
        result = lab.process_audio(
            args.audio, args.captured_at, cancel_event=cancel, output_path=args.out
        )
    except CancelledError as exc:
        print(f"cancelled: {exc}", file=sys.stderr)
        return 130
    _print(result)
    if lab.last_json_path:
        print(f"\ntranscript written to: {lab.last_json_path}", file=sys.stderr)
    return 0


def cmd_rename(args) -> int:
    lab = VoiceLabeler(args.config)
    _print(lab.rename_person(args.person_id, args.name, args.relation))
    return 0


def cmd_delete(args) -> int:
    lab = VoiceLabeler(args.config)
    if not args.yes:
        answer = input(f"Delete {args.person_id} and all their voiceprints? [y/N] ").strip().lower()
        if answer not in ("y", "yes"):
            print("aborted")
            return 1
    _print(lab.delete_person(args.person_id))
    return 0


def cmd_list(args) -> int:
    lab = VoiceLabeler(args.config)
    people = lab.list_people()
    if not people:
        print("no people enrolled yet")
        return 0
    width = max(len(p["person_id"]) for p in people)
    for p in people:
        print(f"{p['person_id']:<{width}}  {p['kind']:<8} {p['display_label']:<32} prints={p['n_voiceprints']}")
    return 0


def cmd_calibrate(args) -> int:
    lab = VoiceLabeler(args.config)
    _print(lab.calibrate())
    return 0


def cmd_render(args) -> int:
    lab = VoiceLabeler(args.config)
    data = lab.render_transcript(args.json_path)
    _print(data)
    return 0


def cmd_preload(args) -> int:
    lab = VoiceLabeler(args.config)
    _print({"load_times_s": lab.preload()})
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="voice_labeler", description="Offline speaker-labelled transcription")
    parser.add_argument("--config", help="path to config.yaml")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("enroll", help="save a voiceprint from a clean 20-30s clip")
    p.add_argument("--name", required=True)
    p.add_argument("--relation", default="", help='e.g. "self", "friend of ami", "son of ami"')
    p.add_argument("--audio", required=True)
    p.set_defaults(func=cmd_enroll)

    p = sub.add_parser("process", help="diarize + transcribe + label one audio file")
    p.add_argument("audio")
    p.add_argument("--captured-at", default=None, help="ISO timestamp of the recording")
    p.add_argument("--out", default=None, help="explicit output .json path")
    p.add_argument("--background", action="store_true", help="detach into a background process")
    p.add_argument("--background-log", default=None)
    p.add_argument("--cancel-file", default=None, help="create this file to cancel between stages")
    p.set_defaults(func=cmd_process)

    p = sub.add_parser("rename", help="give an unknown voice a real name")
    p.add_argument("person_id")
    p.add_argument("--name", required=True)
    p.add_argument("--relation", required=True)
    p.set_defaults(func=cmd_rename)

    p = sub.add_parser("delete", help="permanently delete a person and their voiceprints")
    p.add_argument("person_id")
    p.add_argument("--yes", action="store_true")
    p.set_defaults(func=cmd_delete)

    p = sub.add_parser("list-people", help="list enrolled people and unknown voices")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("calibrate", help="same-speaker vs different-speaker similarity ranges")
    p.set_defaults(func=cmd_calibrate)

    p = sub.add_parser("render", help="re-label an old transcript from the current database")
    p.add_argument("json_path")
    p.set_defaults(func=cmd_render)

    p = sub.add_parser("preload", help="download/load all models once and report timings")
    p.set_defaults(func=cmd_preload)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    except Exception as exc:  # noqa: BLE001
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
