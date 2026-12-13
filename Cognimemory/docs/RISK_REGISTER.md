# RISK_REGISTER

| # | Risk | Likelihood | Impact | Mitigation in v1 | Remaining exposure |
| --- | --- | --- | --- | --- | --- |
| R1 | Wrong speaker attributed to a person (voice mismatch) | Medium | High — the patient is told the wrong visitor | Candidate links, caregiver confirmation, per-utterance confidence stored, labels show module names until confirmed | Confirmed-but-wrong links are not re-checked; no periodic re-verification |
| R2 | Assistant states something that was not said | Low | High | Rule-based answers over stored rows; `memory_core` abstains below score 2.0; every answer has claims + citations; contract validation | memory_core's template fallback can be terse; no human review queue |
| R3 | Missed or late reminder | Medium | Medium | Due times stored in UTC + local; grace period (12 h) marks `missed`; delivery log; in-app feed always | Windows toast depends on `winotify` being installed; app must be running for delivery |
| R4 | Medical advice / unsafe automation | Low | High | Medication commitments from speech become `needs_scheduling`, never auto-delivered; patient screen says "not a medical device" | A family member can still create a medical task manually (intended, human decision) |
| R5 | Data loss (disk failure, crash) | Medium | High | WAL, capture-before-AI, checkpoints, `comem backup` | Backups are manual; media not included automatically |
| R6 | Privacy leak on a shared PC | Medium | High | Loopback binding, auth on all personal routes, HttpOnly cookie, no transcript logging | No encryption at rest; `admin_credentials.txt` contains the first password until deleted |
| R7 | Slow processing starves live questions | High (CPU-only) | Medium | Priority queue; `jobs.LIVE` gate stops background inference during a question; live STT path is separate and short | The live gate cannot pre-empt an inference already inside pyannote/torch |
| R8 | Duplicate or conflicting captures | Medium | Low | SHA-256 de-duplication; idempotency keys per job | Near-duplicate (re-encoded) audio is treated as new |
| R9 | Timezone / DST errors | Medium | Medium | Offsets required; parsed-instant comparisons; both UTC and local due forms | A device that sends the wrong offset produces wrong times; no server-side correction |
| R10 | Eval identities leak into production | Medium | Medium | `config.yaml` explicitly points at the evaluation voice DB; README and limitations say so | Operator must change the config and enroll real people |
| R11 | Unauthorized device uploads | Low | Medium | Device key required; key only visible to authenticated caregivers | Key is a bearer secret with no per-device revocation |
| R12 | Face recognition of an unknown person is misidentified | Low | High | Unknown faces stay unnamed; candidate flow; threshold 0.55 + uncertain band | Gallery quality not calibrated on this device |
| R13 | Patient frustration from repeated questions | Medium | Low | Repeat-question detection adds a gentle phrase; answers are short | No caregiver alert on repeated questions yet |
