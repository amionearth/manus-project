from __future__ import annotations
import json, os, sys, time
from pathlib import Path
from urllib.request import urlopen

seconds = int(sys.argv[sys.argv.index("--seconds") + 1]) if "--seconds" in sys.argv else 30
raw = os.environ.get("COMEM_DATA_DIR", "%LOCALAPPDATA%\\Cognimemory\\data")
data_dir = Path(os.path.expandvars(raw))
status = data_dir / "tunnel-status.json"
end = time.time() + seconds
while time.time() < end:
    try:
        item = json.loads(status.read_text(encoding="utf-8"))
        if item.get("public_url"):
            print(f"Cloudflare tunnel: {item.get('state')} | {item.get('public_url')} | mode={item.get('mode')}")
            if item.get("mode") == "quick":
                print("Quick Tunnel is temporary and its URL may change after a restart.")
            sys.exit(0)
    except (OSError, ValueError):
        pass
    time.sleep(2)
print("Cloudflare tunnel is not connected yet. Local Cognimemory remains available at http://localhost:3000.")
sys.exit(1)
