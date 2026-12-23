"""The director: presets, the segment catalogue, and the edit plan.

The house model picks clips from a catalogue the analysis built -
transcript utterances, watched windows, crowd-noise peaks - and
answers with an ordered clip list naming the segments each clip
comes from. Code holds it to that catalogue: a plan that invents
footage, runs past the source, misses the target length, breaks
chronology when chronology was demanded, or gives no why is refused
with the errors named, retried once, then failed in words. Nothing
here renders; a bad plan costs a model ask, never a render.

Presets are editable prompt text, not modes: picking one fills the
prompt box and the defaults, and every word can be changed.
"""

from __future__ import annotations

import json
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
            "For example: how to use those Lego advent calendar "
            "Legos to make something cool to put on the shelf."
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
            "reaction after it, crowd audio kept. Skip stoppages, "
            "warm-ups and anything where nothing is happening."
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

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "clips": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "start": {"type": "number"},
                    "end": {"type": "number"},
                    "segments": {"type": "array",
                                 "items": {"type": "string"}},
                    "why": {"type": "string"},
                },
                "required": ["start", "end", "segments", "why"],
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
    "target length. Answer with an ordered list of clips that tell "
    "the story the prompt asked for. Every clip must name the "
    "catalogue segment ids it is taken from, stay inside those "
    "segments' times, and carry one short line of why it is in. "
    "Never invent footage that is not in the catalogue. Speech "
    "clips should cover whole utterances. Highlight clips should "
    "start a little before the moment and end a little after the "
    "reaction. Keep the total close to the target length."
)


class DirectorError(Exception):
    """The plan could not be made; the words are the answer."""


def catalogue(analysis: dict) -> list[dict]:
    """The segment catalogue from a finished analysis: utterances,
    windows and peaks under stable ids the director must name."""
    segments: list[dict] = []
    transcript = analysis.get("transcript") or {}
    for n, utterance in enumerate(transcript.get("utterances") or [], 1):
        segments.append({
            "id": f"u{n}", "kind": "utterance",
            "start": round(float(utterance["start"]), 2),
            "end": round(float(utterance["end"]), 2),
            "text": str(utterance.get("text") or "").strip(),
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
    """Widen a speech clip to whole words: never cut mid-word."""
    inside = [w for w in words
              if float(w["end"]) > start and float(w["start"]) < end]
    if not inside:
        return start, end
    return (min(start, float(inside[0]["start"])),
            max(end, float(inside[-1]["end"])))


def validate_plan(answer: Any, segments: list[dict], *,
                  duration: float, target_seconds: float,
                  chronological: bool, preset: str,
                  words: list[dict]) -> tuple[list[dict], list[str]]:
    """(clips, errors): the director's answer held to the catalogue.

    Clips come back snapped/padded and ready to review only when
    errors is empty; otherwise the errors name every problem, for
    the one retry."""
    errors: list[str] = []
    if not isinstance(answer, dict) \
            or not isinstance(answer.get("clips"), list):
        return [], ["the answer holds no clips list"]
    raw = answer["clips"]
    if not raw:
        return [], ["the plan has no clips"]
    if len(raw) > MAX_CLIPS:
        errors.append(f"the plan has {len(raw)} clips, "
                      f"more than the {MAX_CLIPS} allowed")
    by_id = {s["id"]: s for s in segments}
    clips: list[dict] = []
    for n, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            errors.append(f"clip {n} is not an object")
            continue
        try:
            start = float(item["start"])
            end = float(item["end"])
        except (KeyError, TypeError, ValueError):
            errors.append(f"clip {n} has no usable start/end")
            continue
        named = [str(s) for s in item.get("segments") or []]
        why = " ".join(str(item.get("why") or "").split())
        if not why:
            errors.append(f"clip {n} gives no why")
        if not named:
            errors.append(f"clip {n} names no catalogue segments")
        unknown = [s for s in named if s not in by_id]
        if unknown:
            errors.append(
                f"clip {n} names segments not in the catalogue: "
                + ", ".join(unknown))
            continue
        grounded = [by_id[s] for s in named]
        if grounded and not any(
                g["start"] - 5 <= end and start <= g["end"] + 5
                for g in grounded):
            errors.append(
                f"clip {n} ({start:.1f}-{end:.1f}s) does not overlap "
                "the segments it names")
        if start < 0 or end > duration:
            errors.append(
                f"clip {n} ({start:.1f}-{end:.1f}s) runs outside "
                f"the source (0-{duration:.1f}s)")
        if end - start < MIN_CLIP:
            errors.append(f"clip {n} is shorter than {MIN_CLIP}s")
        if end - start > MAX_CLIP:
            errors.append(f"clip {n} is longer than {MAX_CLIP:.0f}s")
        kinds = {g["kind"] for g in grounded}
        if "utterance" in kinds:
            start, end = snap_to_words(start, end, words)
        elif preset == "game-highlights" or "peak" in kinds:
            start = max(0.0, start - HIGHLIGHT_LEAD_IN)
            end = min(duration, end + HIGHLIGHT_REACTION)
        clips.append({
            "start": round(start, 2), "end": round(end, 2),
            "segments": named, "why": why,
            "source_line": " ".join(
                g["text"] for g in grounded if g["text"])[:300],
        })
    if chronological:
        starts = [c["start"] for c in clips]
        if starts != sorted(starts):
            errors.append(
                "the clips are not in chronological order, which "
                "this edit demands")
    total = sum(c["end"] - c["start"] for c in clips)
    tolerance = max(0.35 * target_seconds, 20.0)
    if clips and abs(total - target_seconds) > tolerance:
        errors.append(
            f"the plan totals {total:.0f}s against a "
            f"{target_seconds:.0f}s target")
    return (clips if not errors else []), errors


def direct(analysis: dict, *, prompt: str, preset: str,
           target_seconds: float, chronological: bool,
           config: Any,
           ask: Callable[..., Any] | None = None) -> list[dict]:
    """Ask the house model for the plan; validate; retry once with
    the errors named; a second bad plan fails in words.

    `config` is the house config the press was handed, threaded
    through because the route reads the house's key and this app's
    entry out of it - an ask carrying none is refused before any
    model is asked (the Storybook director's lesson)."""
    segments = catalogue(analysis)
    if not segments:
        raise DirectorError(
            "the analysis found nothing to cut from - no speech and "
            "no watched windows - so there is no plan to make")
    duration = float((analysis.get("probe") or {}).get("duration") or 0)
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
    for attempt in (1, 2):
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
        except Exception as exc:  # noqa: BLE001 - reason is the answer
            raise DirectorError(
                "the house model could not direct the edit: "
                + " ".join(str(exc).split())) from exc
        if isinstance(answer, str):
            try:
                answer = json.loads(answer)
            except ValueError:
                answer = None
        clips, errors = validate_plan(
            answer, segments, duration=duration,
            target_seconds=target_seconds,
            chronological=chronological, preset=preset,
            words=_words(analysis))
        if clips:
            return clips
    raise DirectorError(
        "the director's plan was refused twice; last reasons: "
        + "; ".join(errors))


def _house_ask(**kwargs: Any) -> Any:
    from yui_shared import models

    return models.complete_json(
        "video-studio", temperature=0.4, think=False, **kwargs)


def plan_total(clips: list[dict]) -> float:
    return round(sum(float(c["end"]) - float(c["start"])
                     for c in clips), 2)
