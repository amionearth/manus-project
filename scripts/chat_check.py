"""Real end-to-end test of the conversational memory assistant (Ollama + retrieval)."""
import json
import re
import sys
import time

import httpx

BASE = "http://127.0.0.1:8770"
cred = open("data/admin_credentials.txt", encoding="utf-8").read()
user = re.search(r"username[:=]\s*(\S+)", cred).group(1)
pw = re.search(r"password[:=]\s*(\S+)", cred).group(1)
c = httpx.Client(base_url=BASE, timeout=300)
print("login:", c.post("/api/auth/login", json={"username": user, "password": pw}).status_code)
print("llm status:", c.get("/api/llm/status").json())

questions = sys.argv[1:] or ["What did I do recently?", "What did we talk about?"]
session = None
for q in questions:
    t = time.time()
    r = c.post("/api/chat", json={"text": q, "session_id": session})
    if r.status_code != 200:
        print(f"Q: {q}\nFAIL {r.status_code}: {r.text[:300]}")
        continue
    d = r.json()
    session = d["session_id"]
    print(f"\nQ: {q}\nA ({d['llm_model']}, {d['latency_ms']} ms, {d['used_memories']} memories):\n{d['reply']}")
    for cit in d["citations"][:3]:
        print("   cite:", cit["kind"], "|", cit["label"], "|", cit["when"])
    if d.get("llm_error"):
        print("   llm_error:", d["llm_error"])
hist = c.get(f"/api/chat/{session}").json()
print("\nhistory messages:", len(hist["messages"]))
