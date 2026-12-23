"""Where the video studio keeps its state: one folder per project.

    var/video-studio/
      projects/<id>/project.json    the record: source, stages, edits
      projects/<id>/source.<ext>    an uploaded source (kept on disk)
      projects/<id>/analysis.json   probe, audio map, transcript, windows
      projects/<id>/frames/         contact sheets + thumbnails (cleanup)
      projects/<id>/renders/<edit>.mp4 / .srt   finished cuts (kept)
      uploads/<id>.part + .json     a chunked upload in flight (cleanup)
      jobs.json, jobs/<id>/log.txt  the worker job index and logs
      models.json                   model download state

An inbox source is referenced in place, never copied, moved or
deleted: project.json records its path and the analysis reads it
there. Records are JSON written atomically; the page and the worker
share them, and a project only ever has one job running against it,
so read-modify-write under a lock is the whole concurrency story.
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

APP_ID = "video-studio"
APP_DIR = Path(__file__).resolve().parent

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi", ".mts",
              ".m2ts", ".wmv", ".mpg", ".mpeg"}

DEFAULTS: dict[str, Any] = {
    "inbox_folder": "",
    "default_target_seconds": 180,
    "whisper_model": "large-v3-turbo",
    "vlm_model": "Qwen/Qwen3-VL-8B-Instruct",
    "model_cache": "",
    "captions_default": True,
    "max_windows": 120,
}

_lock = threading.RLock()


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def root() -> Path:
    override = os.environ.get("VIDEO_STUDIO_DATA_DIR")
    if override:
        return Path(override)
    try:
        from yui_shared import paths

        return Path(paths.VAR_DIR) / APP_ID
    except Exception:  # noqa: BLE001 - standalone, beside the app
        return APP_DIR / "var" / APP_ID


def settings() -> dict[str, Any]:
    """The app's settings: shipped defaults under the house config
    block Controller Settings edits. Standalone, the defaults."""
    merged = dict(DEFAULTS)
    try:
        from yui_shared import settings as house

        live = house.app_settings(APP_DIR)
        for key in DEFAULTS:
            if key in live and live[key] is not None:
                merged[key] = live[key]
    except Exception:  # noqa: BLE001 - no house, defaults stand
        pass
    return merged


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        from yui_shared import jsonfile

        jsonfile.write_json_atomic(path, data)
    except Exception:  # noqa: BLE001 - standalone fallback, same shape
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(tmp, path)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------
# Projects

def projects_dir() -> Path:
    return root() / "projects"


def project_dir(project_id: str) -> Path:
    return projects_dir() / project_id


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def create_project(name: str, source: dict[str, Any]) -> dict:
    project = {
        "id": new_id(),
        "name": name,
        "created_at": now(),
        "source": source,  # {kind: upload|inbox, path, filename, bytes}
        "stages": {
            stage: {"state": "waiting", "note": "", "progress": ""}
            for stage in ("probe", "audio", "transcribe", "watch")
        },
        "analysis_state": "waiting",  # waiting|running|done|failed
        "analysis_error": "",
        "edits": [],
    }
    save_project(project)
    return project


def save_project(project: dict) -> None:
    with _lock:
        _write_json(project_dir(project["id"]) / "project.json", project)


def load_project(project_id: str) -> dict | None:
    if not project_id or "/" in project_id or "\\" in project_id \
            or project_id in (".", ".."):
        return None
    data = _read_json(project_dir(project_id) / "project.json")
    return data if isinstance(data, dict) and data.get("id") else None


def list_projects() -> list[dict]:
    folder = projects_dir()
    if not folder.is_dir():
        return []
    projects = []
    for entry in sorted(folder.iterdir()):
        if entry.is_dir():
            project = load_project(entry.name)
            if project:
                projects.append(project)
    projects.sort(key=lambda p: p.get("created_at") or "", reverse=True)
    return projects


def change_project(project_id: str,
                   fn: Callable[[dict], Any]) -> Any:
    """Read-modify-write one project under the lock; fn's return."""
    with _lock:
        project = load_project(project_id)
        if project is None:
            raise ValueError("that project is not here any more")
        result = fn(project)
        save_project(project)
        return result


def source_path(project: dict) -> Path:
    source = project.get("source") or {}
    if source.get("kind") == "inbox":
        return Path(str(source.get("path") or ""))
    return project_dir(project["id"]) / str(source.get("stored") or "")


def save_analysis(project_id: str, analysis: dict) -> None:
    with _lock:
        _write_json(project_dir(project_id) / "analysis.json", analysis)


def load_analysis(project_id: str) -> dict | None:
    data = _read_json(project_dir(project_id) / "analysis.json")
    return data if isinstance(data, dict) else None


def frames_dir(project_id: str) -> Path:
    return project_dir(project_id) / "frames"


def renders_dir(project_id: str) -> Path:
    return project_dir(project_id) / "renders"


# ------------------------------------------------------------------
# Chunked uploads

def uploads_dir() -> Path:
    return root() / "uploads"


def upload_paths(upload_id: str) -> tuple[Path, Path]:
    safe = "".join(c for c in upload_id if c.isalnum())[:32]
    return (uploads_dir() / f"{safe}.part",
            uploads_dir() / f"{safe}.json")


def begin_upload(filename: str, total_bytes: int) -> dict:
    name = Path(filename or "video.mp4").name
    if Path(name).suffix.lower() not in VIDEO_EXTS:
        raise ValueError(
            f"{name} is not a video file this app takes "
            f"({', '.join(sorted(VIDEO_EXTS))})")
    if total_bytes <= 0:
        raise ValueError("the upload says it is empty")
    upload_id = new_id()
    part, meta_path = upload_paths(upload_id)
    part.parent.mkdir(parents=True, exist_ok=True)
    part.write_bytes(b"")
    meta = {"id": upload_id, "filename": name,
            "total_bytes": int(total_bytes), "received": 0,
            "created_at": now()}
    _write_json(meta_path, meta)
    return meta


def append_chunk(upload_id: str, offset: int, data: bytes) -> dict:
    """Append one chunk at the offset the app actually holds.

    A wrong offset is refused naming the held offset, so the page
    resumes from there instead of restarting a multi-GB upload."""
    part, meta_path = upload_paths(upload_id)
    meta = _read_json(meta_path)
    if not isinstance(meta, dict) or not part.is_file():
        raise ValueError("that upload is not here any more; start it again")
    held = part.stat().st_size
    if offset != held:
        raise ValueError(
            f"upload is at byte {held}, not {offset}; resume from {held}")
    if held + len(data) > int(meta["total_bytes"]):
        raise ValueError("that chunk runs past the file's stated size")
    with open(part, "ab") as handle:
        handle.write(data)
    meta["received"] = held + len(data)
    _write_json(meta_path, meta)
    return meta


def finish_upload(upload_id: str) -> dict:
    """Verify the received size and turn the upload into a project."""
    part, meta_path = upload_paths(upload_id)
    meta = _read_json(meta_path)
    if not isinstance(meta, dict) or not part.is_file():
        raise ValueError("that upload is not here any more; start it again")
    held = part.stat().st_size
    if held != int(meta["total_bytes"]):
        raise ValueError(
            f"upload is incomplete: {held} of {meta['total_bytes']} "
            "bytes arrived; resume it instead of finishing")
    filename = str(meta["filename"])
    project = create_project(Path(filename).stem, {
        "kind": "upload", "filename": filename, "bytes": held,
        "stored": f"source{Path(filename).suffix.lower()}"})
    target = source_path(project)
    target.parent.mkdir(parents=True, exist_ok=True)
    os.replace(part, target)
    meta_path.unlink(missing_ok=True)
    return project


def abandon_upload(upload_id: str) -> None:
    part, meta_path = upload_paths(upload_id)
    part.unlink(missing_ok=True)
    meta_path.unlink(missing_ok=True)


# ------------------------------------------------------------------
# Inbox

def inbox_videos(folder: str) -> list[dict]:
    """Videos in the inbox folder, newest first. The folder is the
    owner's setting; an unset or missing folder is stated, not an
    error, so the page can say what to set."""
    if not folder:
        return []
    base = Path(folder)
    if not base.is_dir():
        return []
    videos = []
    for entry in base.iterdir():
        if entry.is_file() and entry.suffix.lower() in VIDEO_EXTS:
            stat = entry.stat()
            videos.append({"name": entry.name, "bytes": stat.st_size,
                           "modified": datetime.fromtimestamp(
                               stat.st_mtime, timezone.utc
                           ).isoformat(timespec="seconds")})
    videos.sort(key=lambda v: v["modified"], reverse=True)
    return videos


def take_inbox_video(folder: str, name: str) -> dict:
    """A project referencing an inbox video in place. A name that
    escapes the inbox folder is refused; the original is never
    moved or deleted."""
    if not folder:
        raise ValueError(
            "no inbox folder is set; set inbox_folder in Controller "
            "Settings, or upload the video instead")
    base = Path(folder).resolve()
    target = (base / Path(name).name).resolve()
    if target.parent != base or not target.is_file() \
            or target.suffix.lower() not in VIDEO_EXTS:
        raise ValueError(f"{name} is not a video in the inbox folder")
    return create_project(target.stem, {
        "kind": "inbox", "filename": target.name,
        "bytes": target.stat().st_size, "path": str(target)})


# ------------------------------------------------------------------
# Jobs and models

def jobs_path() -> Path:
    return root() / "jobs.json"


def read_jobs() -> list[dict]:
    data = _read_json(jobs_path())
    if isinstance(data, dict) and isinstance(data.get("jobs"), list):
        return data["jobs"]
    return []


def write_jobs(jobs: list[dict]) -> None:
    with _lock:
        _write_json(jobs_path(), {"jobs": jobs})


def change_jobs(fn: Callable[[list[dict]], Any]) -> Any:
    with _lock:
        jobs = read_jobs()
        result = fn(jobs)
        write_jobs(jobs)
        return result


def job_log_path(job_id: str) -> Path:
    return root() / "jobs" / job_id / "log.txt"


def load_models_state() -> dict:
    data = _read_json(root() / "models.json")
    return data if isinstance(data, dict) else {}


def save_models_state(state: dict) -> None:
    with _lock:
        _write_json(root() / "models.json", state)


def human_bytes(count: int) -> str:
    size = float(count or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" \
                else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"
