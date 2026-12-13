# Open issues (ranked)

1. **JSON task extraction 1/3** — the brain returns valid JSON but sets `person`
   to null for "Nik" and "Ami". Severity: medium (reminders extraction).
   Mitigation: keep structured extraction deterministic in memory_core; report
   the measured weakness instead of tuning the test.
2. **Malayalam and mixed-language understanding 0/1** — brain abstains in
   English on a Malayalam question and garbles mixed input. Severity: medium.
   Needs a multilingual model benchmark before adoption.
3. **Large required models not tested** — LFM2.5-VL-1.6B, VL-1.6B-Extract,
   LFM2-2.6B-Transcript, LFM2.5-8B-A1B are not downloaded on this 13.8 GB
   machine. Severity: medium; the Model Manager reports them as not installed.
4. **GGUF/llama.cpp runtime unavailable** — no Windows cp312 wheel, no MSVC.
   Quantized CPU inference is therefore not benchmarked. Severity: low on this
   machine, high for low-end targets.
5. **Full verification phases C–O not executed** — voice/face contracts, phone
   gateway, tunnel, deletion manifest, backup/restore and soak tests are still
   NOT TESTED in this session. Severity: high for release confidence.
6. **UI redesign** — theme, typography and AI Setup are updated, but the full
   patient/caregiver redesign and MAX overlay from the design brief are not yet
   implemented. Severity: medium (product quality, not correctness).
