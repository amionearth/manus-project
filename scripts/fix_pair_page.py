"""One-off repair for comem/ui/pair.html: credential kept in the global used by upload()."""
from pathlib import Path

p = Path(__file__).resolve().parents[1] / "comem" / "ui" / "pair.html"
s = p.read_text(encoding="utf-8")

s = s.replace(
    "let device = null; try { device = saved ? JSON.parse(saved) : null; } catch (e) { device = null; }",
    "let device = null; try { device = saved ? JSON.parse(saved) : null; } catch (e) { device = null; }",
)
marker = "  async function startCapture(cred) {\n"
if marker in s and "device = cred;" not in s:
    s = s.replace(marker, marker + "    device = cred;  // upload() reads the token from here\n")

import re

s = re.sub(r'\$\("voiceBtn"\)\.textContent = "[^"]*Recording[^"]*";',
           '$("voiceBtn").textContent = "\u25cf Recording\u2026 release to send";', s)
s = s.replace("\ufffd", "")

p.write_text(s, encoding="utf-8")
print("device=cred:", "device = cred;" in s)
print("bad chars:", s.count("\ufffd"))
