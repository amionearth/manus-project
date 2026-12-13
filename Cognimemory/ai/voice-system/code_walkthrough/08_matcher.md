# `voice_labeler/matcher.py` (126 lines)

**Purpose:** the decision layer. Given one speaker's voiceprint and how much speech it represents, decide: `identified` (give the name), `uncertain` (give no name, only a guess), or `unknown` (a stranger, with a persistent id). It also implements the optional adaptive voiceprint update.

**Imports and why:**
- `logging`, `numpy`, `.db.VoiceStore`, `.db.normalize`.

**Who calls it:** `pipeline.py:89` creates it; `pipeline._match_speakers` calls `match` (line 294) and `maybe_adapt` (line 296); `tests/test_unit.py` tests the bands directly.

## `display_label(name, relation)` (lines 25–32)

```
25  def display_label(name: str, relation: str) -> str:
26      name = (name or "").strip()
27      relation = (relation or "").strip()
28      if not name:
29          return "unknown"
30      if not relation or relation.lower() == "self":
31          return name
32      return f"{name} ({relation})"
```

This one function defines what a human reads everywhere: in the transcript, in `list-people`, in the `enroll`/`rename` results and in the TTS read-back.

- Lines 26–27: `(x or "")` tolerates `None`; `.strip()` removes stray spaces from CLI input.
- Lines 28–29: no name → the literal `"unknown"`, so a caller can never render an empty label.
- Lines 30–31: `"self"` is special-cased so the patient's own label is just `"ami"`, not `"ami (self)"`. This is a presentation rule, and the prompt explicitly asked for it.
- Line 32: everything else becomes `"nik (friend of ami)"` — the exact format the prompt asked for.

**Tested:** `tests/test_unit.py:83-86` asserts all three branches.

## `class Matcher`

```
35  class Matcher:
36      def __init__(self, cfg, store: VoiceStore):
37          self.cfg = cfg
38          self.store = store
```

Holds the config (thresholds are read on every call, so a test can change them at run time — `test_unit.py:100` does exactly that) and the database.

### `_person_label(person)` (lines 41–46)

```
41      def _person_label(self, person: dict | None) -> str | None:
42          if not person:
43              return None
44          if person["kind"] == "unknown":
45              return person["name"] or None
46          return display_label(person["name"], person["relation"])
```

The label for `best_guess`. An unknown voice is shown by its raw name (`unknown_voice_1`), a known person by the full `display_label`.

### `_scores(embedding)` (lines 48–59)

```
48      def _scores(self, embedding: np.ndarray) -> list[tuple[str, float, dict]]:
49          scores: list[tuple[str, float, dict]] = []
50          for person_id, centroid in self.store.centroids().items():
51              person = self.store.get_person(person_id)
52              if not person:
53                  continue
54              if centroid.size != embedding.size:
55                  log.warning("skip %s: dimension mismatch %d vs %d", person_id, centroid.size, embedding.size)
56                  continue
57              scores.append((person_id, float(np.dot(normalize(embedding), centroid)), person))
58          scores.sort(key=lambda x: x[1], reverse=True)
59          return scores
```

- Line 50: `centroids()` loads and averages **all** voiceprints — one database read per person per call. At this scale (a handful of people) it is microseconds; with thousands of people it would be the bottleneck.
- Line 51: a second query for the person row. `centroids()` already knows the ids, so this could be one join; the cost is negligible but it is worth knowing.
- Lines 54–56: a dimension mismatch (a different embedding model) is skipped with a warning rather than crashing — the speaker will simply score 0 against that person.
- Line 57: the dot product of two unit vectors is the cosine similarity. `normalize` on the argument is redundant (embeddings arrive normalised) but harmless and defensive.
- Line 58: sorted best first, so `known[0]` below is the best known person.

### `match(embedding, speech_s)` (lines 62–129)

```
62      def match(self, embedding: np.ndarray | None, speech_s: float) -> dict:
63          identified_thr = float(self.cfg.get("matching.identified_threshold"))
64          uncertain_thr = float(self.cfg.get("matching.uncertain_threshold"))
65          min_speech = float(self.cfg.get("matching.min_speech_s"))
66          reuse_thr = float(self.cfg.get("matching.unknown_reuse_threshold"))
```

All four thresholds are read fresh on every call. If a config key is missing, `float(None)` would raise `TypeError` — impossible in practice because `DEFAULTS` always supplies them, but worth knowing.

```
68          result = {
69              "person_id": None, "name": "", "relation": "", "display_label": "unknown",
70              "status": "unknown", "match_score": 0.0, "best_guess": None,
71          }
72          if embedding is None:
73              return result
```

- Lines 68–71: the default result is "unknown", so every early return is already safe.
- Lines 72–73: a speaker with no usable segments (all overlapped or too short) becomes "unknown" with score 0. **Note:** it never becomes `unknown_voice_N`, because there is no voiceprint to store — the transcript will show `"unknown"` for that speaker.

```
80          scores = self._scores(embedding)
81          known = [(pid, s, p) for pid, s, p in scores if p["kind"] == "known"]
82          unknowns = [(pid, s, p) for pid, s, p in scores if p["kind"] == "unknown"]
83          best_pid, best_score, best_person = known[0] if known else (None, 0.0, None)
85          result["match_score"] = round(float(best_score), 4)
```

- Lines 81–82: the split that matters. **Only known people can be named**; unknown voices are only candidates for *reuse*.
- Line 83: the best known person, or an empty triple when nobody is enrolled yet.
- Line 85: the score is always reported, even when the outcome is "unknown", so the integrator can see how close it was.

```
87          if speech_s < min_speech:
88              result["status"] = "uncertain"
89              result["best_guess"] = self._person_label(best_person) if best_person else None
90              return result
```

The **short-speech rule**, checked first so that nothing can override it: less than 3 s of speech is always `uncertain`, even with a perfect score. `person_id` stays `None`, so no name is shown. Tested in `test_unit.py:112-119` with a perfect match and 1.2 s of speech.

```
92          if best_person is not None and best_score >= identified_thr:
93              result.update(person_id=best_pid, name=..., relation=..., display_label=..., status="identified", best_guess=None)
101             return result
```

The identified band: name, id and the full display label, and `best_guess` cleared because the guess is now a fact.

```
103         if best_person is not None and best_score >= uncertain_thr:
104             result["status"] = "uncertain"
105             result["best_guess"] = self._person_label(best_person)
106             return result
```

The middle band: **no name, no person_id**, only `best_guess`. This is the design decision described in MODULE_DOCS section 10. Tested in `test_unit.py:99-109` (cosine 0.64 with thresholds 0.7/0.4 → `uncertain`, `name == ""`, `best_guess == "ami"`).

```
108         if unknowns and unknowns[0][1] >= reuse_thr:
109             pid, score, person = unknowns[0]
111             log.info("unknown voice matches stored %s (%.3f)", person["name"], score)
112             self.store.add_voiceprint(pid, embedding, source="process")
113             result.update(person_id=pid, name=person["name"], relation="", display_label=person["name"], status="unknown")
120             result["match_score"] = round(float(score), 4)
121             return result
```

- Line 108: a stranger who sounds like a stranger we already stored keeps the same id, so "the man who came on Monday" stays `unknown_voice_1` on Wednesday. The `reuse_thr` (0.45) is deliberately above `identified_thr` (0.42), so a voice can never be both "close enough to reuse an unknown id" and "close enough to be a known person".
- Line 112: **adds another voiceprint every time** — issue I-8: the centroid drifts toward recent recordings and the table grows.
- Lines 113–119: the result names the unknown voice and clears any previous fields. Note `match_score` is overwritten at line 120 with the unknown-to-unknown score, so the reported number is the reuse similarity, not the best known-person score.

```
123         index = self.store.next_unknown_index()
124         name = f"unknown_voice_{index}"
125         pid = self.store.add_person(name=name, relation="", kind="unknown", person_id=f"p_{name}")
126         self.store.add_voiceprint(pid, embedding, source="process")
128         result.update(person_id=pid, name=name, relation="", display_label=name, status="unknown")
129         return result
```

A genuinely new stranger: allocate the next number, create a `persons` row of kind `unknown` with a readable id, store the voiceprint, and return it with `status: "unknown"` (so no caller treats it as a name). `match_score` stays at the best known-person score (line 85), which for a real stranger is low — that is the number that tells the integrator how far from everyone they are.

**Tested:** `test_unit.py:122-132` — first stranger gets `unknown_voice_1`, a similar voice reuses that id, a very different one gets `unknown_voice_2`.

### `maybe_adapt(person_id, score, embedding)` (lines 132–149)

```
132     def maybe_adapt(self, person_id, score, embedding) -> bool:
134         if not self.cfg.get("adaptive_voiceprint.enabled", False):
135             return False
136         if embedding is None or person_id is None:
137             return False
138         min_score = float(self.cfg.get("adaptive_voiceprint.min_score"))
139         max_prints = int(self.cfg.get("adaptive_voiceprint.max_prints_per_person"))
140         person = self.store.get_person(person_id)
141         if not person or person["kind"] != "known":
142             return False
143         if score < min_score:
144             return False
145         if self.store.count_voiceprints(person_id) >= max_prints:
146             return False
147         self.store.add_voiceprint(person_id, embedding, source="adaptive", quality=score)
149         return True
```

Five guards before anything is written: the feature switch (off by default), a real embedding and a person, the person must be **known** (never train on an unknown voice), the score must be at least 0.90, and the person must not already have 5 prints. Only then is the voiceprint stored with `quality` = the score, so an operator can tell an adaptive print from an enrolment one by its `source` and `quality` columns.

**Why it is off by default:** a wrong match at 0.95 would reinforce itself, and there is no way to remove a single bad print through the CLI. Turning it on is a deliberate choice for a deployment with many confident recordings.

**Tested:** `test_unit.py:135-143` — disabled → False; enabled but score 0.50 → False; enabled and 0.99 → True, and the print count goes from 1 to 2.

**Side effects:** reads and writes the database; writes log lines. **Exceptions:** whatever SQLite raises. **Global state:** none.
