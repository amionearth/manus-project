# Cognimemory verification report (in progress)

Date: 2026-12-13. This report follows the independent verification brief. It
records only checks actually executed; everything else is marked NOT TESTED
with the reason. Do not read "PASS" as a claim about untested behaviour.

## What was verified now

| Area | Status | Evidence |
|---|---|---|
| Automated test suite (core, API, desktop, models, setup) | VERIFIED — 59 passed | `pytest ... -q` exit 0, 45.5 s, 2026-12-13 08:22 |
| Frozen app imports the model stack | VERIFIED | `COGNIMEMORY_SELF_CHECK` run on installed exe: imports=ok, 4 models detected |
| Liquid model benchmark (real inference) | VERIFIED with measured weaknesses | `reports/model_benchmark.md`: English QA 5/5, abstention 2/2, retrieval 2/2, caption 1/1, PII 4/4, preemption 1/1; JSON extraction 1/3; Malayalam 0/1 |
| Single-instance guard | VERIFIED | test passes when app is closed; second launch exits 0 while first runs (earlier install test) |
| Installer, silent install, data preservation | VERIFIED earlier | `DESKTOP_TEST_REPORT.md`, reinstall exit=0 on 2026-12-13 08:13 |
| AI Setup engine (profiles, budgets, plans, config save/load) | VERIFIED | 6 tests in `tests/test_setup.py` |
| Self-test page (isolated data root) | VERIFIED for environment checks | data folder, disk, ffmpeg, clock PASS; DB/models/brain correctly reported unavailable in isolated root |
| UI builds every page offscreen | VERIFIED | `scripts/ui_smoke.py`: "all pages refreshed without errors" |
| Hardware detection values | VERIFIED on this machine | AMD Ryzen 5 7520U, 13.8 GB RAM, Radeon 610M, 0 GB dedicated VRAM, ~21 GB free disk |

## Not tested (honest)

- Full Phase C–O audit from the verification brief (voice/face module contracts,
  phone gateway, tunnel exposure, deletion manifests, backup/restore, soak,
  role-matrix security tests). NOT TESTED — not run in this session.
- Real iPhone pairing, real speakers, Cloudflare tunnel, listening tests:
  HUMAN-REQUIRED.
- Model transcript 2.6B, VL-1.6B, VL-1.6B-Extract, 8B-A1B: not downloaded or
  tested on this machine (RAM/disk limits).
- llama.cpp/GGUF runtime: not available on this machine.

## How to re-run

```powershell
python verification\tools\verify_all.py
python verification\tools\verify_all.py --with-models   # ~10 minutes
```
