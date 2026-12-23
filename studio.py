"""The video studio itself: projects, edits, models, and the work.

The page's presses land here. Directing happens in a press, in
this process, because the house-model ask needs the config the
press was handed; the worker process only analyses and renders
the plan it was handed. When analysis finishes while the page is
open, the page asks for the directing itself; a Run also directs
anything waiting, so closing the page loses nothing.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

try:
    from . import director, ears, jobs, pipeline, store, vlm
except ImportError:  # pragma: no cover - standalone tests
    import director, ears, jobs, pipeline, store, vlm  # type: ignore[no-redef]

MAX_CHUNK = 16 * 1024 * 1024


class Refused(Exception):
    """A press refused in plain words; the page shows them."""


def _ok(message: str = "", **extra: Any) -> dict:
    return {"ok": True, "message": message, **extra}


def _project(project_id: str) -> dict:
    project = store.load_project(str(project_id or ""))
    if project is None:
        raise Refused("that project is not here any more")
    return project


def _edit(project: dict, edit_id: str) -> dict:
    for edit in project.get("edits") or []:
        if edit.get("id") == edit_id:
            return edit
    raise Refused("that edit is not here any more")


def _save_edit(project_id: str, edit: dict) -> None:
    def change(project: dict) -> None:
        edits = project.get("edits") or []
        for n, existing in enumerate(edits):
            if existing.get("id") == edit["id"]:
                edits[n] = edit
                break
        else:
            edits.append(edit)
        project["edits"] = edits

    store.change_project(project_id, change)


# ------------------------------------------------------------------
# Models

def model_entries(conf: dict | None = None) -> list[dict]:
    conf = conf or store.settings()
    cache = [conf.get("model_cache") or ""]
    state = store.load_models_state()
    entries = [
        {"key": "whisper",
         "label": f"Whisper ({conf['whisper_model']}) - the ears",
         "present": ears.present(str(conf["whisper_model"]), cache)},
        {"key": "vlm",
         "label": f"Judge model ({conf['vlm_model']}) - the eyes",
         "present": vlm.present(str(conf["vlm_model"]), cache)},
    ]
    for entry in entries:
        job = jobs.active("download-model", model=entry["key"])
        entry["downloading"] = bool(job)
        entry["stage"] = (job or {}).get("stage", "")
        entry["error"] = str(state.get(entry["key"], {}).get("error", ""))
    return entries


def download_model(key: Any) -> dict:
    conf = store.settings()
    entry = next((e for e in model_entries(conf)
                  if e["key"] == str(key or "")), None)
    if entry is None:
        raise Refused("that is not one of the studio's models")
    if entry["present"]:
        return _ok("already on this machine")
    if entry["downloading"]:
        return _ok("already downloading")
    state = store.load_models_state()
    state[entry["key"]] = {"error": ""}
    store.save_models_state(state)
    job = jobs.create("download-model", model=entry["key"])
    jobs.launch(job["id"])
    return _ok(f"downloading {entry['label']}")


def _do_download(job: dict) -> None:
    conf = store.settings()
    cache = [conf.get("model_cache") or ""]
    jobs.update(job["id"], stage="downloading")
    if job["model"] == "whisper":
        ears.download(str(conf["whisper_model"]), cache)
    else:
        from huggingface_hub import snapshot_download

        target = conf.get("model_cache") or str(vlm.caches()[0] or "")
        snapshot_download(str(conf["vlm_model"]),
                          cache_dir=target or None)


# ------------------------------------------------------------------
# Getting a video in

def begin_upload(filename: Any, total_bytes: Any) -> dict:
    try:
        meta = store.begin_upload(str(filename or ""),
                                  int(total_bytes or 0))
    except (TypeError, ValueError) as exc:
        raise Refused(str(exc)) from exc
    return _ok("", upload=meta, chunk_bytes=MAX_CHUNK)


def append_chunk(upload_id: Any, offset: Any, data: bytes) -> dict:
    try:
        meta = store.append_chunk(str(upload_id or ""),
                                  int(offset or 0), data)
    except (TypeError, ValueError) as exc:
        raise Refused(str(exc)) from exc
    return _ok("", upload=meta)


def finish_upload(upload_id: Any) -> dict:
    try:
        project = store.finish_upload(str(upload_id or ""))
    except ValueError as exc:
        raise Refused(str(exc)) from exc
    queue_analysis(project["id"])
    return _ok(f"{project['name']} is in; analysis is queued",
               project_id=project["id"])


def take_inbox(name: Any) -> dict:
    conf = store.settings()
    try:
        project = store.take_inbox_video(
            str(conf.get("inbox_folder") or ""), str(name or ""))
    except ValueError as exc:
        raise Refused(str(exc)) from exc
    queue_analysis(project["id"])
    return _ok(f"{project['name']} is in; analysis is queued",
               project_id=project["id"])


# ------------------------------------------------------------------
# Analysis jobs

def queue_analysis(project_id: str) -> dict:
    project = _project(project_id)
    if project["analysis_state"] == "done":
        return _ok("analysis is already done")
    running = jobs.active("analyse", project_id=project_id)
    if running:
        return _ok("analysis is already running")

    def reset(record: dict) -> None:
        record["analysis_state"] = "running"
        record["analysis_error"] = ""
        for stage in record["stages"].values():
            if stage["state"] == "failed":
                stage["state"] = "waiting"
                stage["note"] = ""

    store.change_project(project_id, reset)
    job = jobs.create("analyse", project_id=project_id)
    jobs.launch(job["id"])
    return _ok("analysis queued")


def _do_analyse(job: dict) -> None:
    project_id = job["project_id"]
    project = _project(project_id)
    conf = store.settings()
    release = jobs.take_card_lock(job["id"])
    current = {"stage": "probe"}
    try:
        def say(stage: str, progress: str) -> None:
            current["stage"] = stage
            jobs.update(job["id"], stage=f"{stage}: {progress}")
            def mark(record: dict) -> None:
                record["stages"][stage] = {
                    "state": "running", "note": "",
                    "progress": progress}
            store.change_project(project_id, mark)

        pipeline.analyse(project, conf, say=say)
    except Exception as exc:  # noqa: BLE001 - stated on the project
        def fail(record: dict) -> None:
            record["analysis_state"] = "failed"
            record["analysis_error"] = str(exc)
            stage = record["stages"].get(current["stage"])
            if stage and stage["state"] != "done":
                stage["state"] = "failed"
                stage["note"] = str(exc)
                stage["progress"] = ""
        store.change_project(project_id, fail)
        raise
    finally:
        release()

    def done(record: dict) -> None:
        record["analysis_state"] = "done"
        record["analysis_error"] = ""
        for edit in record.get("edits") or []:
            if edit["state"] == "waiting-analysis":
                edit["state"] = "ready-to-direct"

    store.change_project(project_id, done)


# ------------------------------------------------------------------
# Edits and directing

def parse_target(value: Any, default: float) -> float:
    """A target length as seconds or minutes:seconds."""
    if isinstance(value, (int, float)) and value > 0:
        return float(value)
    text = str(value or "").strip()
    if ":" in text:
        minutes, _, seconds = text.partition(":")
        try:
            return int(minutes) * 60 + float(seconds)
        except ValueError:
            pass
    try:
        return float(text)
    except ValueError:
        return float(default)


def create_edit(project_id: Any, fields: dict, config: Any) -> dict:
    project = _project(str(project_id or ""))
    preset_key = str(fields.get("preset") or "free")
    preset = director.PRESETS.get(preset_key,
                                  director.PRESETS["free"])
    prompt = " ".join(str(fields.get("prompt") or "").split())
    if not prompt:
        raise Refused("give the edit an idea first - what should "
                      "the finished video say or show?")
    edit = {
        "id": store.new_id(),
        "created_at": store.now(),
        "preset": preset_key,
        "prompt": prompt,
        "target_seconds": parse_target(
            fields.get("target_seconds"), preset["target_seconds"]),
        "chronological": bool(fields.get(
            "chronological", preset["chronological"])),
        "captions": bool(fields.get("captions", preset["captions"])),
        "render_straight": bool(fields.get("render_straight")),
        "state": "waiting-analysis",
        "clips": [], "edit_notes": [],
        "total_seconds": 0.0, "error": "",
        "render": None,
    }
    if edit["target_seconds"] < 10:
        raise Refused("the target length is under 10 seconds; "
                      "give the edit room to tell the story")
    _save_edit(project["id"], edit)
    if project["analysis_state"] == "done":
        return direct_edit(project["id"], edit["id"], config)
    queue_analysis(project["id"])
    return _ok("edit saved; it directs itself when the analysis "
               "lands", edit_id=edit["id"])


def direct_edit(project_id: Any, edit_id: Any, config: Any,
                ask: Callable[..., Any] | None = None) -> dict:
    project = _project(str(project_id or ""))
    edit = _edit(project, str(edit_id or ""))
    if project["analysis_state"] != "done":
        raise Refused("the analysis is not done yet; the edit "
                      "directs itself when it lands")
    analysis = store.load_analysis(project["id"]) or {}
    edit["state"] = "directing"
    edit["error"] = ""
    _save_edit(project["id"], edit)
    try:
        plan = director.direct(
            analysis, prompt=edit["prompt"], preset=edit["preset"],
            target_seconds=float(edit["target_seconds"]),
            chronological=bool(edit["chronological"]),
            config=config, ask=ask)
    except director.DirectorError as exc:
        edit["state"] = "failed"
        edit["error"] = str(exc)
        _save_edit(project["id"], edit)
        raise Refused(str(exc)) from exc
    clips = plan["clips"]
    edit["clips"] = clips
    edit["edit_notes"] = plan.get("edit_notes") or []
    edit["total_seconds"] = director.plan_total(clips)
    edit["state"] = "plan"
    _save_edit(project["id"], edit)
    if edit.get("render_straight"):
        return queue_render(project["id"], edit["id"])
    return _ok(f"plan ready: {len(clips)} clips, "
               f"{edit['total_seconds']:.0f}s against a "
               f"{edit['target_seconds']:.0f}s target",
               edit_id=edit["id"])


def redirect_edit(project_id: Any, edit_id: Any, prompt: Any,
                  config: Any) -> dict:
    project = _project(str(project_id or ""))
    edit = _edit(project, str(edit_id or ""))
    text = " ".join(str(prompt or "").split())
    if text:
        edit["prompt"] = text
    edit["render_straight"] = False
    _save_edit(project["id"], edit)
    return direct_edit(project["id"], edit["id"], config)


# ------------------------------------------------------------------
# Plan review

def _plan_edit(project_id: Any, edit_id: Any) -> tuple[dict, dict]:
    project = _project(str(project_id or ""))
    edit = _edit(project, str(edit_id or ""))
    if not edit.get("clips"):
        raise Refused("this edit has no plan to change yet")
    if jobs.active("render", project_id=project["id"],
                   edit_id=edit["id"]):
        raise Refused("this edit is rendering; stop it before "
                      "changing the plan")
    return project, edit


def _after_plan_change(project: dict, edit: dict) -> dict:
    edit["total_seconds"] = director.plan_total(edit["clips"])
    if edit["state"] == "done":
        edit["state"] = "plan"
        edit["error"] = ("the plan changed after rendering; "
                         "render again for the new cut")
    _save_edit(project["id"], edit)
    return _ok(f"plan is now {len(edit['clips'])} clips, "
               f"{edit['total_seconds']:.0f}s")


def plan_remove(project_id: Any, edit_id: Any, index: Any) -> dict:
    project, edit = _plan_edit(project_id, edit_id)
    try:
        clip = edit["clips"].pop(int(index))
    except (TypeError, ValueError, IndexError) as exc:
        raise Refused("that clip is not in the plan") from exc
    return _after_plan_change(project, edit)


def plan_move(project_id: Any, edit_id: Any, index: Any,
              direction: Any) -> dict:
    project, edit = _plan_edit(project_id, edit_id)
    try:
        at = int(index)
        step = -1 if str(direction) == "up" else 1
        other = at + step
        if not (0 <= at < len(edit["clips"])
                and 0 <= other < len(edit["clips"])):
            raise IndexError
        edit["clips"][at], edit["clips"][other] = \
            edit["clips"][other], edit["clips"][at]
    except (TypeError, ValueError, IndexError) as exc:
        raise Refused("that clip cannot move that way") from exc
    return _after_plan_change(project, edit)


def plan_nudge(project_id: Any, edit_id: Any, index: Any,
               which: Any, seconds: Any,
               track: Any = "video") -> dict:
    """Nudge one track's start or end; the other track is
    untouched, and the segment re-fits by the stated rules."""
    project, edit = _plan_edit(project_id, edit_id)
    analysis = store.load_analysis(project["id"]) or {}
    duration = float((analysis.get("probe") or {}).get("duration")
                     or 0)
    track = str(track or "video")
    if track not in ("audio", "video"):
        raise Refused("nudge the audio track or the video track")
    try:
        clip = edit["clips"][int(index)]
        delta = float(seconds)
    except (TypeError, ValueError, IndexError) as exc:
        raise Refused("that segment is not in the plan") from exc
    if str(which) not in ("start", "end"):
        raise Refused("nudge the start or the end")
    picked = clip.get(track)
    if picked is None:
        raise Refused(f"this segment has no {track} track to nudge")
    picked[str(which)] = round(
        max(0.0, min(duration or 1e9,
                     float(picked[str(which)]) + delta)), 2)
    if float(picked["end"]) - float(picked["start"]) < 0.5:
        raise Refused("that would make the track vanish")
    director.refit(clip, duration)
    if clip["duration"] < director.MIN_CLIP:
        raise Refused(
            f"that would make the segment shorter than "
            f"{director.MIN_CLIP}s")
    return _after_plan_change(project, edit)


def plan_remove_track(project_id: Any, edit_id: Any, index: Any,
                      track: Any) -> dict:
    """Drop one track: audio becomes silence under the picture.
    The video track is the segment itself; remove the segment
    instead."""
    project, edit = _plan_edit(project_id, edit_id)
    if str(track) != "audio":
        raise Refused("only the audio track can be dropped; "
                      "remove the whole segment for its video")
    try:
        clip = edit["clips"][int(index)]
    except (TypeError, ValueError, IndexError) as exc:
        raise Refused("that segment is not in the plan") from exc
    clip["audio"] = None
    analysis = store.load_analysis(project["id"]) or {}
    director.refit(clip, float(
        (analysis.get("probe") or {}).get("duration") or 0))
    return _after_plan_change(project, edit)


def plan_match(project_id: Any, edit_id: Any, index: Any,
               track: Any) -> dict:
    """Replace one track's range with the other's - the quick
    way back to same-source audio/video for one segment."""
    project, edit = _plan_edit(project_id, edit_id)
    try:
        clip = edit["clips"][int(index)]
    except (TypeError, ValueError, IndexError) as exc:
        raise Refused("that segment is not in the plan") from exc
    other = "video" if str(track) == "audio" else "audio"
    source = clip.get(other)
    if source is None:
        raise Refused(f"this segment has no {other} track to "
                      "match to")
    clip[str(track)] = {
        "start": source["start"], "end": source["end"],
        "segments": list(source.get("segments") or []),
        "kinds": list(source.get("kinds") or []),
        "line": source.get("line") or "",
    }
    analysis = store.load_analysis(project["id"]) or {}
    director.refit(clip, float(
        (analysis.get("probe") or {}).get("duration") or 0))
    return _after_plan_change(project, edit)


def undo_edit_note(project_id: Any, edit_id: Any,
                   note_id: Any) -> dict:
    """Undo a heard edit note: the segment it linked goes back
    to same-source video (its audio's own range), and the note
    is marked undone so the review shows it was reversed."""
    project, edit = _plan_edit(project_id, edit_id)
    note = next((n for n in edit.get("edit_notes") or []
                 if n.get("id") == str(note_id)), None)
    if note is None:
        raise Refused("that edit note is not on this edit")
    note["state"] = "undone"
    analysis = store.load_analysis(project["id"]) or {}
    duration = float((analysis.get("probe") or {}).get("duration")
                     or 0)
    for clip in edit["clips"]:
        if clip.get("note_id") == note["id"] \
                and clip.get("audio") is not None:
            audio = clip["audio"]
            clip["video"] = {
                "start": audio["start"], "end": audio["end"],
                "segments": list(audio.get("segments") or []),
                "kinds": list(audio.get("kinds") or []),
                "line": audio.get("line") or "",
            }
            clip["note_id"] = None
            director.refit(clip, duration)
    return _after_plan_change(project, edit)


def set_captions(project_id: Any, edit_id: Any, on: Any) -> dict:
    project = _project(str(project_id or ""))
    edit = _edit(project, str(edit_id or ""))
    edit["captions"] = bool(on)
    _save_edit(project["id"], edit)
    return _ok("captions on" if edit["captions"] else "captions off")


# ------------------------------------------------------------------
# Rendering jobs

def queue_render(project_id: Any, edit_id: Any) -> dict:
    project = _project(str(project_id or ""))
    edit = _edit(project, str(edit_id or ""))
    if not edit.get("clips"):
        raise Refused("this edit has no plan to render yet")
    if jobs.active("render", project_id=project["id"],
                   edit_id=edit["id"]):
        return _ok("already rendering")
    edit["state"] = "rendering"
    edit["error"] = ""
    _save_edit(project["id"], edit)
    job = jobs.create("render", project_id=project["id"],
                      edit_id=edit["id"])
    jobs.launch(job["id"])
    return _ok("rendering", edit_id=edit["id"])


def _do_render(job: dict) -> None:
    project = _project(job["project_id"])
    edit = _edit(project, job["edit_id"])
    analysis = store.load_analysis(project["id"]) or {}
    release = jobs.take_card_lock(job["id"])
    try:
        result = pipeline.render(
            project, edit, analysis,
            say=lambda text: jobs.update(job["id"], stage=text))
    except Exception as exc:  # noqa: BLE001 - stated on the edit
        edit["state"] = "plan"
        edit["error"] = str(exc)
        _save_edit(project["id"], edit)
        raise
    finally:
        release()
    edit["state"] = "done"
    edit["error"] = ""
    edit["render"] = {**result, "rendered_at": store.now()}
    _save_edit(project["id"], edit)


def stop_job(job_id: Any) -> dict:
    try:
        job = jobs.stop(str(job_id or ""))
    except ValueError as exc:
        raise Refused(str(exc)) from exc
    _settle_stopped(job)
    return _ok("stopped; press again to resume")


def _settle_stopped(job: dict) -> None:
    """A stopped/interrupted job leaves its project resumable."""
    project_id = job.get("project_id")
    if not project_id or store.load_project(project_id) is None:
        return
    if job["kind"] == "analyse":
        def settle(record: dict) -> None:
            if record["analysis_state"] == "running":
                record["analysis_state"] = "waiting"
                record["analysis_error"] = job.get("error") or \
                    "analysis stopped; press Analyse to resume"
                for stage in record["stages"].values():
                    if stage["state"] == "running":
                        stage["state"] = "waiting"
                        stage["progress"] = ""
        store.change_project(project_id, settle)
    elif job["kind"] == "render":
        project = _project(project_id)
        edit = _edit(project, job.get("edit_id") or "")
        if edit["state"] == "rendering":
            edit["state"] = "plan"
            edit["error"] = job.get("error") or \
                "render stopped; press Render to resume"
            _save_edit(project_id, edit)


# ------------------------------------------------------------------
# The worker entry and the house Run

def execute_job(job_id: str) -> None:
    job = jobs.get(job_id)
    if job is None:
        return
    jobs.update(job_id, state="running", pid=_pid())
    try:
        if job["kind"] == "analyse":
            _do_analyse(job)
        elif job["kind"] == "render":
            _do_render(job)
        elif job["kind"] == "download-model":
            _do_download(job)
        else:
            raise Refused(f"unknown job kind {job['kind']}")
    except Exception as exc:  # noqa: BLE001 - recorded on the job
        jobs.update(job_id, state="failed", error=str(exc),
                    stage="")
        if job["kind"] == "download-model":
            state = store.load_models_state()
            state[job["model"]] = {"error": str(exc)}
            store.save_models_state(state)
        return
    jobs.update(job_id, state="done", stage="", error="")


def _pid() -> int:
    import os

    return os.getpid()


def run_house(config: Any, say: Callable[[str], None]) -> str:
    """The tile's Run: re-scan the inbox, restart queued work,
    direct anything waiting, and say what stands where."""
    conf = store.settings()
    for job in jobs.reconcile():
        _settle_stopped(job)
    inbox = store.inbox_videos(str(conf.get("inbox_folder") or ""))
    say(f"Inbox: {len(inbox)} video(s)"
        + ("" if conf.get("inbox_folder")
           else " (no inbox_folder set in Controller Settings)"))
    restarted = 0
    for job in store.read_jobs():
        if job.get("state") == "queued":
            jobs.launch(job["id"])
            restarted += 1
    if restarted:
        say(f"Started {restarted} queued job(s).")
    directed = 0
    for project in store.list_projects():
        for edit in project.get("edits") or []:
            if edit["state"] == "ready-to-direct":
                try:
                    direct_edit(project["id"], edit["id"], config)
                    directed += 1
                except Refused as exc:
                    say(f"{project['name']}: {exc}")
    if directed:
        say(f"Directed {directed} waiting edit(s).")
    projects = store.list_projects()
    in_flight = sum(
        1 for p in projects if p["analysis_state"] == "running")
    message = (f"Video studio: {len(projects)} project(s), "
               f"{in_flight} analysing, {len(inbox)} in the inbox.")
    _publish_panel(projects)
    return message


def _publish_panel(projects: list[dict]) -> None:
    try:
        from yui_shared import panels

        rows = []
        for project in projects[:10]:
            edits = project.get("edits") or []
            done = sum(1 for e in edits if e["state"] == "done")
            rows.append({
                "title": project["name"],
                "detail": (f"analysis {project['analysis_state']}"
                           f" - {len(edits)} edit(s), {done} done"),
                "links": [{"label": "open the studio",
                           "url": "/video-studio"}],
            })
        panels.publish(
            "video-studio",
            [{"type": "rows", "rows": rows}] if rows else
            [{"type": "note",
              "text": "No videos yet. Give the studio a long "
                      "video and an idea."}],
            summary=f"Video studio: {len(projects)} project(s)")
    except Exception:  # noqa: BLE001 - a panel must not fail a run
        return


# ------------------------------------------------------------------
# What the page reads

def _thumbnail(project_id: str, at: float, windows: list) -> str:
    """A plan clip's thumbnail: the contact-sheet frame nearest
    the clip's start, served by name; empty when frames are gone
    (cleanup) or the analysis has no windows."""
    frames = store.frames_dir(project_id)
    if not frames.is_dir() or not windows:
        return ""
    best, best_gap = "", None
    for n, window in enumerate(windows):
        for m, moment in enumerate(
                pipeline.frame_times(window)):
            gap = abs(moment - at)
            if best_gap is None or gap < best_gap:
                name = f"w{n:03d}-{m:02d}.jpg"
                if (frames / name).is_file():
                    best, best_gap = name, gap
    return f"/video-studio/frame/{project_id}/{best}" if best else ""


def view() -> dict:
    for job in jobs.reconcile():
        _settle_stopped(job)
    conf = store.settings()
    projects = []
    for project in store.list_projects():
        analysis = store.load_analysis(project["id"]) or {}
        probe = analysis.get("probe") or {}
        edits = []
        for edit in project.get("edits") or []:
            shown = dict(edit)
            shown["clips"] = [
                {**clip, "thumbnail": _thumbnail(
                    project["id"], float(clip["start"]),
                    analysis.get("windows") or [])}
                for clip in edit.get("clips") or []]
            if edit.get("render"):
                shown["render"] = {
                    **edit["render"],
                    "bytes_human": store.human_bytes(
                        int(edit["render"].get("bytes") or 0)),
                    "view_url": f"/video-studio/view/"
                                f"{project['id']}/{edit['id']}.mp4",
                    "download_url": f"/video-studio/download/"
                                    f"{project['id']}/{edit['id']}.mp4",
                    "srt_url": f"/video-studio/download/"
                               f"{project['id']}/{edit['id']}.srt",
                }
            edits.append(shown)
        projects.append({
            **project,
            "edits": edits,
            "duration": probe.get("duration") or 0,
            "source_bytes_human": store.human_bytes(
                int((project.get("source") or {}).get("bytes") or 0)),
            "transcript_note": (analysis.get("transcript") or {})
                               .get("note", ""),
            "utterances": len((analysis.get("transcript") or {})
                              .get("utterances") or []),
            "windows": len(analysis.get("windows") or []),
        })
    return {
        "ok": True,
        "presets": director.PRESETS,
        "models": model_entries(conf),
        "inbox_folder": conf.get("inbox_folder") or "",
        "inbox": store.inbox_videos(
            str(conf.get("inbox_folder") or "")),
        "projects": projects,
        "jobs": [job for job in store.read_jobs()
                 if job.get("state") in ("queued", "running")],
        "chunk_bytes": MAX_CHUNK,
        "default_target_seconds": conf["default_target_seconds"],
    }


def served_file(project_id: str, name: str) -> Path | None:
    """A render or frame the page may fetch: inside this project's
    renders/frames, by plain name only."""
    project = store.load_project(project_id)
    if project is None or Path(name).name != name:
        return None
    for folder in (store.renders_dir(project_id),
                   store.frames_dir(project_id)):
        target = folder / name
        if target.is_file() and target.suffix.lower() in (
                ".mp4", ".srt", ".jpg"):
            return target
    return None
