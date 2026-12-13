# `voice_labeler/pipeline.py` (555 lines)

**Purpose:** the orchestrator. One class, `VoiceLabeler`, which owns the config, the database, the models, the embedder and the matcher, and exposes the module's public API: `enroll`, `process_audio`, `render_transcript`, `rename_person`, `delete_person`, `list_people`, `calibrate`, `preload`.

**Imports and why:**
- `json` — writing the transcript.
- `logging` — the module logger and its two handlers.
- `threading` — the `threading.Event` type used for cancellation.
- `time` — `perf_counter` for the per-stage timings.
- `datetime`, `timezone` — UTC timestamps and the local-time output file name.
- `Path` — file paths.
- `typing.Any` — the audio dict.
- `numpy` — the audio arrays and the calibrate maths.
- The module's own helpers: `audio`, `Config`, `VoiceStore`/`normalize`, `SpeakerEmbedder`, `Matcher`/`display_label`, `ModelManager`, `transcribe`, `build_utterances`/`turns_from_annotation`.

`torch` is imported inside `_audio_dict` (line 106) so that importing the module stays cheap.

**Who calls it:** `cli.py` (every command), `tests/test_integration.py`, `tests/run_eval.py`, `scripts/quick_process.py`.

## Constants and exceptions (lines 40–58)

```
40  VERSION = "0.1"
41  MODULE = "voice_labeler"
44  class CancelledError(RuntimeError):
45      """Raised when a caller cancels processing between stages."""
48  class StageError(RuntimeError):
51      def __init__(self, stage: str, cause: Exception):
52          super().__init__(f"stage '{stage}' failed: {cause!r}")
53          self.stage = stage
54          self.cause = cause
```

- Lines 40–41: the two strings that appear in every transcript (`"module"`, `"version"`). `VERSION` is also re-exported by `__init__.py`.
- Lines 44–45: a dedicated exception so a caller can tell "the user stopped it" from "it broke" — the CLI turns it into exit code 130.
- Lines 48–54: carries the stage name and the original exception. `{cause!r}` puts the exception **type** in the message, which is what makes `error: stage 'diarization' failed: ConnectionError(...)` recognisable in the failure guide.

```
57  def _now_iso() -> str:
58      return datetime.now(timezone.utc).isoformat(timespec="seconds")
```

UTC ISO-8601. **Dead code:** nothing calls it (the database has its own `utcnow()`).

## `_setup_logging(cfg)` (lines 61–79)

```
61  def _setup_logging(cfg: Config) -> None:
62      level = getattr(logging, str(cfg.get("logging.level", "INFO")).upper(), logging.INFO)
63      root = logging.getLogger("voice_labeler")
64      if root.handlers:
65          root.setLevel(level)
66          return
68      fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S")
69      stream = logging.StreamHandler()
70      stream.setFormatter(fmt)
71      root.addHandler(stream)
72      log_file = cfg.get("logging.file")
73      if log_file:
74          try:
75              fh = logging.FileHandler(cfg.path("logging.file"), encoding="utf-8")
76              fh.setFormatter(fmt)
77              root.addHandler(fh)
78          except OSError as exc:
79              root.warning("cannot open log file: %s", exc)
```

- Line 62: an unknown level name falls back to `INFO` instead of raising.
- Lines 64–66: **idempotent** — the second `VoiceLabeler` in a process does not add a second handler (which would duplicate every line). It only updates the level.
- Line 68: `%(asctime)s` with a `%H:%M:%S` format, so log lines look like `22:21:28 INFO    voice_labeler: ...`.
- Lines 69–71: console output, which is how the CLI shows progress.
- Lines 73–79: the file handler, wrapped so that a bad path is a warning rather than a crash. **Issue I-7:** the warning goes only to the console; the caller is never told that logging to file is off.

## `class VoiceLabeler`

### `__init__` (lines 83–91)

```
83  def __init__(self, config_path: str | Path | None = None):
84      self.cfg = Config.load(config_path)
85      _setup_logging(self.cfg)
86      self.store = VoiceStore(self.cfg.path("storage.db_path"))
87      self.models = ModelManager.get(self.cfg)
88      self.embedder = SpeakerEmbedder(self.cfg, self.models)
89      self.matcher = Matcher(self.cfg, self.store)
90      self.last_json_path: Path | None = None
91      log.info("voice_labeler %s ready (db=%s)", VERSION, self.store.db_path)
```

- Line 84: `None` means "use the default config" (see `config.default_config_path`).
- Line 86: opening the store **creates the database and its folder** if they do not exist — a constructor with a side effect, which is worth knowing when testing.
- Line 87: shares the process-wide models; no model is loaded yet.
- Line 90: the path of the last transcript, so a CLI or UI can find the file without guessing the timestamped name.

**Measured:** the constructor itself takes a fraction of a second; the 18–21 s of model loading happens on first use.

### `preload()` (lines 94–96)

```
94  def preload(self) -> dict[str, float]:
96      return self.models.preload()
```

A thin pass-through so callers do not need the `models` attribute.

### `_check_cancel(cancel_event, stage)` (lines 98–102)

```
98  @staticmethod
99  def _check_cancel(cancel_event, stage: str) -> None:
100     if cancel_event is not None and cancel_event.is_set():
101         log.warning("cancelled before stage '%s'", stage)
102         raise CancelledError(f"cancelled before stage '{stage}'")
```

Called before each expensive stage. Because it is only called **between** stages, a cancellation can take up to one stage (here up to ~70 s of diarization) to take effect — documented in MODULE_DOCS section 13.4.

### `_audio_dict(audio, sr)` (lines 104–108)

```
104 @staticmethod
105 def _audio_dict(audio, sr) -> dict[str, Any]:
106     import torch
108     return {"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": sr}
```

Builds the in-memory file format that both pyannote and faster-whisper accept: a 2-D tensor `(1, samples)` plus the sample rate. `unsqueeze(0)` adds the channel dimension; the waveform is mono, so it is `(1, N)`. This avoids writing a temporary WAV for every embedding call.

### `_crop_to_speech(audio, sr, segments)` (lines 110–114)

```
110 def _crop_to_speech(self, audio, sr, segments) -> np.ndarray:
111     if not segments:
112         return audio
113     pieces = [audio[int(s["start"] * sr): int(s["end"] * sr)] for s in segments]
114     return np.concatenate(pieces) if pieces else audio
```

Concatenates only the speech regions, so the enrolment voiceprint is not diluted by silence. Line 111 returns the input untouched when the VAD found nothing (which `enroll` rejects anyway). **Subtlety:** the pieces are joined end to end, which slightly changes the prosody at the joins; for an *average* embedding this is harmless.

## `enroll(name, relation, audio_path)` (lines 117–161)

```
117 def enroll(self, name: str, relation: str, audio_path) -> dict:
118     name = (name or "").strip()
119     relation = (relation or "").strip() or ("self" if name.lower() == "ami" else "")
120     if not name:
121         raise ValueError("name is required")
122     path = Path(audio_path)
123     t0 = time.perf_counter()
124     audio, sr = audio_mod.load_audio(path)
125     duration = len(audio) / sr
126     vad_cfg = self.cfg.data["vad"]
127     speech = audio_mod.detect_speech(audio, sr, vad_cfg)
128     speech_s = audio_mod.total_speech_s(speech)
129     log.info("enroll: %.1fs audio, %.1fs speech detected", duration, speech_s)
```

- Line 118: trimming protects the slug and the display label from stray spaces.
- Line 119: **the hard-coded "ami" shortcut** (issue I-2). An empty relation becomes `self` only for the user's own name.
- Lines 120–121: the only required input is a name.
- Lines 124–128: the same loading and VAD as `process_audio`, so an enrolment clip is measured in the same way. Real log line: `enroll: 18.3s audio, 16.6s speech detected`.

```
130     if speech_s < 2.0:
131         raise ValueError(f"only {speech_s:.1f}s of speech in {path.name}; record a clean 20-30s clip")
133     if speech_s < 10.0:
134         log.warning("enroll: only %.1fs of speech (20-30s recommended)", speech_s)
136     clean = self._crop_to_speech(audio, sr, speech)
137     embedding = self.embedder.embed_whole(self._audio_dict(clean, sr))
```

- Lines 130–132: a hard floor of 2 s, with a message that tells the user what to do. Below that, a voiceprint is noise.
- Lines 133–134: between 2 and 10 s it proceeds but warns — the 20–30 s recommendation is not enforced, because the user may not have a longer clip.
- Lines 136–137: speech-only audio → one voiceprint for the whole clip.

```
140     person = self.store.find_person_by_name(name)
141     if person:
142         person_id = person["person_id"]
143         self.store.rename_person(person_id, name, relation)
144         log.info("enroll: adding voiceprint to existing person %s", person_id)
145     else:
146         person_id = self.store.add_person(name=name, relation=relation, kind="known")
147         log.info("enroll: new person %s", person_id)
148     self.store.add_voiceprint(person_id, embedding, source=str(path), quality=speech_s)
```

- Line 140: enrolment is **idempotent by name**: enrolling "ami" again adds a second voiceprint to the same person instead of creating `p_ami_2`. The name is matched case-insensitively.
- Line 143: also refreshes the relation and forces `kind='known'` — so enrolling over an unknown voice converts it.
- Line 148: `source` records the file path (useful when auditing where a voiceprint came from) and `quality` records the seconds of speech.

```
150     elapsed = time.perf_counter() - t0
152     return {
153         "person_id": person_id, "name": name, "relation": relation,
156         "display_label": display_label(name, relation),
157         "speech_s": round(speech_s, 2),
158         "n_voiceprints": self.store.count_voiceprints(person_id),
159         "embedding_model": self.models.embedding_model_name,
160         "enroll_s": round(elapsed, 2),
161     }
```

The eight fields documented in MODULE_DOCS 3.7. `embedding_model` reports which model actually loaded (primary or fallback). **Measured: 23.48 s** for the 18.3 s clip including the first embedding-model load, **15.9 s** for the second.

**Exceptions:** `FileNotFoundError` from loading, `ValueError` for the two validation cases, whatever pyannote raises while embedding.

## `process_audio(audio_path, captured_at=None, cancel_event=None, output_path=None)` (lines 164–276)

The main entry point. Six stages, each timed, with cancellation checks between them.

```
164 def process_audio(self, audio_path, captured_at=None, cancel_event=None, output_path=None) -> dict:
171     path = Path(audio_path)
172     if not path.exists():
173         raise FileNotFoundError(f"audio file not found: {path}")
174     t_start = time.perf_counter()
175     errors: list[dict] = []
176     timings = {"vad_s": 0.0, "diarization_s": 0.0, "stt_s": 0.0, "matching_s": 0.0}
177     log.info("process: %s", path.name)
```

- Lines 172–173: fail fast, before any model is touched.
- Line 174: one clock for the whole run, used for `realtime_factor`.
- Line 176: all four stage timings pre-filled with 0.0, so a stage that is skipped (for example on silence) still has a key — that is why the contract always has the same shape.

### Stage 1 — load (lines 179–187)

```
180     t0 = time.perf_counter()
181     try:
182         sha = audio_mod.sha256_file(path)
183         audio, sr = audio_mod.load_audio(path)
184         duration = len(audio) / sr
185     except Exception as exc:  # noqa: BLE001
186         raise StageError("load", exc) from exc
187     log.info("stage load: %.2fs (duration %.2fs, sha %s...)", ..., sha[:12])
```

Hash first, then decode. Both failures become `StageError("load")` with the cause attached (`from exc` keeps the traceback). The log line prints only the first 12 hex characters of the hash, enough to recognise a file in a log without filling it with 64 characters. **Measured 1.9–2.2 s.**

### Stage 2 — VAD (lines 189–204)

```
190     t0 = time.perf_counter()
191     try:
192         speech = audio_mod.detect_speech(audio, sr, self.cfg.data["vad"])
193         speech_s = audio_mod.total_speech_s(speech)
194     except Exception as exc:
195         raise StageError("vad", exc) from exc
196     timings["vad_s"] = round(time.perf_counter() - t0, 3)
199     if speech_s < 0.3:
201         log.info("process: no speech found, skipping diarization/stt")
202         result = self._empty_result(path, captured_at, duration, sha, timings, t_start)
203         self._save(result, path, output_path)
204         return result
```

- Line 192: the whole `vad` group is passed as a dict, because `audio.detect_speech` expects the raw settings.
- Lines 199–204: **the silence shortcut.** 0.3 s is the threshold below which nothing worth transcribing exists. No model is loaded, the JSON is still written (with empty lists), and the run ends. Measured: RTF 0.01 on the 4 s silence clip.
- Note that `timings["diarization_s"]` stays 0.0 here, which `test_integration.py:41` asserts explicitly.

### Stage 3 — diarization (lines 205–219)

```
205     self._check_cancel(cancel_event, "diarization")
208     t0 = time.perf_counter()
209     try:
210         regular, exclusive = self._diarize(audio, sr)
211     except Exception as exc:
212         raise StageError("diarization", exc) from exc
213     timings["diarization_s"] = round(time.perf_counter() - t0, 3)
214     speakers_found = sorted({t[2] for t in regular})
215     log.info("stage diarization: %.2fs (%d turns, %d speakers: %s)", ...)
219     self._check_cancel(cancel_event, "stt")
```

Two lists come back: `regular` (may contain simultaneous speakers) and `exclusive` (one speaker per instant). Line 214 derives the speaker count from `regular` by collecting distinct labels into a set — this is the number reported in the log and in the failure guide. **Measured 62–72 s.**

### Stage 4 — STT (lines 221–232)

```
221     t0 = time.perf_counter()
223     stt: dict = {"words": [], "text": "", "language": None}
224     try:
225         stt = transcribe(self.models.whisper(), audio, self.cfg)
226     except Exception as exc:
228         log.error("stage stt failed: %r", exc)
229         errors.append({"stage": "stt", "error": repr(exc)})
230     timings["stt_s"] = round(time.perf_counter() - t0, 3)
232     self._check_cancel(cancel_event, "matching")
```

- Line 223: a safe default, so the code below works even after a failure.
- Lines 226–229: **the deliberate non-fatal path.** `repr(exc)` is stored rather than a message, because the type name is the most useful part. The comment in the code says why: a transcription failure must not lose the speaker information.
- **Measured 17.9–19.7 s.**

### Stage 5 — embeddings and matching (lines 234–242)

```
235     t0 = time.perf_counter()
236     try:
237         speakers = self._match_speakers(regular, speech, audio, sr)
238     except Exception as exc:
239         raise StageError("matching", exc) from exc
240     timings["matching_s"] = round(time.perf_counter() - t0, 3)
242     self._check_cancel(cancel_event, "utterances")
```

Unlike STT, a matching failure **is** fatal: without speaker labels the transcript would be misleading, so the caller gets an exception rather than a half-truth. **Measured 2.1–4.5 s.**

### Stage 6 — sentences (lines 244–251)

```
245     status_by_key = {s["speaker_key"]: s for s in speakers}
246     try:
247         utterances = build_utterances(stt["words"], exclusive, regular, status_by_key, self.cfg)
248     except Exception as exc:
249         log.error("stage utterances failed: %r", exc)
250         errors.append({"stage": "utterances", "error": repr(exc)})
251         utterances = []
```

Line 245 turns the speaker list into a lookup by `speaker_key`, which is exactly what `build_utterances` needs to attach `person_id` and `display_label`. Non-fatal, like STT.

### Assemble and save (lines 253–276)

```
253     elapsed = time.perf_counter() - t_start
254     result = {
255         "module": MODULE, "version": VERSION,
257         "source": {"audio_path": str(path.resolve()), "captured_at": captured_at,
260                    "duration_s": round(duration, 3), "sha256": sha},
263         "speakers": speakers, "utterances": utterances,
265         "timings": {**timings, "realtime_factor": round(elapsed / duration, 3) if duration > 0 else 0.0},
269         "errors": errors,
270     }
275     self._save(result, path, output_path)
276     return result
```

Line 258 stores the **absolute** path (`.resolve()`), which is the contract other modules rely on. Line 267 guards against a zero-length file. The same dict is both returned and saved, so a caller can use it without reading the file back.

**Return:** the transcript dict (MODULE_DOCS 3.2). **Side effects:** loads models, writes a voiceprint for every unknown voice, writes the JSON. **Exceptions:** `FileNotFoundError`, `StageError`, `CancelledError`.

## `_match_speakers(regular, speech, audio, sr)` (lines 278–314)

```
278 def _match_speakers(self, regular, speech, audio, sr) -> list[dict]:
279     all_segments = [(t[0], t[1]) for t in regular]
280     by_speaker: dict[str, list[tuple[float, float]]] = {}
281     for s, e, label in regular:
282         by_speaker.setdefault(label, []).append((s, e))
284     speakers: list[dict] = []
285     for key in sorted(by_speaker, key=lambda k: min(s for s, _ in by_speaker[k])):
```

- Lines 280–282: groups the turns by speaker label — the "combine ALL segments of one speaker" rule.
- Line 285: sorts speakers by **when they first spoke**, not alphabetically, so `SPEAKER_01` may appear before `SPEAKER_00` if that person spoke first. This makes the output read in conversation order.

```
286         segments = by_speaker[key]
288         speech_s = audio_mod.total_speech_s(
289             [{"start": s, "end": e} for s, e in segments if self._vad_agrees(s, e, speech)]
290         )
291         embedding, used_s = self.embedder.embed_speaker(self._audio_dict(audio, sr), segments, all_segments)
294         match = self.matcher.match(embedding, speech_s if speech_s > 0 else used_s)
```

- Lines 288–290: counts only the speech the VAD also considers speech — this is what `total_speech_s` in the output reports, and it is the number compared with `matching.min_speech_s`.
- Line 291: the voiceprint, built only from non-overlapping segments, plus how many seconds it actually used.
- Line 294: **the fallback logic** — if the VAD-based count is zero (the diarizer found speech the VAD did not), use the seconds that actually went into the voiceprint. Without this, such a speaker would always be "uncertain".

```
295         if match["status"] == "identified" and match["person_id"]:
296             self.matcher.maybe_adapt(match["person_id"], match["match_score"], embedding)
297         speakers.append({
299             "speaker_key": key, "person_id": match["person_id"], "name": match["name"],
303             "relation": match["relation"], "display_label": match["display_label"],
305             "status": match["status"], "match_score": round(float(match["match_score"]), 4),
306             "best_guess": match["best_guess"],
307             "total_speech_s": round(float(speech_s if speech_s > 0 else used_s), 3),
309         })
```

- Lines 295–296: the adaptive update is only attempted for a confident, named match — and `maybe_adapt` itself checks the switch and the 0.90 score.
- Lines 297–309: the nine speaker fields of the contract. `total_speech_s` uses the same value the matcher was given, so the reported number and the decision always agree.

**Measured log lines from the real run:** `speaker SPEAKER_00 -> ami [identified] score=0.937 speech=12.8s` and `speaker SPEAKER_01 -> nik (friend of ami) [identified] score=0.875 speech=14.6s`.

## `_diarize(audio, sr)` (lines 317–354)

```
325     pipeline = self.models.pipeline()
326     audio_dict = self._audio_dict(audio, sr)
327     kwargs: dict[str, Any] = {}
328     if self.cfg.get("diarization.min_speakers"):
329         kwargs["min_speakers"] = int(self.cfg.get("diarization.min_speakers"))
330     if self.cfg.get("diarization.max_speakers"):
331         kwargs["max_speakers"] = int(self.cfg.get("diarization.max_speakers"))
333     output = pipeline(audio_dict, **kwargs)
334     regular = turns_from_annotation(output.speaker_diarization)
```

- Lines 328–331: `min_speakers`/`max_speakers` are only passed when set (truthiness test, so `0` would also be ignored — harmless).
- Line 333: the actual diarization call. Its output object has `.speaker_diarization` and, in this pyannote version, `.exclusive_speaker_diarization` (verified with `scripts/probe_api.py`).

```
336     if (self.cfg.get("diarization.split_single_speaker", True)
337         and len({t[2] for t in regular}) == 1
339         and "num_speakers" not in kwargs):
341         estimate = self._estimate_speaker_count(audio_dict, regular)
342         if estimate > 1:
344             retry = dict(kwargs)
345             retry["num_speakers"] = estimate
346             output = pipeline(audio_dict, **retry)
347             regular = turns_from_annotation(output.speaker_diarization)
```

- Lines 336–339: **three conditions**: the switch is on, the pipeline found exactly one speaker, and the caller did not already force a count.
- Lines 341–347: if the voiceprint clustering thinks there are more, re-run the whole pipeline with `num_speakers=k`. This doubles the diarization time (the reason RTF rises to ~3.5 on such clips) but took the two-speaker turns clip from 55 % to 92 % correct. **Issue I-3:** it never fires when the pipeline says 2 and there are 3 — exactly the local-TTS failure.

```
349     exclusive_ann = getattr(output, "exclusive_speaker_diarization", None)
350     if self.cfg.get("diarization.use_exclusive", True) and exclusive_ann is not None:
351         exclusive = turns_from_annotation(exclusive_ann)
352     else:
353         exclusive = regular
354     return regular, exclusive
```

The exclusive output is used for sentence labelling when available; otherwise the regular turns are used for both roles. `getattr(..., None)` means an older pyannote that lacks the attribute simply falls back.

## `_estimate_speaker_count(audio_dict, regular)` (lines 356–400)

```
358     min_turn = float(self.cfg.get("diarization.split_min_turn_s", 0.8))
359     threshold = float(self.cfg.get("diarization.split_similarity_threshold", 0.30))
360     min_speech = float(self.cfg.get("diarization.split_min_cluster_speech_s", 2.0))
361     max_speakers = int(self.cfg.get("diarization.max_speakers_auto", 4))
363     turns = [(s, e) for s, e, _ in regular if e - s >= min_turn]
364     if len(turns) < 3:
365         return 1
```

- Line 363: only turns long enough to give a reliable voiceprint.
- Lines 364–365: with fewer than three turns, clustering is meaningless, so the answer is "one speaker".

```
366     try:
367         vecs = np.stack([self.embedder._embed_segment(audio_dict, s, e) for s, e in turns])
368     except Exception as exc:
369         log.warning("speaker-count estimate failed: %r", exc)
370         return 1
371     vecs = np.stack([normalize(v) for v in vecs])
372     from scipy.cluster.hierarchy import fcluster, linkage
373     from scipy.spatial.distance import pdist
375     distances = pdist(vecs, metric="cosine")
376     if distances.size == 0:
377         return 1
378     labels = fcluster(linkage(distances, method="average"), t=1.0 - threshold, criterion="distance")
```

- Line 367: calls a **private** method of the embedder (issue I-4).
- Lines 368–370: a failure here is not fatal — the module keeps the pipeline's original answer.
- Line 375: pairwise cosine distances.
- Line 378: average-linkage hierarchical clustering, cut at distance `1 − 0.30 = 0.70`, i.e. two turns are the same person if their cosine similarity is at least 0.30.

```
379     clusters: dict[int, list[int]] = {}
380     for idx, label in enumerate(labels):
381         clusters.setdefault(int(label), []).append(idx)
382     valid = {k: idxs for k, idxs in clusters.items()
383              if sum(turns[i][1] - turns[i][0] for i in idxs) >= min_speech}
388     centroids = {k: normalize(vecs[idxs].mean(axis=0)) for k, idxs in valid.items()}
389     keys = list(centroids)
390     for i, a in enumerate(keys):
391         for b in keys[i + 1:]:
392             if float(np.dot(centroids[a], centroids[b])) >= threshold:
393                 log.info("speaker-count estimate: clusters %s/%s too similar; keeping %d", ...)
394                 valid.pop(b, None)
395     count = len(valid)
400     return min(max(count, 1), max_speakers)
```

- Lines 382–384: a cluster needs at least 2 s of speech in total — this is what stops a cough becoming a person.
- Lines 388–394: the guard against **prosody splitting**: if two cluster centroids are still 0.30 similar, they are probably one person with a varied voice, so the smaller is dropped.
- Line 400: clamped to `[1, max_speakers_auto]`, so the pipeline is never asked for 0 or 20 speakers.

**Weakness:** the thresholds are absolute cosine values taken from the older synthetic voices; a different embedding model or very different audio would need new values.

## `_vad_agrees(start, end, speech)` (lines 402–407)

```
402 @staticmethod
403 def _vad_agrees(start: float, end: float, speech: list[dict]) -> bool:
404     for seg in speech:
405         if min(end, seg["end"]) - max(start, seg["start"]) > 0.1:
406             return True
407     return False
```

True if at least **0.1 s** (hard-coded) of the diarizer's turn is also marked as speech by the VAD. Used only to compute `total_speech_s` for matching.

## `_empty_result(...)` (lines 409–424)

```
409 def _empty_result(self, path, captured_at, duration, sha, timings, t_start) -> dict:
410     elapsed = time.perf_counter() - t_start
411     return {
412         "module": MODULE, "version": VERSION,
414         "source": {"audio_path": str(path.resolve()), "captured_at": captured_at,
417                    "duration_s": round(duration, 3), "sha256": sha},
420         "speakers": [], "utterances": [],
422         "timings": {**timings, "realtime_factor": round(elapsed / duration, 3) if duration else 0.0},
423         "errors": [],
424     }
```

The silence result. It deliberately has the **same shape** as a normal transcript, so a caller never has to special-case "no speech". Line 422's `if duration else 0.0` also covers a zero-length file (which the load stage would have produced only if the file decoded to nothing).

## `_save(result, source_path, output_path)` (lines 426–438)

```
426 def _save(self, result, source_path: Path, output_path) -> Path:
427     if output_path is not None:
428         out = Path(output_path)
429     else:
430         out_dir = self.cfg.path("storage.output_dir")
431         stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
432         out = out_dir / f"{source_path.stem}_{stamp}.json"
433     out.parent.mkdir(parents=True, exist_ok=True)
434     with open(out, "w", encoding="utf-8") as fh:
435         json.dump(result, fh, ensure_ascii=False, indent=2)
436     self.last_json_path = out
437     log.info("process: transcript saved to %s", out)
438     return out
```

- Lines 427–432: an explicit path wins; otherwise `<audio name>_<local timestamp>.json` in `storage.output_dir`. **Local time** (line 431) versus UTC everywhere else — documented in MODULE_DOCS 3.5.
- Line 433: creates the output folder, so a fresh install works.
- Line 435: `ensure_ascii=False` keeps accented names readable; `indent=2` makes the file human-diffable.
- Line 436: remembers the path for the CLI's "transcript written to" line.

**Weakness:** two runs on the same file in the same second overwrite each other (the timestamp has one-second resolution).

## `render_transcript(json_path)` (lines 441–472)

```
441 def render_transcript(self, json_path) -> dict:
447     path = Path(json_path)
448     with open(path, "r", encoding="utf-8") as fh:
449         data = json.load(fh)
450     labels: dict[str, dict] = {}
451     for speaker in data.get("speakers", []):
452         pid = speaker.get("person_id")
453         person = self.store.get_person(pid) if pid else None
454         if person:
455             labels[pid] = {
456                 "name": person["name"], "relation": person["relation"],
458                 "display_label": display_label(person["name"], person["relation"]) if person["kind"] == "known" else (person["name"] or "unknown"),
461                 "status": "identified" if person["kind"] == "known" else "unknown",
462             }
463         elif pid:
464             labels[pid] = {"name": "", "relation": "", "display_label": "deleted person", "status": "unknown"}
```

- Lines 451–462: for every speaker with a `person_id`, re-read the person from the **current** database and rebuild the label. This is the "labels are resolved at read time" design: rename once, every old transcript shows the new name.
- Line 463–464: a `person_id` that no longer exists (deleted person) renders as `"deleted person"` — the only signal that data was removed.
- **Issue I-5:** `status` is set from the person's `kind`, so a speaker that was `uncertain` in the original run is presented as `identified` after a rename. The number `match_score` is left as measured, so the two can contradict each other.

```
465     if pid and pid in labels:
466         speaker.update(labels[pid])
467         speaker["status"] = labels[pid]["status"]
468     for utt in data.get("utterances", []):
469         pid = utt.get("person_id")
470         if pid in labels:
471             utt["display_label"] = labels[pid]["display_label"]
472     return data
```

- Line 466: replaces `name`, `relation`, `display_label` and `status` on the speaker entry (line 467 is redundant, since `update` already set it — harmless).
- Lines 468–471: sentences get the new display label; their `person_id` is unchanged. Note that `best_guess` on uncertain speakers is **not** re-resolved.

**Side effects:** reads a file and the database; writes nothing (the caller decides whether to save). **Exceptions:** `FileNotFoundError`, `json.JSONDecodeError`.

## `rename_person(person_id, name, relation)` (lines 475–487)

```
475 def rename_person(self, person_id, name, relation) -> dict:
476     person = self.store.get_person(person_id)
477     if not person:
478         raise KeyError(f"unknown person_id: {person_id}")
479     self.store.rename_person(person_id, name, relation)
480     log.info("renamed %s -> %s (%s)", person_id, name, relation)
481     return {"person_id": person_id, "name": name, "relation": relation,
485             "display_label": display_label(name, relation), "was": person["name"] or person["kind"]}
```

- Lines 476–478: an explicit `KeyError` instead of a silent no-op, so a typo in the CLI is obvious.
- Line 479: the database call that also flips `kind` to `known`.
- Line 486: `"was"` reports the old name, or the old `kind` if the name was empty (`unknown_voice_1`'s name is not empty, so in practice this is the old name).

**Real output** (captured on a throwaway database): `{"person_id": "p_unknown_voice_1", "name": "sarah", "relation": "daughter of ami", "display_label": "sarah (daughter of ami)", "was": "unknown_voice_1"}`.

## `delete_person(person_id)` (lines 489–495)

```
489 def delete_person(self, person_id) -> dict:
490     person = self.store.get_person(person_id)
491     if not person:
492         raise KeyError(f"unknown person_id: {person_id}")
493     self.store.delete_person(person_id)
494     log.info("deleted person %s and all their voiceprints", person_id)
495     return {"person_id": person_id, "deleted": True, "name": person["name"]}
```

Same guard, then the database delete with its `VACUUM`. The person's name is returned so the caller can confirm what was deleted. **What it does not delete:** transcripts, log lines, the enrolment audio file (MODULE_DOCS 7.5). **Real output:** `{"person_id": "p_unknown_voice_1", "deleted": true, "name": "sarah"}`.

## `list_people()` (lines 497–503)

```
497 def list_people(self) -> list[dict]:
498     people = self.store.list_persons()
499     for p in people:
500         p["display_label"] = display_label(p["name"], p["relation"]) if p["kind"] == "known" else p["name"]
503     return people
```

Adds the display label to each row. Unknown voices show their raw name (`unknown_voice_1`) rather than going through `display_label`, which would give `"unknown_voice_1 ()"`.

## `calibrate()` (lines 506–555)

```
506 def calibrate(self) -> dict:
508     prints = self.store.voiceprints()
509     known = [p for p in prints if (self.store.get_person(p["person_id"]) or {}).get("kind") == "known"]
```

- Line 508: every voiceprint in the database.
- Line 509: keeps only prints of **known** people — unknown voices have no second clip to compare with, and including them would inflate the "different speaker" numbers with strangers compared to each other.

```
512     by_person: dict[str, list[np.ndarray]] = {}
513     for p in known:
514         by_person.setdefault(p["person_id"], []).append(normalize(p["embedding"]))
515     pids = list(by_person)
516     for i, pid in enumerate(pids):
517         vecs = by_person[pid]
518         for a in range(len(vecs)):
519             for b in range(a + 1, len(vecs)):
520                 same.append(float(np.dot(vecs[a], vecs[b])))
521         for other in pids[i + 1:]:
522             for va in vecs:
523                 for vb in by_person[other]:
524                     different.append(float(np.dot(va, vb)))
```

- Lines 518–520: every **pair of prints of the same person** → same-speaker similarities. With one print per person this list is empty, which is exactly what the real run showed (`same_speaker: {"n": 0}` plus the note at line 553).
- Lines 521–524: every print of person A against every print of person B, each pair counted once (`pids[i+1:]`).

```
526     def stats(values) -> dict:
527         if not values:
528             return {"n": 0}
529         arr = np.asarray(values)
530         return {"n": len(values), "min": ..., "median": ..., "max": ...}
```

A tiny helper returning counts and the three most useful numbers; an empty list gives just `{"n": 0}` so the output shape stays stable.

```
538     suggestion = None
539     if same and different:
540         suggestion = round((same_stats["min"] + diff_stats["max"]) / 2, 3)
541     report = {
542         "people": len(pids), "voiceprints": len(known),
544         "same_speaker": same_stats, "different_speaker": diff_stats,
546         "current_thresholds": {"identified": ..., "uncertain": ...},
550         "suggested_identified_threshold": suggestion,
551     }
552     if same_stats.get("n") == 0:
553         report["note"] = "enroll at least two clips of the same person to measure same-speaker similarity"
554     return report
```

- Lines 538–540: the midpoint between the **worst same-speaker** score and the **best different-speaker** score — the natural place for a threshold. `None` when either list is empty, because then there is nothing to separate.
- Lines 552–553: the note I actually saw in the real run, which is the honest answer to "why is there no suggestion?".

**Reads:** the whole `voiceprints` table plus one person lookup per print. **Writes:** nothing. **Cost:** negligible at this scale; quadratic in the number of prints.
