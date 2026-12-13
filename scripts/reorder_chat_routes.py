from pathlib import Path

p = Path(__file__).resolve().parents[1] / "comem" / "api.py"
s = p.read_text(encoding="utf-8")
start = s.index('    @app.post("/api/chat/voice")')
end = s.index('    @app.get("/api/chat/{session_id}")')
block = s[start:end]
s = s[:start] + s[end:]
anchor = '    @app.get("/api/chat/{session_id}")'
s = s.replace(anchor, block + anchor, 1)
p.write_text(s, encoding="utf-8")
print("moved voice route above dynamic route")
