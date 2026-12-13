from __future__ import annotations

import argparse

from .core import MemoryCore


def main() -> None:
    parser = argparse.ArgumentParser(prog="memory_core")
    parser.add_argument("command", choices=["init", "serve"])
    parser.add_argument("--config", default="config.yaml")
    args = parser.parse_args()
    core = MemoryCore(args.config)
    if args.command == "init":
        print(f"Initialized {core.db_path}")
        core.close()
        return
    api_config = dict(core.config.get("api", {}))
    core.close()
    import uvicorn
    api = __import__("memory_core.http_api", fromlist=["create_app"]).create_app(args.config)
    uvicorn.run(api, host=api_config.get("host", "127.0.0.1"), port=int(api_config.get("port", 8765)))


if __name__ == "__main__":
    main()
