# `tests/test_unit.py` (153 lines)

**Purpose:** 14 fast tests of the pure logic — config, database, matching rules, sentence building, read-time relabelling. **No model is loaded**, so the whole file runs in about a second, which is what makes it usable after every change.

**Imports and why:** `json` (building a fake transcript), `sys`/`Path` (putting the project root on `sys.path` so `import voice_labeler` works when pytest runs from anywhere), `numpy` (test vectors), `pytest` (fixtures and `pytest.raises`), and the four modules under test.

```
11  ROOT = Path(__file__).resolve().parent.parent
12  sys.path.insert(0, str(ROOT))
```

Line 12 is a common pattern for a project that is not installed as a package: it makes `voice_labeler` importable from the repository root. The `# noqa: E402` comments on the imports below it silence the linter's "import not at top of file".

## Fixtures (lines 20–37)

```
20  @pytest.fixture()
21  def cfg() -> Config:
22      c = Config.load(ROOT / "config.yaml")
23      return c
26  @pytest.fixture()
27  def store(tmp_path) -> VoiceStore:
28      return VoiceStore(tmp_path / "test.db")
```

- Lines 21–23: a **fresh** `Config` per test, loaded from the real `config.yaml`, so a test can `cfg.set(...)` without affecting the next one.
- Lines 27–28: a database in pytest's temporary folder, deleted by pytest afterwards — no test can pollute `voice_labeler.db`.

```
31  def vec(angle_deg: float, dim: int = 16) -> np.ndarray:
32      """A unit vector at `angle_deg` from the first axis."""
33      a = np.deg2rad(angle_deg)
34      v = np.zeros(dim, dtype=np.float32)
35      v[0] = np.cos(a)
36      v[1] = np.sin(a)
37      return normalize(v)
```

The key testing trick of this file: a unit vector at a chosen angle gives an **exact, known cosine similarity**. Two vectors at angles `a` and `b` have `cos(a − b)` similarity, so `vec(0)` vs `vec(50)` is exactly 0.643 — which is how the tests land precisely inside the uncertain band. 16 dimensions instead of 256 keeps the tests fast and readable.

## Config tests (lines 41–51)

```
41  def test_config_defaults_and_dotted_access(cfg):
42      assert cfg.get("stt.model") == "small"
43      assert cfg.get("matching.identified_threshold") > cfg.get("matching.uncertain_threshold")
44      assert cfg.get("does.not.exist", 42) == 42
```

Line 43 is an invariant worth testing: if someone edits the YAML and swaps the thresholds, matching would behave absurdly and this test fails. Line 44 checks the `default` parameter.

```
47  def test_config_path_resolves_relative(tmp_path):
48      cfg_file = tmp_path / "c.yaml"
49      cfg_file.write_text("storage:\n  db_path: data/x.db\n", encoding="utf-8")
50      c = Config.load(cfg_file)
51      assert c.path("storage.db_path") == (tmp_path / "data" / "x.db").resolve()
```

Writes a minimal config into a temp folder and checks that a relative database path resolves **against that folder**. This is the behaviour that lets several configs live in different folders without clashing.

## Database tests (lines 55–79)

```
55  def test_person_ids_are_readable_and_unique(store):
56      a = store.add_person("ami", "self")
57      b = store.add_person("Nik", "friend of ami")
58      c = store.add_person("ami", "self")          # same name again -> suffixed id
59      assert a == "p_ami"
60      assert b == "p_nik"
61      assert c == "p_ami_2"
62      assert store.find_person_by_name("nik")["person_id"] == "p_nik"
```

Checks the readable-id promise (`p_ami`), lower-casing (`Nik` → `p_nik`), the collision suffix, and case-insensitive name lookup. Note that the third call uses `add_person` directly, which does **not** reuse the existing person — that is `enroll`'s job (`find_person_by_name` first), tested indirectly in the integration tests.

```
65  def test_voiceprints_and_centroid(store):
66      pid = store.add_person("ami", "self")
67      store.add_voiceprint(pid, vec(0))
68      store.add_voiceprint(pid, vec(10))
69      centroid = store.centroids()[pid]
70      assert abs(float(np.linalg.norm(centroid)) - 1.0) < 1e-5
71      assert float(np.dot(centroid, vec(5))) > 0.99
```

The centroid of 0° and 10° must be a unit vector pointing at about 5°, so its similarity to `vec(5)` is above 0.99. This pins down both the normalisation and the averaging.

```
74  def test_delete_person_removes_voiceprints(store):
77      assert store.delete_person(pid) is True
78      assert store.get_person(pid) is None
79      assert store.voiceprints(pid) == []
```

Deletion removes the person **and** the prints, and returns `True`. This is the privacy promise of MODULE_DOCS 7.5 in one test.

## Matcher tests (lines 83–143)

```
83  def test_display_label_rules():
84      assert display_label("ami", "self") == "ami"
85      assert display_label("nik", "friend of ami") == "nik (friend of ami)"
86      assert display_label("", "") == "unknown"
```

The exact label format the prompt asked for.

```
89  def test_identified_when_above_threshold(cfg, store):
93      res = m.match(vec(5), speech_s=10.0)      # cos ~0.996
94      assert res["status"] == "identified"
95      assert res["person_id"] == pid
```

With the real calibrated threshold (0.42) a 0.996 match is named, with the id.

```
99  def test_uncertain_band_keeps_name_empty(cfg, store):
100     cfg.set("matching.identified_threshold", 0.7)
101     cfg.set("matching.uncertain_threshold", 0.4)
105     res = m.match(vec(50), speech_s=10.0)     # cos 0.64 -> middle band
106     assert res["status"] == "uncertain"
107     assert res["name"] == ""
108     assert res["best_guess"] == "ami"
109     assert res["person_id"] is None
```

The central safety property, tested with thresholds forced so the angle lands mid-band: **status uncertain, name empty, only a guess, and no id.** A regression here would mean the module started naming people it is unsure about.

```
112 def test_short_speech_is_always_uncertain(cfg, store):
117     res = m.match(vec(0), speech_s=1.2)       # perfect match but too short
118     assert res["status"] == "uncertain"
119     assert res["name"] == ""
```

A **perfect** match with 1.2 s of speech must still be uncertain — the short-speech rule outranks the score.

```
122 def test_unknown_voice_is_persistent(cfg, store):
126     first = m.match(vec(90), speech_s=8.0)    # cos 0 with ami -> unknown
127     assert first["status"] == "unknown"
128     assert first["display_label"] == "unknown_voice_1"
129     again = m.match(vec(88), speech_s=8.0)    # same stranger later
130     assert again["person_id"] == first["person_id"]
131     other = m.match(vec(180), speech_s=8.0)   # a different stranger
132     assert other["display_label"] == "unknown_voice_2"
```

Three cases in one test: a new stranger gets `unknown_voice_1`; a *similar* stranger (88°, cos 0.999 against the stored 90°) reuses that id; a very different one (180°, cos −1) gets `unknown_voice_2`. This is the "same stranger keeps the same id" behaviour.

```
135 def test_adaptive_update_only_when_enabled_and_confident(cfg, store):
139     assert m.maybe_adapt(pid, 0.99, vec(0)) is False          # disabled by default
140     cfg.set("adaptive_voiceprint.enabled", True)
141     assert m.maybe_adapt(pid, 0.50, vec(0)) is False          # not confident
142     assert m.maybe_adapt(pid, 0.99, vec(0)) is True
143     assert store.count_voiceprints(pid) == 2
```

All three guards of `maybe_adapt` plus the count of stored prints.

## Utterance tests (lines 147–172)

```
147 def test_speaker_at_handles_gaps():
148     turns = [(0.0, 1.0, "A"), (1.5, 2.5, "B")]
149     assert speaker_at(turns, 0.5) == "A"
150     assert speaker_at(turns, 2.0) == "B"
151     assert speaker_at(turns, 1.2) is None
```

Inside a turn, inside another turn, and in the **gap** — the `None` case is what makes `nearest_speaker` necessary.

```
154 def test_build_utterances_groups_and_flags_overlap(cfg):
155     words = [
156         {"start": 0.0, "end": 0.4, "word": " Hello"},
157         {"start": 0.4, "end": 0.9, "word": " there."},
158         {"start": 3.0, "end": 3.4, "word": " Yes."},
159     ]
160     exclusive = [(0.0, 1.0, "SPEAKER_00"), (2.8, 3.6, "SPEAKER_01")]
161     regular = exclusive + [(0.5, 0.8, "SPEAKER_01")]   # short simultaneous speech
166     utts = build_utterances(words, exclusive, regular, status, cfg)
167     assert len(utts) == 2
168     assert utts[0]["text"] == "Hello there."
169     assert utts[0]["speaker_key"] == "SPEAKER_00"
170     assert utts[0]["overlap"] is True          # SPEAKER_01 overlaps 0.5-0.8
171     assert utts[1]["display_label"] == "nik (friend of ami)"
172     assert [u["id"] for u in utts] == [1, 2]
```

A miniature conversation: two words by `SPEAKER_00`, a 2-second gap, one word by `SPEAKER_01`, while `SPEAKER_01` also "talks over" 0.5–0.8 s of the first sentence in the regular turns. The test checks the grouping, the word joining (`" Hello"` + `" there."` → `"Hello there."`), the overlap flag from the *regular* turns, the display label lookup, and that ids are 1-based and ordered.

## Read-time relabelling (lines 176–193)

```
176 def test_render_transcript_uses_new_name(tmp_path, cfg, store):
179     pid = store.add_person("unknown_voice_1", "", kind="unknown")
180     transcript = {
181         "speakers": [{"speaker_key": "SPEAKER_00", "person_id": pid, "display_label": "unknown_voice_1"}],
182         "utterances": [{"id": 1, "person_id": pid, "display_label": "unknown_voice_1", "text": "hi"}],
183     }
184     path = tmp_path / "t.json"
185     path.write_text(json.dumps(transcript), encoding="utf-8")
187     lab = object.__new__(VoiceLabeler)          # skip model loading
188     lab.store = store
189     lab.rename_person(pid, "nik", "friend of ami")
190     out = lab.render_transcript(path)
191     assert out["speakers"][0]["display_label"] == "nik (friend of ami)"
192     assert out["speakers"][0]["status"] == "identified"
193     assert out["utterances"][0]["display_label"] == "nik (friend of ami)"
```

- Line 187: `object.__new__(VoiceLabeler)` creates an instance **without calling `__init__`**, so no config is loaded, no database file is opened and no models are touched. Only `store` is set, because that is all `render_transcript` and `rename_person` use. This is the trick that keeps the test fast; it is slightly fragile, because it silently breaks if those methods start using `self.cfg`.
- Lines 189–193: the full "rename an unknown voice, then an old transcript shows the new name" story — the promise made in MODULE_DOCS section 10.

**What this file does not test:** anything that needs a model (that is `test_integration.py`), the CLI, the background/cancel logic (that is `smoke_cli.py`), and error paths such as a deleted person being rendered.

**Result:** 14 passed in about 1 s (measured as part of the 19-passed run).
