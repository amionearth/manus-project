"""Turn Whisper words into utterances labelled with a diarized speaker.

Strategy: the exclusive diarization (one speaker per instant) is the backbone.
Each word is assigned the speaker active at its midpoint, and consecutive words
from the same speaker are merged into one utterance until a pause longer than
`max_gap_s`, a sentence end, or a speaker change occurs. Overlap is detected on
the *regular* diarization, which keeps simultaneous speakers as separate tracks.
"""
from __future__ import annotations

import bisect
import re

SENTENCE_END = re.compile(r"[.!?…]['\")]?\s*$")


def turns_from_annotation(annotation) -> list[tuple[float, float, str]]:
    turns = [(float(seg.start), float(seg.end), str(label)) for seg, _, label in annotation.itertracks(yield_label=True)]
    turns.sort(key=lambda t: (t[0], t[1]))
    return turns


def speaker_at(turns: list[tuple[float, float, str]], t: float) -> str | None:
    """Speaker label active at time t (binary search over sorted turns)."""
    if not turns:
        return None
    starts = [s for s, _, _ in turns]
    idx = bisect.bisect_right(starts, t) - 1
    # walk back a few turns in case the nearest start is a short gap
    for j in range(max(0, idx - 3), idx + 1):
        s, e, label = turns[j]
        if s <= t <= e:
            return label
    return None


def nearest_speaker(turns: list[tuple[float, float, str]], t: float) -> str | None:
    if not turns:
        return None
    best, best_d = None, float("inf")
    for s, e, label in turns:
        d = 0.0 if s <= t <= e else min(abs(t - s), abs(t - e))
        if d < best_d:
            best, best_d = label, d
    return best


def _join_words(words: list[dict]) -> str:
    text = "".join(w["word"] for w in words)
    return re.sub(r"\s+", " ", text).strip()


def build_utterances(
    words: list[dict],
    exclusive_turns: list[tuple[float, float, str]],
    regular_turns: list[tuple[float, float, str]],
    speaker_status: dict[str, dict],
    cfg,
) -> list[dict]:
    max_gap = float(cfg.get("utterances.max_gap_s", 0.6))
    break_sentence = bool(cfg.get("utterances.break_on_sentence_end", True))
    overlap_min = float(cfg.get("utterances.overlap_min_s", 0.3))

    # assign a speaker to every word
    for w in words:
        mid = 0.5 * (w["start"] + w["end"])
        label = speaker_at(exclusive_turns, mid) or speaker_at(regular_turns, mid) or nearest_speaker(exclusive_turns, mid)
        w["speaker"] = label or "UNKNOWN"

    # group consecutive words of the same speaker
    groups: list[list[dict]] = []
    current: list[dict] = []
    for w in words:
        if not current:
            current = [w]
            continue
        prev = current[-1]
        gap = w["start"] - prev["end"]
        same = w["speaker"] == current[0]["speaker"]
        sentence_break = break_sentence and SENTENCE_END.search(prev["word"].strip())
        if same and gap <= max_gap and not (sentence_break and gap > 0.15):
            current.append(w)
        else:
            groups.append(current)
            current = [w]
    if current:
        groups.append(current)

    utterances: list[dict] = []
    for idx, group in enumerate(groups, start=1):
        start = round(group[0]["start"], 3)
        end = round(group[-1]["end"], 3)
        key = group[0]["speaker"]
        info = speaker_status.get(key, {})
        overlap = False
        for os_, oe, other in regular_turns:
            if other == key:
                continue
            if min(end, oe) - max(start, os_) >= overlap_min:
                overlap = True
                break
        utterances.append(
            {
                "id": idx,
                "start": start,
                "end": end,
                "speaker_key": key,
                "person_id": info.get("person_id"),
                "display_label": info.get("display_label", "unknown"),
                "text": _join_words(group),
                "label_confidence": float(info.get("match_score", 0.0)),
                "overlap": overlap,
            }
        )
    return utterances
