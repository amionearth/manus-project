from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from .ids import iso, utc_now


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False, default=str))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="comem", description="COMEM local memory companion")
    parser.add_argument("--config", default=None)
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="create the database and the first admin account")
    serve = sub.add_parser("serve", help="run the local API and UI")
    serve.add_argument("--host", default=None)
    serve.add_argument("--port", type=int, default=None)
    serve.add_argument("--no-background", action="store_true")
    serve.add_argument("--ssl", action="store_true", help="serve HTTPS with a self-signed LAN certificate")
    serve.add_argument("--cert", default=None)
    serve.add_argument("--key", default=None)

    en = sub.add_parser("enroll-voice", help="enroll a person from a clean voice clip")
    en.add_argument("name")
    en.add_argument("audio")
    en.add_argument("--relation", default="")
    en.add_argument("--person-id", default=None)

    ef = sub.add_parser("enroll-face", help="enroll a person from a photo")
    ef.add_argument("name")
    ef.add_argument("image")
    ef.add_argument("--relation", default="")
    ef.add_argument("--person-id", default=None)

    cap = sub.add_parser("capture", help="store an audio/photo file as a capture")
    cap.add_argument("file")
    cap.add_argument("--modality", choices=["audio", "photo"], required=True)
    cap.add_argument("--captured-at", default=None)
    cap.add_argument("--device", default="cli")

    ask = sub.add_parser("ask", help="ask a memory question")
    ask.add_argument("question")

    sub.add_parser("tasks", help="list reminders")
    sub.add_parser("tick", help="deliver due reminders once")
    sub.add_parser("health", help="print module and job status")
    sub.add_parser("process", help="run all queued background jobs once, then exit")
    bk = sub.add_parser("backup", help="write a consistent SQLite backup of the database")
    bk.add_argument("--out", default=None, help="target .db file (default: data/backups/)")

    args = parser.parse_args(argv)

    from .service import ComemService

    if args.cmd == "serve":
        import uvicorn

        from .api import create_app

        svc = ComemService(args.config, start_background=not args.no_background)
        host = args.host or svc.cfg.server.get("host", "127.0.0.1")
        port = args.port or int(svc.cfg.server.get("port", 8770))
        ssl_kwargs: dict = {}
        if args.ssl or (args.cert and args.key):
            from .tls import ensure_cert
            if args.cert and args.key:
                cert, key = Path(args.cert), Path(args.key)
            else:
                cert, key = ensure_cert(Path(svc.cfg.data_dir) / "certs")
            ssl_kwargs = {"ssl_certfile": str(cert), "ssl_keyfile": str(key)}
            svc.cfg.data.setdefault("server", {})["tls"] = True
            svc.cfg.data["server"]["port"] = port
            if host == "127.0.0.1":
                host = "0.0.0.0"
        try:
            uvicorn.run(create_app(svc), host=host, port=port, log_level="info", **ssl_kwargs)
        finally:
            svc.stop()
        return 0

    svc = ComemService(args.config, start_background=False)
    try:
        if args.cmd == "init":
            _print({"ok": True, "db": str(svc.cfg.db_path),
                    "admin_file": str(svc.cfg.data_dir / "admin_credentials.txt")})
        elif args.cmd == "health":
            _print(svc.health())
        elif args.cmd == "enroll-voice":
            result = svc.voice.enroll(args.name, args.relation, args.audio)
            external = result.get("person_id") or result.get("id")
            person = svc.registry.create_person(args.name, args.relation)
            if external:
                svc.registry.link(person["person_id"], "voice", external, external_label=args.name,
                                  status="confirmed", actor="cli")
            _print({"voice": result, "person": person})
        elif args.cmd == "enroll-face":
            result = svc.face.enroll(args.image, args.name, args.relation)
            external = result.get("person_id")
            person = svc.registry.create_person(args.name, args.relation)
            if external:
                svc.registry.link(person["person_id"], "face", external, external_label=args.name,
                                  status="confirmed", actor="cli")
            _print({"face": result, "person": person})
        elif args.cmd == "capture":
            path = Path(args.file)
            env = svc.capture(device_id=args.device, modality=args.modality, filename=path.name,
                              data=path.read_bytes(),
                              captured_at=args.captured_at or iso(utc_now().astimezone(svc.assistant.tz)))
            _print(env)
        elif args.cmd == "ask":
            _print(svc.assistant.ask(args.question))
        elif args.cmd == "tasks":
            _print(svc.reminders.list_tasks())
        elif args.cmd == "tick":
            _print(svc.reminders.deliver_due())
        elif args.cmd == "process":
            from . import jobs as jobmod

            done = []
            while True:
                job = jobmod.claim_next(svc.store, "cli-worker")
                if not job:
                    break
                svc.pool._run(job)
                row = svc.store.one("SELECT status, error FROM jobs WHERE job_id=?", (job["job_id"],))
                done.append({"job": job["job_type"], "status": row["status"], "error": row["error"]})
            _print(done)
        elif args.cmd == "backup":
            import sqlite3

            target = Path(args.out) if args.out else (
                svc.cfg.data_dir / "backups" /
                f"comem_{utc_now().strftime('%Y%m%d_%H%M%S')}.db")
            target.parent.mkdir(parents=True, exist_ok=True)
            src = sqlite3.connect(svc.cfg.db_path)
            dst = sqlite3.connect(target)
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
            _print({"ok": True, "backup": str(target), "bytes": target.stat().st_size,
                    "note": "media files are not included; copy data/media separately"})
        else:
            parser.error("unknown command")
    finally:
        svc.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
