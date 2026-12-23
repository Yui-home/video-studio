"""The director: presets, the segment catalogue, and the edit plan.

The house model picks, per timeline segment, an audio track and a
video track separately - they may come from different times in the
source. John talks about a thing in one place and shows it later:
the finished cut plays the talking audio over the later showing
video. Same-source audio/video (talking to camera, a soccer play
with its crowd) is the special case where the ranges match.

Spoken edit notes are instructions, not script: when John says to
the editor "I want this to show up in the final video for what I
was just talking about", the director must exclude that utterance
from the finished audio and obey the link - attach the visual that
follows the note to the spoken segment before it. Candidate notes
are flagged in the catalogue by phrase; the director confirms or
keeps each one, and the plan review surfaces what was heard.

Code holds the plan to the catalogue: invented footage, ranges
past the source, a missed target, broken chronology, a missing
why, or an edit note left in the audio is refused with the errors
named, retried once, then failed in words. Speech is never cut
mid-word; video is fitted to the segment duration by extending,
holding or trimming inside its range. Nothing here renders.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable

PRESETS: dict[str, dict[str, Any]] = {
    "talking-build": {
        "label": "Talking build",
        "prompt": (
            "Cut this down to a clean how-to script using my own "
            "words: keep the best take of each point, cut pauses, "
            "fumbles and repeats, and show the build progressing "
            "step by step - many small pieces or builds becoming "
            "one finished thing - ending on the finished reveal. "
            "When I talk about a thing before I show it, play my "
            "talking over the later shot of it. For example: how "
            "to use those Lego advent calendar Legos to make "
            "something cool to put on the shelf."
        ),
        "target_seconds": 180,
        "chronological": False,
        "captions": True,
    },
    "game-highlights": {
        "label": "Game highlights",
        "prompt": (
            "Cut this game down to the top plays: the moments that "
            "matter, in game order, each with its lead-in and the "
            "reaction after it, crowd audio kept with the play. "
            "Skip stoppages, warm-ups and anything where nothing "
            "is happening."
        ),
        "target_seconds": 120,
        "chronological": True,
        "captions": False,
    },
    "free": {
        "label": "Free prompt",
        "prompt": "",
        "target_seconds": 180,
        "chronological": False,
        "captions": True,
    },
}

MIN_CLIP = 1.5
MAX_CLIP = 90.0
MAX_CLIPS = 60
HIGHLIGHT_LEAD_IN = 2.0
HIGHLIGHT_REACTION = 1.5

# Phrases that mark an utterance as possibly spoken to the editor.
# The director confirms each candidate; code only flags them.
EDIT_NOTE_PHRASES = (
    "show up in the final video", "in the final video",
    "use this bit", "use this part", "cut that", "cut this out",
    "leave this in", "put this in the video", "for what i was "
    "just talking about", "note to self", "edit that",
    "keep this in", "take this out",
)


def looks_like_edit_note(text: str) -> bool:
    lowered = " ".join(str(text or "").lower().split())
    return any(phrase in lowered for phrase in EDIT_NOTE_PHRASES)


_TRACK_SCHEMA = {
    "type": ["object", "null"],
    "properties": {
        "start": {"type": "number"},
        "end": {"type": "number"},
        "segments": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["start", "end", "segments"],
}

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "clips": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "duration": {"type": "number"},
                    "audio": _TRACK_SCHEMA,
                    "video": _TRACK_SCHEMA,
                    "why": {"type": "string"},
                    "note_id": {"type": ["string", "null"]},
                },
                "required": ["video", "why"],
            },
        },
        "edit_notes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "segment": {"type": "string"},
                    "instruction": {"type": "string"},
                    "applied": {"type": "string"},
                    "action": {"type": "string",
                               "enum": ["obey", "keep"]},
                },
                "required": ["segment", "instruction", "applied",
                             "action"],
            },
        },
    },
    "required": ["clips"],
}

SYSTEM = (
    "You are the editor for a home video studio. You are given a "
    "catalogue of segments from one long source video - transcript "
    "utterances (u), watched windows (w) and loud moments (p), each "
    "with start and end seconds - plus the owner's prompt and a "
    "target length.\n"
    "Answer with an ordered list of timeline segments. Each segment "
    "picks its AUDIO track and its VIDEO track separately; they may "
    "come from different times. When the owner talks about a thing "
    "before showing it, play the talking audio over the later "
    "video of it being shown - that B-roll match is the normal "
    "case, not the exception. When he talks to camera, or a play "
    "carries its own crowd noise, audio and video ranges match. "
    "Audio may be null for a silent visual beat; the segment "
    "duration then comes from `duration`. With speech audio, the "
    "duration is the audio's length and the video is fitted to it, "
    "so pick a video range at least that long when you can.\n"
    "Every track must name the catalogue segment ids it is taken "
    "from and stay inside their times. Never invent footage. "
    "Speech audio should cover whole utterances. Highlight "
    "segments should start a little before the moment and end a "
    "little after the reaction, audio and video together.\n"
    "Utterances flagged [possible edit note] are the owner talking "
    "to you, the editor - for example 'I want this to show up in "
    "the final video for what I was just talking about'. For each "
    "one you use, list it in edit_notes with action 'obey': it is "
    "excluded from the finished audio, and you obey the link it "
    "states - usually attaching the visual that follows the note "
    "to the spoken segment before it, marking that segment with "
    "the note's segment id as note_id. If a flagged utterance is "
    "really script content, list it with action 'keep' instead. "
    "Keep the total close to the target length."
)


class DirectorError(Exception):
    """The plan could not be made; the words are the answer."""


def catalogue(analysis: dict) -> list[dict]:
    """The segment catalogue: utterances, windows and peaks under
    stable ids, candidate edit notes flagged."""
    segments: list[dict] = []
    transcript = analysis.get("transcript") or {}
    for n, utterance in enumerate(transcript.get("utterances") or [], 1):
        text = str(utterance.get("text") or "").strip()
        segments.append({
            "id": f"u{n}", "kind": "utterance",
            "start": round(float(utterance["start"]), 2),
            "end": round(float(utterance["end"]), 2),
            "text": text,
            "edit_note_candidate": looks_like_edit_note(text),
        })
    for n, window in enumerate(analysis.get("windows") or [], 1):
        segments.append({
            "id": f"w{n}", "kind": "window",
            "start": round(float(window["start"]), 2),
            "end": round(float(window["end"]), 2),
            "text": str(window.get("description") or "").strip(),
            "scores": window.get("scores") or {},
        })
    audio = analysis.get("audio") or {}
    for n, peak in enumerate(audio.get("peaks") or [], 1):
        segments.append({
            "id": f"p{n}", "kind": "peak",
            "start": round(float(peak["start"]), 2),
            "end": round(float(peak["end"]), 2),
            "text": "loud moment (crowd / reaction)",
        })
    return segments


def catalogue_text(segments: list[dict]) -> str:
    lines = []
    for segment in segments:
        line = (f"{segment['id']} [{segment['start']:.1f}-"
                f"{segment['end']:.1f}s] {segment['text']}")
        if segment.get("edit_note_candidate"):
            line += " [possible edit note]"
        scores = segment.get("scores") or {}
        if scores:
            line += " (" + ", ".join(
                f"{k} {v}" for k, v in sorted(scores.items())) + ")"
        lines.append(line)
    return "\n".join(lines)


def _words(analysis: dict) -> list[dict]:
    words = []
    transcript = analysis.get("transcript") or {}
    for utterance in transcript.get("utterances") or []:
        words.extend(utterance.get("words") or [])
    return sorted(words, key=lambda w: float(w["start"]))


def snap_to_words(start: float, end: float,
                  words: list[dict]) -> tuple[float, float]:
    """Widen a speech range to whole words: never cut mid-word."""
    inside = [w for w in words
              if float(w["end"]) > start and float(w["start"]) < end]
    if not inside:
        return start, end
    return (min(start, float(inside[0]["start"])),
            max(end, float(inside[-1]["end"])))


def _clean_track(raw: Any, by_id: dict, *, n: int, which: str,
                 duration: float,
                 errors: list[str]) -> dict | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        errors.append(f"segment {n} {which} track is not an object")
        return None
    try:
        start, end = float(raw["start"]), float(raw["end"])
    except (KeyError, TypeError, ValueError):
        errors.append(f"segment {n} {which} track has no usable "
                      "start/end")
        return None
    named = [str(s) for s in raw.get("segments") or []]
    if not named:
        errors.append(f"segment {n} {which} track names no "
                      "catalogue segments")
    unknown = [s for s in named if s not in by_id]
    if unknown:
        errors.append(
            f"segment {n} {which} track names segments not in "
            "the catalogue: " + ", ".join(unknown))
        return None
    grounded = [by_id[s] for s in named]
    if grounded and not any(
            g["start"] - 5 <= end and start <= g["end"] + 5
            for g in grounded):
        errors.append(
            f"segment {n} {which} track ({start:.1f}-{end:.1f}s) "
            "does not overlap the segments it names")
    if start < 0 or end > duration:
        errors.append(
            f"segment {n} {which} track ({start:.1f}-{end:.1f}s) "
            f"runs outside the source (0-{duration:.1f}s)")
    if end <= start:
        errors.append(f"segment {n} {which} track ends before "
                      "it starts")
    return {
        "start": round(start, 2), "end": round(end, 2),
        "segments": named,
        "kinds": sorted({g["kind"] for g in grounded}),
        "line": " ".join(g["text"] for g in grounded
                         if g["text"])[:300],
    }


def validate_plan(answer: Any, segments: list[dict], *,
                  duration: float, target_seconds: float,
                  chronological: bool, preset: str,
                  words: list[dict]) -> tuple[dict, list[str]]:
    """({clips, edit_notes}, errors): the two-track plan held to
    the catalogue. Segments come back fitted only when errors is
    empty; otherwise the errors name every problem for the retry.

    Fitting rules, stated: speech audio snaps to whole words and
    sets the segment duration; video extends inside the source,
    then holds its last frame, or trims, to cover that duration.
    A silent segment takes the director's duration, else its
    video length. Highlight segments pad both tracks together."""
    errors: list[str] = []
    if not isinstance(answer, dict) \
            or not isinstance(answer.get("clips"), list):
        return {}, ["the answer holds no clips list"]
    raw = answer["clips"]
    if not raw:
        return {}, ["the plan has no segments"]
    if len(raw) > MAX_CLIPS:
        errors.append(f"the plan has {len(raw)} segments, more "
                      f"than the {MAX_CLIPS} allowed")
    by_id = {s["id"]: s for s in segments}

    notes: list[dict] = []
    obeyed: list[dict] = []
    kept: set[str] = set()
    for item in answer.get("edit_notes") or []:
        if not isinstance(item, dict):
            errors.append("an edit note is not an object")
            continue
        segment_id = str(item.get("segment") or "")
        if segment_id not in by_id:
            errors.append(f"edit note names {segment_id!r}, which "
                          "is not in the catalogue")
            continue
        note = {
            "id": segment_id,
            "instruction": " ".join(
                str(item.get("instruction") or
                    by_id[segment_id]["text"]).split()),
            "applied": " ".join(
                str(item.get("applied") or "").split()),
            "action": str(item.get("action") or "obey"),
            "state": "heard",
            "start": by_id[segment_id]["start"],
            "end": by_id[segment_id]["end"],
        }
        if note["action"] == "keep":
            kept.add(segment_id)
        else:
            obeyed.append(note)
        notes.append(note)

    clips: list[dict] = []
    for n, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            errors.append(f"segment {n} is not an object")
            continue
        why = " ".join(str(item.get("why") or "").split())
        if not why:
            errors.append(f"segment {n} gives no why")
        video = _clean_track(item.get("video"), by_id, n=n,
                             which="video", duration=duration,
                             errors=errors)
        if video is None:
            if item.get("video") is None:
                errors.append(f"segment {n} has no video track")
            continue
        audio = _clean_track(item.get("audio"), by_id, n=n,
                             which="audio", duration=duration,
                             errors=errors)
        if audio is not None and "utterance" in audio["kinds"]:
            start, end = snap_to_words(audio["start"],
                                       audio["end"], words)
            audio["start"], audio["end"] = round(start, 2), \
                round(end, 2)
        # An obeyed edit note never reaches the finished audio.
        if audio is not None:
            for note in obeyed:
                if audio["start"] < note["end"] \
                        and note["start"] < audio["end"]:
                    errors.append(
                        f"segment {n} audio includes edit note "
                        f"{note['id']} ({note['instruction']!r}); "
                        "notes are instructions, not script")
            for segment in segments:
                if segment.get("edit_note_candidate") \
                        and segment["id"] in audio["segments"] \
                        and segment["id"] not in kept \
                        and all(note["id"] != segment["id"]
                                for note in obeyed):
                    errors.append(
                        f"segment {n} audio uses {segment['id']}, "
                        "flagged as a possible edit note; list it "
                        "in edit_notes as obey (excluded) or keep")
        highlight = preset == "game-highlights" or (
            audio is not None and "peak" in audio["kinds"]) or \
            "peak" in video["kinds"]
        if highlight and audio is not None \
                and abs(audio["start"] - video["start"]) < 6:
            lead = min(HIGHLIGHT_LEAD_IN, audio["start"],
                       video["start"])
            audio["start"] = round(audio["start"] - lead, 2)
            video["start"] = round(video["start"] - lead, 2)
            audio["end"] = round(min(
                duration, audio["end"] + HIGHLIGHT_REACTION), 2)
            video["end"] = round(min(
                duration, video["end"] + HIGHLIGHT_REACTION), 2)
        if audio is not None:
            seg_duration = audio["end"] - audio["start"]
        else:
            try:
                seg_duration = float(item.get("duration") or 0)
            except (TypeError, ValueError):
                seg_duration = 0.0
            if seg_duration <= 0:
                seg_duration = video["end"] - video["start"]
        if seg_duration < MIN_CLIP:
            errors.append(f"segment {n} is shorter than "
                          f"{MIN_CLIP}s")
        if seg_duration > MAX_CLIP:
            errors.append(f"segment {n} is longer than "
                          f"{MAX_CLIP:.0f}s")
        # Fit the video to the duration: extend inside the
        # source first, hold the last frame for any remainder
        # (the render's tpad), trim a longer range.
        video["source_end"] = video["end"]
        video["end"] = round(min(
            duration, video["start"] + seg_duration), 2)
        video["hold_seconds"] = round(max(
            0.0, seg_duration - (video["end"] - video["start"])), 2)
        clips.append({
            "duration": round(seg_duration, 2),
            "audio": audio, "video": video, "why": why,
            "note_id": item.get("note_id") or None,
            # Convenience mirrors for totals/thumbnails.
            "start": video["start"],
            "end": round(video["start"] + seg_duration, 2),
        })
    if chronological:
        starts = [c["video"]["start"] for c in clips]
        if starts != sorted(starts):
            errors.append(
                "the segments are not in chronological order, "
                "which this edit demands")
    total = sum(c["duration"] for c in clips)
    tolerance = max(0.35 * target_seconds, 20.0)
    if clips and abs(total - target_seconds) > tolerance:
        errors.append(
            f"the plan totals {total:.0f}s against a "
            f"{target_seconds:.0f}s target")
    plan = {"clips": clips, "edit_notes": notes}
    return (plan if not errors else {}), errors


def direct(analysis: dict, *, prompt: str, preset: str,
           target_seconds: float, chronological: bool,
           config: Any,
           ask: Callable[..., Any] | None = None) -> dict:
    """Ask the house model for the two-track plan; validate;
    retry once with the errors named; a second bad plan fails.

    `config` is the house config the press was handed, threaded
    through because the route reads the house's key and this
    app's entry out of it - an ask carrying none is refused
    before any model is asked (the Storybook lesson)."""
    segments = catalogue(analysis)
    if not segments:
        raise DirectorError(
            "the analysis found nothing to cut from - no speech "
            "and no watched windows - so there is no plan to make")
    duration = float((analysis.get("probe") or {}).get("duration")
                     or 0)
    if duration <= 0:
        raise DirectorError("the source duration is not known yet")
    if ask is None:
        ask = _house_ask
    user = (
        f"Prompt: {prompt}\n"
        f"Preset: {preset}\n"
        f"Target length: {target_seconds:.0f} seconds\n"
        f"Chronological order required: "
        f"{'yes' if chronological else 'no'}\n"
        f"Source duration: {duration:.1f} seconds\n\n"
        f"Catalogue:\n{catalogue_text(segments)}")
    errors: list[str] = []
    for _attempt in (1, 2):
        ask_user = user
        if errors:
            ask_user += (
                "\n\nYour previous plan was refused for these "
                "reasons; fix every one:\n- " + "\n- ".join(errors))
        try:
            answer = ask(system=SYSTEM, user=ask_user,
                         schema=PLAN_SCHEMA, config=config,
                         label="video_studio_director")
        except DirectorError:
            raise
        except Exception as exc:  # noqa: BLE001 - reason is answer
            raise DirectorError(
                "the house model could not direct the edit: "
                + " ".join(str(exc).split())) from exc
        if isinstance(answer, str):
            try:
                answer = json.loads(answer)
            except ValueError:
                answer = None
        plan, errors = validate_plan(
            answer, segments, duration=duration,
            target_seconds=target_seconds,
            chronological=chronological, preset=preset,
            words=_words(analysis))
        if plan:
            return plan
    raise DirectorError(
        "the director's plan was refused twice; last reasons: "
        + "; ".join(errors))


def _house_ask(**kwargs: Any) -> Any:
    from yui_shared import models

    return models.complete_json(
        "video-studio", temperature=0.4, think=False, **kwargs)


def plan_total(clips: list[dict]) -> float:
    return round(sum(float(c.get("duration")
                           or float(c["end"]) - float(c["start"]))
                     for c in clips), 2)


def refit(segment: dict, duration_source: float) -> dict:
    """Re-fit one segment after a review nudge: audio length
    drives duration when present, video extends/holds/trims."""
    audio, video = segment.get("audio"), segment["video"]
    if audio is not None:
        segment["duration"] = round(
            float(audio["end"]) - float(audio["start"]), 2)
    seg_duration = float(segment["duration"])
    video["source_end"] = video.get("source_end", video["end"])
    video["end"] = round(min(
        duration_source or video["start"] + seg_duration,
        video["start"] + seg_duration), 2)
    video["hold_seconds"] = round(max(
        0.0, seg_duration - (video["end"] - video["start"])), 2)
    segment["start"] = video["start"]
    segment["end"] = round(video["start"] + seg_duration, 2)
    return segment
