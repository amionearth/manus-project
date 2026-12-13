from __future__ import annotations

import argparse
import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def main() -> int:
    parser = argparse.ArgumentParser(description="Ask the local memory_core API a question.")
    parser.add_argument("question", nargs="+", help="question text")
    parser.add_argument("--api", default="http://127.0.0.1:8765/query", help="local query endpoint")
    parser.add_argument("--now", help="optional ISO timestamp used for temporal queries")
    args = parser.parse_args()
    body = {"text": " ".join(args.question)}
    if args.now:
        body["now"] = args.now
    request = Request(
        args.api,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=180) as response:
            result = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        print(exc.read().decode("utf-8", errors="replace"))
        return 1
    except (URLError, TimeoutError) as exc:
        print(f"Could not reach the local API at {args.api}: {exc}")
        return 1
    print("Spoken response:")
    print(result.get("spoken", ""))
    print("\nDetailed response:")
    print(json.dumps(result.get("detail", result), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
