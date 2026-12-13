from pathlib import Path

p = Path("comem/api.py")
s = p.read_text(encoding="utf-8")
start = s.index("# -- device pairing")
end = s.index("# -- capture")
block = s[start:end].replace('need("manage_users")', 'need("pair_devices")')
s = s[:start] + block + s[end:]
p.write_text(s, encoding="utf-8")
print("pair_devices routes:", block.count("pair_devices"), "remaining manage_users:", s.count("manage_users"))
