"""Analysis and rendering: ffmpeg does the cutting, code the judging.

Analysis, cached per source, in stage order:
  probe     duration, size, fps, audio streams (ffmpeg -i, parsed)
  audio     per-second loudness, silence spans, loud peaks, from a
            16 kHz mono wav the transcriber also reads
  transcribe  Whisper word timestamps, only when there is audio;
            no audio / no speech is stated, visual-only continues
  watch     timestamp-labelled contact sheets per window, read by
            the judge model into descriptions and scores

Rendering trims and normalises each clip and joins with hard
cuts, original audio kept, tiny fades at joins, a retimed SRT
always, burn-in captions when the toggle is on, and the finished
MP4 verified before it is called done.

Every ffmpeg call is built by a pure function here so tests prove
the command sets with fakes; the runner is one replaceable name.
"""

from __future__ import annotations

import math
import re
import subprocess
import wave
from pathlib import Path
from typing import Any, Callable

try:
    from . import ears, store, vlm
except ImportError:  # pragma: no cover - standalone tests
    import ears, store, vlm  # type: ignore[no-redef]

FRAMES_PER_SHEET = 12
SHEET_COLUMNS = 4


class PipelineError(Exception):
    """A stage failed; the words name the first failure."""


def ffmpeg() -> str:
    """The house ffmpeg, or a stated refusal naming the press."""
    try:
        from yui_shared.ffmpeg import ffmpeg_path

        found = ffmpeg_path()
    except Exception:  # noqa: BLE001 - standalone: PATH only
        import shutil

        found = shutil.which("ffmpeg")
    if not found:
        raise PipelineError(
            "no ffmpeg was found on this machine. Press Install "
            "ffmpeg on the console, then try again.")
    return found


def run_command(argv: list[str], *, log: Path | None = None) -> str:
    """Run one command, returning its combined output; a failure
    raises PipelineError carrying the tail of the log."""
    done = subprocess.run(argv, capture_output=True, text=True,
                          timeout=60 * 60)
    output = (done.stdout or "") + (done.stderr or "")
    if log is not None:
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a", encoding="utf-8") as handle:
            handle.write("$ " + " ".join(argv) + "\n" + output + "\n")
    if done.returncode != 0:
        tail = "\n".join(output.strip().splitlines()[-6:])
        raise PipelineError(
            f"{Path(argv[0]).name} failed ({done.returncode}): {tail}")
    return output


# What runs a command: a name tests replace.
_run = run_command


# ------------------------------------------------------------------
# Probe

_DURATION = re.compile(r"Duration:\s*(\d+):(\d+):([\d.]+)")
_VIDEO = re.compile(
    r"Stream #\d+:\d+.*Video:\s*(\w+).*?(\d{2,5})x(\d{2,5})"
    r"(?:.*?([\d.]+)\s*fps)?")
_AUDIO = re.compile(r"Stream #\d+:\d+.*Audio:\s*(\w+)")


def parse_probe(output: str) -> dict:
    """Duration, size, fps and audio presence from ffmpeg -i."""
    duration = 0.0
    match = _DURATION.search(output)
    if match:
        hours, minutes, seconds = match.groups()
        duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    video = _VIDEO.search(output)
    return {
        "duration": round(duration, 2),
        "codec": video.group(1) if video else "",
        "width": int(video.group(2)) if video else 0,
        "height": int(video.group(3)) if video else 0,
        "fps": float(video.group(4)) if video and video.group(4) else 0.0,
        "has_audio": bool(_AUDIO.search(output)),
        "audio_codec": (_AUDIO.search(output).group(1)
                        if _AUDIO.search(output) else ""),
    }


def probe(source: Path) -> dict:
    if not source.is_file():
        raise PipelineError(
            f"the source video is not at {source} any more")
    # ffmpeg -i with no output exits non-zero and prints the probe;
    # that print is the answer, not a failure.
    done = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(source)],
                          capture_output=True, text=True, timeout=120)
    info = parse_probe((done.stdout or "") + (done.stderr or ""))
    if info["duration"] <= 0:
        raise PipelineError(
            f"ffmpeg could not read a duration from {source.name}; "
            "is it a whole video file?")
    return info


# ------------------------------------------------------------------
# Audio map

def extract_wav(source: Path, target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    _run([ffmpeg(), "-y", "-i", str(source), "-vn", "-ac", "1",
          "-ar", "16000", "-c:a", "pcm_s16le", str(target)])
    return target


def audio_map(wav_path: Path) -> dict:
    """Per-second RMS loudness, silence spans and loud peaks."""
    with wave.open(str(wav_path), "rb") as handle:
        rate = handle.getframerate()
        frames = handle.readframes(handle.getnframes())
    samples = [int.from_bytes(frames[i:i + 2], "little", signed=True)
               for i in range(0, len(frames) - 1, 2)]
    per_second: list[float] = []
    for start in range(0, len(samples), rate):
        chunk = samples[start:start + rate]
        if not chunk:
            break
        rms = math.sqrt(sum(s * s for s in chunk) / len(chunk))
        per_second.append(round(rms / 32768.0, 4))
    silence = _spans([level < 0.01 for level in per_second])
    peaks = _peaks(per_second)
    return {"per_second": per_second, "silence": silence,
            "peaks": peaks,
            "loudest": max(per_second) if per_second else 0.0}


def _spans(flags: list[bool], minimum: int = 2) -> list[dict]:
    spans, start = [], None
    for n, flag in enumerate(flags + [False]):
        if flag and start is None:
            start = n
        elif not flag and start is not None:
            if n - start >= minimum:
                spans.append({"start": float(start), "end": float(n)})
            start = None
    return spans


def _peaks(per_second: list[float]) -> list[dict]:
    """Loud moments: seconds well above the median, grouped."""
    if not per_second:
        return []
    ordered = sorted(per_second)
    median = ordered[len(ordered) // 2]
    threshold = max(0.08, median * 3)
    loud = [level >= threshold for level in per_second]
    return [{"start": float(max(0, s["start"] - 2)),
             "end": float(s["end"] + 2)}
            for s in _spans(loud, minimum=1)][:40]


# ------------------------------------------------------------------
# Windows and contact sheets

def window_plan(duration: float, max_windows: int = 120) -> list[dict]:
    """Bounded watching: window size adapts to length so the judge
    reads at most max_windows contact sheets, however long the
    source is. Short sources get fine windows."""
    if duration <= 0:
        return []
    count = min(max_windows, max(1, math.ceil(duration / 20.0)))
    size = duration / count
    return [{"start": round(n * size, 2),
             "end": round(min(duration, (n + 1) * size), 2)}
            for n in range(count)]


def frame_times(window: dict, count: int = FRAMES_PER_SHEET) -> list[float]:
    span = window["end"] - window["start"]
    return [round(window["start"] + span * (n + 0.5) / count, 2)
            for n in range(count)]


def extract_frame(source: Path, at: float, target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    _run([ffmpeg(), "-y", "-ss", f"{at:.2f}", "-i", str(source),
          "-frames:v", "1", "-vf", "scale=320:-2", str(target)])
    return target


def contact_sheet(frames: list[tuple[float, Path]], target: Path) -> Path:
    """One labelled grid the judge reads: each frame carries its
    timestamp, so a description can name when things happen."""
    from PIL import Image, ImageDraw

    columns = SHEET_COLUMNS
    rows = math.ceil(len(frames) / columns)
    cell_w, cell_h, label_h = 320, 180, 22
    sheet = Image.new("RGB", (columns * cell_w,
                              rows * (cell_h + label_h)), "black")
    draw = ImageDraw.Draw(sheet)
    for n, (at, path) in enumerate(frames):
        x = (n % columns) * cell_w
        y = (n // columns) * (cell_h + label_h)
        try:
            picture = Image.open(path).convert("RGB")
            picture.thumbnail((cell_w, cell_h))
            sheet.paste(picture, (x, y + label_h))
        except Exception:  # noqa: BLE001 - a missing frame is black
            pass
        draw.text((x + 6, y + 5), f"{at:.1f}s", fill="white")
    target.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(target, quality=85)
    return target


WATCH_SYSTEM = (
    "You watch contact sheets from a home video. Each frame is "
    "labelled with its timestamp in seconds. Answer with one JSON "
    "object: {\"description\": \"what happens in this window, who "
    "or what is prominent, any names, numbers or words visible\", "
    "\"scores\": {\"action\": 0-10, \"celebration\": 0-10, "
    "\"close_up\": 0-10, \"talking\": 0-10}}. Scores are plain "
    "judgements: action is how much is happening, celebration is "
    "cheering or triumph, close_up is hands or the work filling "
    "the frame, talking is a person speaking to camera."
)


def watch_window(judge: Any, sheet: Path, window: dict) -> dict:
    """One window described by the judge; an unusable answer is a
    stated description, never a silent blank window."""
    from PIL import Image

    picture = Image.open(sheet).convert("RGB")
    try:
        answer = judge.ask_json(
            WATCH_SYSTEM,
            [f"Window {window['start']:.1f}s to {window['end']:.1f}s "
             "of the source video."],
            [(picture, "contact sheet, frames labelled by second")])
    except Exception as exc:  # noqa: BLE001 - stated in place
        return {**window, "description":
                f"(the judge could not describe this window: {exc})",
                "scores": {}}
    scores = {}
    for key, value in (answer.get("scores") or {}).items():
        try:
            scores[str(key)] = max(0, min(10, float(value)))
        except (TypeError, ValueError):
            continue
    return {**window,
            "description": " ".join(
                str(answer.get("description") or "").split()),
            "scores": scores}


# ------------------------------------------------------------------
# Analysis orchestration

def analyse(project: dict, conf: dict, *,
            say: Callable[[str, str], None],
            transcriber: Callable[..., dict] | None = None,
            judge_factory: Callable[[], Any] | None = None,
            card_turn: Callable[..., Any] | None = None) -> dict:
    """Run the unfinished analysis stages for one project, caching
    each into analysis.json. `say(stage, progress)` reports.
    Finished stages are not redone; a failed stage raises with the
    reason and stops (cheap-first, no fallback)."""
    project_id = project["id"]
    source = store.source_path(project)
    analysis = store.load_analysis(project_id) or {}
    stages = project["stages"]

    def stage_done(name: str, note: str = "") -> None:
        stages[name] = {"state": "done", "note": note, "progress": ""}
        store.save_analysis(project_id, analysis)
        store.change_project(
            project_id, lambda p: p.__setitem__("stages", stages))

    if stages["probe"]["state"] != "done":
        say("probe", "reading the video")
        analysis["probe"] = probe(source)
        stage_done("probe",
                   f"{analysis['probe']['duration']:.0f}s, "
                   f"{analysis['probe']['width']}x"
                   f"{analysis['probe']['height']}")
    info = analysis["probe"]
    folder = store.project_dir(project_id)
    wav = folder / "audio.wav"

    if stages["audio"]["state"] != "done":
        if info["has_audio"]:
            say("audio", "mapping loudness and silence")
            extract_wav(source, wav)
            analysis["audio"] = audio_map(wav)
            stage_done("audio",
                       f"{len(analysis['audio']['peaks'])} loud "
                       "moments")
        else:
            analysis["audio"] = {"per_second": [], "silence": [],
                                 "peaks": [], "loudest": 0.0}
            stage_done("audio", "no audio track")

    if stages["transcribe"]["state"] != "done":
        if not info["has_audio"]:
            analysis["transcript"] = {"language": "", "utterances": [],
                                      "note": "no audio track"}
            stage_done("transcribe",
                       "no audio track - visual only")
        else:
            say("transcribe", "Whisper is listening")
            transcribe = transcriber or (
                lambda: _transcribe_with_card(wav, conf, card_turn))
            try:
                transcript = transcribe()
            except ears.Unavailable as exc:
                raise PipelineError(str(exc)) from exc
            analysis["transcript"] = transcript
            count = len(transcript.get("utterances") or [])
            if count:
                stage_done("transcribe", f"{count} utterances")
            else:
                transcript["note"] = "no speech found"
                stage_done("transcribe",
                           "no speech found - visual only")

    if stages["watch"]["state"] != "done":
        windows = window_plan(
            info["duration"],
            int(conf.get("max_windows") or 120))
        done_windows = {round(w["start"], 2): w
                        for w in analysis.get("windows") or []}
        frames = store.frames_dir(project_id)
        sheets = []
        for n, window in enumerate(windows):
            if round(window["start"], 2) in done_windows:
                continue
            say("watch", f"contact sheet {n + 1} of {len(windows)}")
            shots = []
            for m, at in enumerate(frame_times(window)):
                shot = frames / f"w{n:03d}-{m:02d}.jpg"
                if not shot.is_file():
                    extract_frame(source, at, shot)
                shots.append((at, shot))
            sheet = frames / f"sheet-{n:03d}.jpg"
            contact_sheet(shots, sheet)
            sheets.append((window, sheet))
        if sheets:
            judge = (judge_factory or
                     (lambda: _judge_with_card(conf, card_turn)))()
            try:
                for n, (window, sheet) in enumerate(sheets):
                    say("watch",
                        f"watching window {n + 1} of {len(sheets)}")
                    done_windows[round(window["start"], 2)] = \
                        watch_window(judge, sheet, window)
                    analysis["windows"] = [
                        done_windows[key]
                        for key in sorted(done_windows)]
                    store.save_analysis(project_id, analysis)
            finally:
                close = getattr(judge, "close", None)
                if close:
                    close()
        analysis["windows"] = [done_windows[key]
                               for key in sorted(done_windows)]
        stage_done("watch", f"{len(analysis['windows'])} windows")
    return analysis


def _card_context(model: str, gb: float,
                  card_turn: Callable[..., Any] | None):
    """A turn on the card: the house queue when the shared package
    has it, the old hold otherwise, nothing standalone."""
    import contextlib

    if card_turn is not None:
        return card_turn(model, gb)
    try:
        from yui_shared import card
    except Exception:  # noqa: BLE001 - standalone
        return contextlib.nullcontext()
    turn = getattr(card, "turn", None)
    if turn is not None:
        return turn(model, gb=gb, who="video-studio")
    return card.hold()


def _transcribe_with_card(wav: Path, conf: dict,
                          card_turn) -> dict:
    name = str(conf.get("whisper_model") or ears.MODEL_NAME)
    with _card_context(f"whisper:{name}", ears.CARD_GB, card_turn):
        return ears.transcribe(
            wav, name=name,
            extra_caches=[conf.get("model_cache") or ""])


def _judge_with_card(conf: dict, card_turn):
    name = str(conf.get("vlm_model") or vlm.MODEL_ID)
    context = _card_context(name, vlm.CARD_GB, card_turn)
    context.__enter__()
    try:
        judge = vlm.Vlm(name,
                        extra_caches=[conf.get("model_cache") or ""])
    except vlm.Unavailable as exc:
        context.__exit__(None, None, None)
        raise PipelineError(str(exc)) from exc
    original_close = judge.close

    def close() -> None:
        try:
            original_close()
        finally:
            context.__exit__(None, None, None)

    judge.close = close  # type: ignore[method-assign]
    return judge


# ------------------------------------------------------------------
# Captions

def _srt_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    hours = int(seconds // 3600)
    minutes = int(seconds % 3600 // 60)
    whole = int(seconds % 60)
    millis = int(round((seconds - int(seconds)) * 1000))
    if millis == 1000:
        whole += 1
        millis = 0
    return f"{hours:02d}:{minutes:02d}:{whole:02d},{millis:03d}"


def retimed_srt(clips: list[dict], transcript: dict) -> str:
    """Captions for the edit: each utterance inside a segment's
    AUDIO pick, shifted to where that segment lands. B-roll
    segments caption the narration, not the picture."""
    entries: list[tuple[float, float, str]] = []
    offset = 0.0
    utterances = transcript.get("utterances") or []
    for clip in clips:
        seg_duration = float(clip.get("duration")
                             or float(clip["end"]) - float(clip["start"]))
        audio = clip.get("audio")
        if audio is not None:
            start, end = float(audio["start"]), float(audio["end"])
            for utterance in utterances:
                u_start, u_end = float(utterance["start"]), \
                    float(utterance["end"])
                if u_end <= start or u_start >= end:
                    continue
                entries.append((
                    offset + max(0.0, u_start - start),
                    offset + min(seg_duration, u_end - start),
                    str(utterance.get("text") or "").strip()))
        offset += seg_duration
    lines = []
    for n, (start, end, text) in enumerate(
            [e for e in entries if e[2]], 1):
        lines += [str(n), f"{_srt_time(start)} --> {_srt_time(end)}",
                  text, ""]
    return "\n".join(lines)


# ------------------------------------------------------------------
# Rendering

def clip_command(ffmpeg_path: str, source: Path, clip: dict,
                 target: Path, *, width: int, height: int,
                 has_audio: bool) -> list[str]:
    """One timeline segment rendered from its two tracks: video
    from the video pick (extended, held with tpad, or trimmed to
    the segment duration), audio from the audio pick, which may
    come from a different time in the source. No audio pick, or
    no audio in the source, is silence under the picture."""
    video = clip.get("video") or clip
    audio = clip.get("audio")
    length = float(clip.get("duration")
                   or float(video["end"]) - float(video["start"]))
    fade_out = max(0.0, length - 0.05)
    video_filter = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,"
        f"tpad=stop_mode=clone:stop_duration={length:.2f},"
        f"trim=duration={length:.2f},setpts=PTS-STARTPTS,"
        f"fade=t=in:st=0:d=0.03,fade=t=out:st={fade_out:.2f}:d=0.03")
    argv = [ffmpeg_path, "-y",
            "-ss", f"{float(video['start']):.2f}",
            "-i", str(source)]
    if audio is not None and has_audio:
        argv += ["-ss", f"{float(audio['start']):.2f}",
                 "-i", str(source)]
        audio_map = "1:a"
    else:
        argv += ["-f", "lavfi", "-t", f"{length:.2f}",
                 "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
        audio_map = "1:a"
    argv += ["-map", "0:v", "-map", audio_map,
             "-vf", video_filter,
             "-af", "aresample=48000,apad,"
                    f"atrim=duration={length:.2f},"
                    f"afade=t=in:st=0:d=0.03,"
                    f"afade=t=out:st={fade_out:.2f}:d=0.03",
             "-ac", "2", "-t", f"{length:.2f}",
             "-c:v", "libx264", "-preset", "medium", "-crf", "18",
             "-c:a", "aac", "-b:a", "160k", str(target)]
    return argv


def join_command(ffmpeg_path: str, list_file: Path, target: Path,
                 srt: Path | None) -> list[str]:
    """Join the normalised clips; burn captions when asked."""
    argv = [ffmpeg_path, "-y", "-f", "concat", "-safe", "0",
            "-i", str(list_file)]
    if srt is not None:
        escaped = str(srt).replace("\\", "/").replace(":", "\\:")
        argv += ["-vf",
                 f"subtitles='{escaped}':force_style="
                 "'FontSize=18,Outline=2,MarginV=24'",
                 "-c:v", "libx264", "-preset", "medium", "-crf", "18"]
    else:
        argv += ["-c:v", "copy"]
    argv += ["-c:a", "copy", "-movflags", "+faststart", str(target)]
    return argv


def render(project: dict, edit: dict, analysis: dict, *,
           say: Callable[[str], None]) -> dict:
    """Render one edit's plan to a verified MP4 plus its SRT."""
    clips = edit.get("clips") or []
    if not clips:
        raise PipelineError("the plan has no clips to render")
    source = store.source_path(project)
    info = analysis.get("probe") or {}
    width = int(info.get("width") or 1920)
    height = int(info.get("height") or 1080)
    width -= width % 2
    height -= height % 2
    renders = store.renders_dir(project["id"])
    renders.mkdir(parents=True, exist_ok=True)
    work = renders / f".{edit['id']}-clips"
    work.mkdir(parents=True, exist_ok=True)
    log = renders / f"{edit['id']}.log"
    ffmpeg_path = ffmpeg()
    pieces = []
    for n, clip in enumerate(clips, 1):
        say(f"cutting clip {n} of {len(clips)}")
        piece = work / f"clip-{n:03d}.mp4"
        try:
            _run(clip_command(
                ffmpeg_path, source, clip, piece, width=width,
                height=height,
                has_audio=bool(info.get("has_audio"))), log=log)
        except PipelineError as exc:
            raise PipelineError(
                f"segment {n} could not be cut: {exc} "
                "(ffmpeg's log is with the render)") from exc
        pieces.append(piece)
    srt_text = retimed_srt(clips, analysis.get("transcript") or {})
    srt = renders / f"{edit['id']}.srt"
    srt.write_text(srt_text, encoding="utf-8")
    list_file = work / "join.txt"
    list_file.write_text(
        "".join(f"file '{piece.as_posix()}'\n" for piece in pieces),
        encoding="utf-8")
    target = renders / f"{edit['id']}.mp4"
    say("joining the clips")
    burn = srt if edit.get("captions") and srt_text.strip() else None
    _run(join_command(ffmpeg_path, list_file, target, burn), log=log)
    say("verifying the finished video")
    check = probe(target)
    expected = sum(float(c.get("duration")
                         or float(c["end"]) - float(c["start"]))
                   for c in clips)
    if abs(check["duration"] - expected) > max(2.0, expected * 0.1):
        raise PipelineError(
            f"the finished video is {check['duration']:.1f}s "
            f"against the plan's {expected:.1f}s; not calling it done")
    if not check["has_audio"]:
        raise PipelineError(
            "the finished video has no audio track; not calling "
            "it done")
    for piece in pieces:
        piece.unlink(missing_ok=True)
    list_file.unlink(missing_ok=True)
    work.rmdir()
    return {"file": target.name, "srt": srt.name,
            "duration": check["duration"],
            "bytes": target.stat().st_size}
