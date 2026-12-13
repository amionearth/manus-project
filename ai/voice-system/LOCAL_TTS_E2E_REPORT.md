# End-to-end test with local models (Kokoro TTS → diarization → STT → TTS read-back)

Everything in this report was executed on the test laptop (Windows, CPU only, no GPU).
No model output was mocked, and no expected answer is fed to any model. The only
pre-written data is the dialogue text I asked the TTS to speak, which is used
afterwards as the answer key to score the pipeline.

**Honest limitation up front:** the "speakers" are three different voices of a
text-to-speech model, not three humans. No human recordings were available on this
machine. The audio is real 24 kHz speech that the diarizer, the embedding model and
Whisper have never seen before, but it is cleaner than a real room recording, so
these numbers are an upper bound on real-world accuracy, not a substitute for a
field test with real people.

## 1. Models used

| Role | Model | Version / settings |
|---|---|---|
| Text-to-speech (test audio + read-back) | `hexgrad/Kokoro-82M` (Apache-2.0) | kokoro 0.9.4, 24 kHz, voices `af_heart`, `am_michael`, `bm_george` |
| Voice activity detection | Silero VAD (bundled with faster-whisper) | ONNX, CPU |
| Speaker diarization | `pyannote/speaker-diarization-community-1` | exclusive diarization output, CPU |
| Speaker embeddings | `pyannote/wespeaker-voxceleb-resnet34-LM` | 256-dim, CPU |
| Speech-to-text | Whisper **small** via faster-whisper 1.2.1 | int8, CPU, word timestamps, language auto (detected `en`) |

Pipeline code: `voice_labeler/` in this folder, config `config_local_test.yaml`
(auto speaker count) and `config_local_test3.yaml` (speaker count forced to 3).
Database for this test: `tests/outputs_local/voice_labeler.db` (separate from the main one).

## 2. Test audio

Generated locally by Kokoro on the CPU; nothing downloaded.

| File | Duration | Content |
|---|---|---|
| `tests/audio_local/enroll_ami.wav` | 18.27 s (16.6 s speech) | ami alone, voice `af_heart` |
| `tests/audio_local/enroll_nik.wav` | 17.23 s (15.7 s speech) | nik alone, voice `am_michael` |
| `tests/audio_local/convo.wav` | 40.30 s (29.86 s speech) | 8 turns: ami, nik alternating, then a **third, never-enrolled voice** (`bm_george`) asks a question, then nik and ami answer |

`convo.wav` sha256 `e94a529a1020aea73d15f2e3a9f6311574b8d4e4ec5d86b78b014b10a89d0b14`.
The exact per-sentence start/end times written by the generator are in
`tests/audio_local/ground_truth.json` (turns separated by 0.6 s of silence).

Enrollment ran through the module's own command, from the 17–18 s clips:
`enroll: 18.3s audio, 16.6s speech detected → p_ami` (23.5 s wall) and
`enroll: 17.2s audio, 15.7s speech detected → p_nik` (15.9 s wall).

## 3. Execution time (CPU, 40.3 s clip)

Measured four times; three runs with the auto speaker count and one with the count forced to 3:

| Run | Load | VAD | Diarization | STT | Matching | Total | RTF | Peak RAM |
|---|---|---|---|---|---|---|---|---|
| auto, run 1 | 1.86 s | 0.47 s | 67.66 s | 18.39 s | 4.53 s | 92.92 s | 2.31 | – |
| auto, run 2 | 2.24 s | 0.46 s | 69.14 s | 18.25 s | 2.22 s | 92.32 s | 2.29 | – |
| auto, run 3 (psutil sampling) | – | 0.41 s | 62.19 s | 17.92 s | 2.15 s | ~91 s | 2.10 | 2263 MB |
| forced 3 speakers | – | 0.48 s | 72.35 s | 19.68 s | 2.79 s | ~97 s | 2.42 | – |

Model loading is included: the diarization pipeline alone takes 18–21 s to load cold
in-process. Diarization is ~70 % of the run time. The three auto runs produced
identical results (same speakers, same scores), so the pipeline is deterministic on
this audio.

## 4. Diarization and speaker identification

Auto speaker count, 12 diarization turns → 14 transcript utterances:

| Detected speaker | Speech | Matched person | Status | Score |
|---|---|---|---|---|
| `SPEAKER_00` | 12.8 s | `p_ami` → "ami" | identified | 0.937 |
| `SPEAKER_01` | 14.6 s | `p_nik` → "nik (friend of ami)" | identified | 0.875 |

Both enrolled people were recognised from their voiceprints alone, with the same
speaker key for every turn each of them spoke — no speaker flapping.

**Mistake (important):** the third voice was **never enrolled**, so it should have
come out as `unknown_voice_1`. The diarizer merged it into `SPEAKER_01` and it was
labelled "nik" with a score of 0.875. So the pipeline did *not* detect that a third
person was present when the speaker count was left automatic.

Forced speaker count (`config_local_test3.yaml`, 3 speakers): the diarizer did split
the third voice into its own cluster `SPEAKER_02`, but the matcher still named it
**nik** with a score of 0.581 — above the 0.42 "identified" threshold. In that run
`SPEAKER_00` (0.942) was also mapped to nik, so two clusters were both called nik.
Two things go wrong here: the stranger's voice is genuinely closer to nik's
(0.581) than the threshold was calibrated for, and one of nik's real sentences
("Yes, it is just past the bakery, on the left") fell into the stranger's cluster.
This is the main weakness this test exposes: **an unknown voice that resembles an
enrolled one gets a name instead of "unknown"**, which is the most dangerous
mistake for the intended use — a false name is worse than "unknown".

## 5. Turn boundaries (detected vs known ground truth)

| Turn | Ground truth | Detected span | Start error | End error | Label given |
|---|---|---|---|---|---|
| 1 ami | 0.50 – 5.12 | 0.00 – 4.58 | −0.50 s | −0.54 s | ami |
| 2 nik | 5.72 – 11.65 | 5.68 – 10.82 | −0.04 s | −0.83 s | nik |
| 3 ami | 12.25 – 16.75 | 12.26 – 16.16 | +0.01 s | −0.59 s | ami |
| 4 nik | 17.35 – 22.05 | 17.38 – 21.26 | +0.03 s | −0.79 s | nik |
| 5 ami | 22.65 – 26.73 | 22.72 – 26.12 | +0.07 s | −0.61 s | ami |
| 6 stranger | 27.33 – 32.28 | 27.30 – 31.60 | −0.03 s | −0.68 s | **nik (wrong)** |
| 7 nik | 32.88 – 36.38 | 33.04 – 35.76 | +0.16 s | −0.62 s | nik |
| 8 ami | 36.98 – 39.70 | 36.96 – 39.16 | −0.02 s | −0.54 s | ami |

Speaker changes are detected to within about ±0.16 s of the true start (one outlier:
the very first turn starts at 0.00 s because the file opens with 0.5 s of silence
that VAD trims). Ends are consistently **0.5–0.8 s early** — the last word of each
turn loses its trailing tail, because the transcript ends at the last Whisper word
timestamp rather than at the end of speech. Nothing was missed *between* turns: every
one of the 8 turns was found, and no turn was merged with its neighbour.

Diarization itself reported 12 turns for 8 spoken turns, because it cuts inside long
sentences at pauses; the utterance builder then re-joined them using the 0.6 s
max-gap rule, which is why the transcript has 14 utterances instead of 8.

## 6. Transcript (Whisper small, real output)

```
[0.00–1.46]   ami: Good morning, Nick.
[1.98–4.58]   ami: I slept well last night and I feel ready for the day.
[5.68–7.04]   nik (friend of ami): That is good to hear.
[7.58–10.82]  nik (friend of ami): Your daughter, Myra, is coming to visit on Sunday afternoon.
[12.26–14.06] ami: Sunday afternoon with Myra.
[14.46–16.16] ami: I should bake the apple cake she likes.
[17.38–18.58] nik (friend of ami): She would love that.
[19.06–21.26] nik (friend of ami): Do you remember what time she usually arrives?
[22.72–26.12] ami: Around two in the afternoon, after her church meeting, I think.
[27.30–30.14] nik (friend of ami): Excuse me, I am looking for the community center.   <-- WRONG SPEAKER (stranger)
[30.66–31.60] nik (friend of ami): Is it on this street?                              <-- WRONG SPEAKER (stranger)
[33.04–35.76] nik (friend of ami): Yes, it is just past the bakery on the left.
[36.96–38.06] ami: Thank you for asking.
[38.48–39.16] ami: Have a good day.
```

Word-level transcription is essentially exact for a synthetic voice: 97 words, no
missing or invented words. The only differences are spellings Whisper chose:
"Nick" for "Nik", "Myra" for "Mira", "center" for "centre". Commas and full stops are
Whisper's own punctuation.

**Scoring:** 14 utterances, **12 correct = 85.7 %**. Both errors are the two
sentences of the unenrolled stranger being given nik's name. Of the 3 sentences the
stranger actually spoke, 2 were wrongly named (67 % false-naming rate on unknown
speech) — note that in the forced-3-speaker run all 3 would have been named nik
(the third sentence landed in the stranger cluster there).

## 7. TTS read-back

`tests/outputs_local/readback.wav` (64.8 s, 24 kHz, 14 utterances) is the transcript
above read aloud by Kokoro on the CPU. Every utterance is announced before it is
spoken, in the enrolled person's own voice:

> "ami says. Good morning, Nick." → "nik (friend of ami) says. That is good to hear." → …

The narrator says exactly what the pipeline produced, including the two wrong
labels, so the read-back is an honest rendering of the transcript, not a corrected one.

## 8. What this test shows, and what it does not

Works, with evidence: local TTS on CPU; real diarization finding both enrolled
speakers with consistent keys; voiceprint matching with high scores (0.94 / 0.88);
speaker-change boundaries within ±0.16 s; accurate word-level transcription; a
usable read-aloud transcript.

Does not work yet: a third, unenrolled speaker is not reported as unknown. It is
either merged into an existing speaker (auto count) or given an existing name
(forced count, score 0.581 > threshold 0.42). For a memory aid, giving a stranger
the wrong name is the failure mode that matters most. The thresholds in `config.yaml`
were calibrated on the earlier test voices (different-speaker similarity ≤ 0.27) and
are too loose for this voice pair; they need re-calibration with real recordings
before deployment, and the "unknown" band should probably be widened rather than
narrowed.

Also unverified: real microphone recordings, background noise, overlapping speech,
accents, and elderly speech — none of that exists in this test set. The earlier
synthetic evaluation (`tests/outputs/eval/report.json`, 80.4 % of 46 utterances)
covers noise, overlap and short clips; this report covers the complete chain with
local models only.

## 9. How to reproduce

```powershell
cd voice-system
# 1. test audio (Kokoro, local CPU)
python -c "..."   # see tests/make_local_tts_audio.py for the exact dialogue
# 2. enroll
.\.venv\Scripts\python.exe -m voice_labeler --config config_local_test.yaml enroll --name ami --relation self --audio tests\audio_local\enroll_ami.wav
.\.venv\Scripts\python.exe -m voice_labeler --config config_local_test.yaml enroll --name nik --relation "friend of ami" --audio tests\audio_local\enroll_nik.wav
# 3. run the pipeline
.\.venv\Scripts\python.exe -m voice_labeler --config config_local_test.yaml process tests\audio_local\convo.wav --captured-at 2026-12-12T22:21:00 --out tests\outputs_local\convo.json
# 4. forced 3 speakers
.\.venv\Scripts\python.exe -m voice_labeler --config config_local_test3.yaml process tests\audio_local\convo.wav --out tests\outputs_local\three\convo3.json
# 5. read the transcript aloud
.\.venv\Scripts\python.exe scripts\tts_local.py --transcript tests\outputs_local\convo.json --out tests\outputs_local\readback.wav
```

Files produced: `tests\outputs_local\convo.json` (transcript contract),
`tests\outputs_local\three\convo3.json` (forced 3 speakers),
`tests\outputs_local\readback.wav`, `tests\audio_local\ground_truth.json`.
