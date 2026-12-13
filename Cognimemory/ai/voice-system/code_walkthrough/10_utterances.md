# `voice_labeler/utterances.py` (99 lines)

**Purpose:** the join between speech-to-text and diarization. It gives every Whisper word the speaker who was talking at that moment, groups consecutive words into sentences, and flags sentences where two people spoke at once.

**Imports and why:** `bisect` (fast lookup of the turn containing a time), `re` (sentence-end detection). No numpy, no models — this file is pure logic, which is why it can be unit-tested in milliseconds.

**Who calls it:** `pipeline.py:247` (`build_utterances`); `tests/test_unit.py:147-172` (`speaker_at`, `build_utterances`).

```
14  SENTENCE_END = re.compile(r"[.!?…]['\")]?\s*$")
```

Matches a word that ends a sentence: a full stop, `!`, `?` or an ellipsis, optionally followed by a closing quote or bracket, then only whitespace. Compiled once at import, because it is tested for every word.

## `turns_from_annotation(annotation)` (lines 17–20)

```
17  def turns_from_annotation(annotation) -> list[tuple[float, float, str]]:
18      turns = [(float(seg.start), float(seg.end), str(label)) for seg, _, label in annotation.itertracks(yield_label=True)]
19      turns.sort(key=lambda t: (t[0], t[1]))
20      return turns
```

Converts a pyannote annotation into plain `(start, end, label)` tuples sorted by time, which is the only format the rest of this module (and the returned JSON) understands. The sort matters because `speaker_at` does a binary search that assumes ordered starts.

## `speaker_at(turns, t)` (lines 23–34)

```
23  def speaker_at(turns: list[tuple[float, float, str]], t: float) -> str | None:
25      if not turns:
26          return None
27      starts = [s for s, _, _ in turns]
28      idx = bisect.bisect_right(starts, t) - 1
30      for j in range(max(0, idx - 3), idx + 1):
31          s, e, label = turns[j]
32          if s <= t <= e:
33              return label
34      return None
```

- Lines 27–28: binary search for the last turn that starts at or before `t`. `bisect_right(...) - 1` gives that index; `-1` means `t` is before every turn.
- Lines 30–33: check that turn and up to three earlier ones, returning the first that actually contains `t`.
- Line 34: no containing turn → `None`, which the caller turns into `nearest_speaker` or `"UNKNOWN"`.

**Why walk back three?** With exclusive diarization, turns are disjoint, so the containing turn is normally `idx` itself. The walk-back covers the case of *regular* diarization (passed as a fallback), where a long turn can be preceded by several short overlapping ones. **Fragile (issue I-13):** three is a magic number; a file with many short turns could still miss.

**Tested:** `test_unit.py:147-151` — inside A, inside B, and in the gap between them (returns `None`).

## `nearest_speaker(turns, t)` (lines 37–45)

```
37  def nearest_speaker(turns, t) -> str | None:
39      if not turns:
40          return None
41      best, best_d = None, float("inf")
42      for s, e, label in turns:
43          d = 0.0 if s <= t <= e else min(abs(t - s), abs(t - e))
44          if d < best_d:
45              best, best_d = label, d
46      return best
```

A linear scan for the closest turn: distance 0 if `t` is inside, otherwise the gap to the nearer edge. This is the last resort so that no word is ever left without a speaker — a word that falls in a diarizer gap is given to the person talking just before or after it, which is almost always right.

## `_join_words(words)` (lines 48–50)

```
48  def _join_words(words: list[dict]) -> str:
49      text = "".join(w["word"] for w in words)
50      return re.sub(r"\s+", " ", text).strip()
```

Whisper's words include their leading space (`" hello"`), so a plain join reproduces the text. The `re.sub` collapses any double spaces that arise when a word was dropped, and `strip` removes the leading space of the first word.

## `build_utterances(words, exclusive_turns, regular_turns, speaker_status, cfg)` (lines 53–115)

```
53  def build_utterances(words, exclusive_turns, regular_turns, speaker_status, cfg) -> list[dict]:
60      max_gap = float(cfg.get("utterances.max_gap_s", 0.6))
61      break_sentence = bool(cfg.get("utterances.break_on_sentence_end", True))
62      overlap_min = float(cfg.get("utterances.overlap_min_s", 0.3))
```

Three settings: the pause that starts a new sentence, whether to also break at punctuation, and how much simultaneous speech counts as overlap.

### Step 1 — assign a speaker to every word (lines 64–68)

```
65      for w in words:
66          mid = 0.5 * (w["start"] + w["end"])
67          label = speaker_at(exclusive_turns, mid) or speaker_at(regular_turns, mid) or nearest_speaker(exclusive_turns, mid)
68          w["speaker"] = label or "UNKNOWN"
```

- Line 66: the **midpoint** of the word is used, not its start, because a word that begins just before a speaker change usually belongs to the new speaker.
- Line 67: three fallbacks in order — exclusive turns (authoritative), then regular turns, then the nearest turn of any kind. The `or` chain works because every function returns a non-empty string or `None`.
- Line 68: `"UNKNOWN"` is the last resort; it becomes a speaker key that matches nothing in `speaker_status`, so its sentences get `display_label: "unknown"`.

**Side effect:** the words list is modified in place (`w["speaker"]`), which is why the caller must not reuse it.

### Step 2 — group consecutive words (lines 70–87)

```
71      groups: list[list[dict]] = []
72      current: list[dict] = []
73      for w in words:
74          if not current:
75              current = [w]
76              continue
77          prev = current[-1]
78          gap = w["start"] - prev["end"]
79          same = w["speaker"] == current[0]["speaker"]
80          sentence_break = break_sentence and SENTENCE_END.search(prev["word"].strip())
81          if same and gap <= max_gap and not (sentence_break and gap > 0.15):
82              current.append(w)
83          else:
84              groups.append(current)
85              current = [w]
86      if current:
87          groups.append(current)
```

- Lines 74–76: the first word opens a group.
- Line 78: the gap between the previous word's end and this word's start — negative if they overlap.
- Line 79: a change of speaker always closes the group.
- Line 80: whether the previous word ended a sentence.
- Line 81: a word joins the current group only if the speaker is the same, the pause is at most `max_gap`, **and** it is not a new sentence after a noticeable pause (> 0.15 s, hard-coded). The 0.15 s is a deliberate small threshold: "Mr. Smith" or "2.5" stays together, while two sentences 0.5 s apart are split.
- Lines 83–87: otherwise close the current group and start a new one; the trailing group is appended after the loop.

### Step 3 — build the output objects (lines 89–115)

```
89      utterances: list[dict] = []
90      for idx, group in enumerate(groups, start=1):
91          start = round(group[0]["start"], 3)
92          end = round(group[-1]["end"], 3)
93          key = group[0]["speaker"]
94          info = speaker_status.get(key, {})
95          overlap = False
96          for os_, oe, other in regular_turns:
97              if other == key:
98                  continue
99              if min(end, oe) - max(start, os_) >= overlap_min:
100                 overlap = True
101                 break
102         utterances.append({...})
```

- Lines 91–92: the sentence spans its first word's start to its last word's end. **This is why sentence ends are 0.5–0.8 s early** compared with the true speech: the last word's end is not the end of the utterance's audio.
- Line 93: the whole group shares one speaker, by construction.
- Line 94: `{}` if the key is `"UNKNOWN"` or a speaker that failed to match, so `.get` at lines 108–111 yields `None`/`"unknown"` instead of crashing.
- Lines 96–101: overlap detection uses the **regular** (non-exclusive) turns, because those keep simultaneous speakers as separate tracks. Any other speaker overlapping by at least `overlap_min` sets the flag. Note that an overlap with a speaker whose label is `"UNKNOWN"` still counts.

```
102         utterances.append({
104             "id": idx, "start": start, "end": end, "speaker_key": key,
108             "person_id": info.get("person_id"),
109             "display_label": info.get("display_label", "unknown"),
110             "text": _join_words(group),
111             "label_confidence": float(info.get("match_score", 0.0)),
112             "overlap": overlap,
113         })
```

Exactly the nine fields of the contract in MODULE_DOCS section 3.2. `label_confidence` is a copy of the speaker's `match_score` — it is **not** a per-sentence confidence, which is why every sentence of the same speaker shows the same number. That is a deliberate simplification but can mislead a caller who expects sentence-level certainty (worth noting for the integrator).

**Return:** a list of dicts, ids 1..n in time order. **Reads:** only its arguments. **Writes:** nothing (except the in-place `speaker` key on the words).

**Edge cases handled:** no words (empty list), no turns (`speaker_at` returns `None`, so every word becomes `"UNKNOWN"`), a word in a diarizer gap (nearest speaker), a speaker with no entry in `speaker_status`.
**Not handled:** a word that spans a speaker change is given entirely to one speaker (inevitable at word granularity); punctuation-only "words" from Whisper would count as words.

**Tested:** `test_unit.py:154-172` builds two sentences from three words with an overlap, and checks grouping, text, labels, ids and the overlap flag.
