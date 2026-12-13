"""Demo scenario checks against the running backend (real LLM, real database)."""
import re
import sys

import httpx

BASE = "http://127.0.0.1:8770"

SCENARIOS = [
    ("A memory retrieval", "What did Anu bring when she visited?", ["mango"]),
    ("B family relationship", "Who is Rahul?", ["son"]),
    ("C event retrieval", "What did Rahul tell me on the phone?", ["train", "call", "travel", "function"]),
    ("D missing information", "Did Rahul buy me a new phone?", ["not", "no", "couldn't", "could not", "cannot", "can't", "don't", "didn't"]),
]


def main() -> int:
    c = httpx.Client(base_url=BASE, timeout=300)
    r = c.post("/api/auth/login", json={"username": "lakshmi", "password": "Demo1234!"})
    if r.status_code != 200:
        print("demo login FAILED:", r.status_code, r.text[:200])
        return 1
    print("demo login: 200 (lakshmi, patient)")
    session = None
    failures = 0
    for name, q, expect in SCENARIOS:
        r = c.post("/api/chat", json={"text": q, "session_id": session})
        if r.status_code != 200:
            print(f"{name}: FAIL http {r.status_code} {r.text[:200]}")
            failures += 1
            continue
        d = r.json()
        session = d["session_id"]
        low = d["reply"].lower()
        hit = any(e in low for e in expect)
        print(f"{name}: {'PASS' if hit else 'FAIL'} ({d['llm_model']}, {d['latency_ms']} ms, "
              f"{len(d['citations'])} citations)\n  Q: {q}\n  A: {d['reply']}")
        failures += 0 if hit else 1

    # scenario H: follow-up uses the previous turn
    r = c.post("/api/chat", json={"text": "What did she bring?", "session_id": session})
    d = r.json()
    ok = "mango" in d["reply"].lower()
    print(f"H follow-up: {'PASS' if ok else 'FAIL'} ({d['llm_model']}, {d['latency_ms']} ms)\n  A: {d['reply']}")
    failures += 0 if ok else 1
    print("history length:", len(c.get(f"/api/chat/{session}").json()["messages"]))
    print("FAILURES:", failures)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
