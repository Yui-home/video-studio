"""Worker jobs: analysis, rendering and model downloads.

A job runs in its own process (jobmain.py), detached, so a
controller or app restart never kills work in flight; it writes
its stage and outcome into the job index the page reads. One job
uses the graphics card at a time across processes (the store's
card lock), and Stop takes the worker's whole tree down and
leaves the project resumable. The spawn/pid/kill/lock machinery
is the house pattern image-studio's video jobs proved, carried
here as this app's own copy.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

try:
    from . import store
except ImportError:  # pragma: no cover - standalone tests
    import store  # type: ignore[no-redef]

APP_DIR = Path(__file__).resolve().parent


def create(kind: str, **fields: Any) -> dict:
    job = {"id": store.new_id(), "kind": kind, "state": "queued",
           "created_at": store.now(), "updated_at": store.now(),
           "stage": "", "error": "", "pid": None}
    job.update(fields)

    def add(jobs: list[dict]) -> dict:
        jobs.append(job)
        return job

    return store.change_jobs(add)


def get(job_id: str) -> dict | None:
    for job in store.read_jobs():
        if job.get("id") == job_id:
            return job
    return None


def update(job_id: str, **fields: Any) -> None:
    def change(jobs: list[dict]) -> None:
        for job in jobs:
            if job.get("id") == job_id:
                job.update(fields)
                job["updated_at"] = store.now()

    store.change_jobs(change)


def active(kind: str | None = None, **match: Any) -> dict | None:
    for job in store.read_jobs():
        if job.get("state") not in ("queued", "running"):
            continue
        if kind and job.get("kind") != kind:
            continue
        if all(job.get(key) == value for key, value in match.items()):
            return job
    return None


def launch(job_id: str) -> None:
    """Start a job's worker. Tests patch this to run inline."""
    _spawn_worker(job_id)


def _spawn_worker(job_id: str) -> None:
    env = dict(os.environ)
    env["VIDEO_STUDIO_DATA_DIR"] = str(store.root())
    env["PYTHONPATH"] = os.pathsep.join(
        part for part in sys.path if part)
    log_path = store.job_log_path(job_id).with_name("worker.log")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP
    with open(log_path, "ab") as log:
        process = subprocess.Popen(
            [sys.executable, str(APP_DIR / "jobmain.py"), job_id],
            cwd=str(APP_DIR), env=env, stdin=subprocess.DEVNULL,
            stdout=log, stderr=subprocess.STDOUT,
            creationflags=flags,
            start_new_session=(os.name != "nt"))
    update(job_id, pid=process.pid)


def pid_alive(pid: Any) -> bool:
    """Is a process with this pid alive, asked the platform's way."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            if not kernel.GetExitCodeProcess(
                    handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == 259  # STILL_ACTIVE
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def kill_worker(pid: Any) -> None:
    """Stop a worker and everything it started, the platform's
    way; an already-gone pid is not an error."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return
    if pid <= 0:
        return
    if os.name == "nt":
        try:
            done = subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True, timeout=30)
            if done.returncode == 0:
                return
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        return
    try:
        os.killpg(os.getpgid(pid), signal.SIGKILL)
    except OSError:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def stop(job_id: str) -> dict:
    job = get(job_id)
    if job is None:
        raise ValueError("that job is not here any more")
    if job.get("state") in ("queued", "running"):
        kill_worker(job.get("pid"))
        update(job_id, state="stopped",
               stage="stopped - press again to resume")
        job = get(job_id) or job
    return job


def reconcile() -> list[dict]:
    """Mark jobs whose worker died as interrupted, honestly; a
    living worker's job is left exactly as it is. Returns the
    jobs interrupted by this call."""
    interrupted = []

    def change(jobs: list[dict]) -> None:
        for job in jobs:
            if job.get("state") in ("queued", "running") \
                    and not pid_alive(job.get("pid")) \
                    and _age_seconds(job) > 30:
                job["state"] = "interrupted"
                job["error"] = (
                    "the worker stopped before this finished; "
                    "press again to resume")
                job["updated_at"] = store.now()
                interrupted.append(dict(job))

    store.change_jobs(change)
    return interrupted


def _age_seconds(job: dict) -> float:
    """How long since the job last changed; a just-created job
    whose worker has not recorded its pid yet is not dead."""
    from datetime import datetime, timezone

    try:
        updated = datetime.fromisoformat(
            str(job.get("updated_at") or ""))
    except ValueError:
        return 9999.0
    return (datetime.now(timezone.utc) - updated).total_seconds()


def _lock_holder(lock_path: Path) -> tuple[int, str] | None:
    try:
        parts = lock_path.read_text(
            encoding="utf-8", errors="replace").split()
        return int(parts[0]), (parts[1] if len(parts) > 1 else "")
    except (OSError, ValueError, IndexError):
        return None


def take_card_lock(job_id: str) -> Callable[[], None]:
    """Hold the store's card lock: one job on the card at a time
    across processes; a dead holder's lock is broken, a live one
    is waited for with the stage saying so."""
    lock_path = store.root() / "worker.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    while True:
        try:
            fd = os.open(lock_path,
                         os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            holder = _lock_holder(lock_path)
            if holder is not None and holder[0] == os.getpid():
                break
            if holder is not None and not pid_alive(holder[0]):
                lock_path.unlink(missing_ok=True)
                continue
            if holder is None:
                time.sleep(0.25)
                if _lock_holder(lock_path) is None:
                    lock_path.unlink(missing_ok=True)
                continue
            update(job_id, stage="waiting for the graphics card "
                                 "(another job is running)")
            time.sleep(2)
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as held:
            held.write(f"{os.getpid()} {job_id}")
        break

    def release() -> None:
        holder = _lock_holder(lock_path)
        if holder is not None and holder[1] == job_id:
            lock_path.unlink(missing_ok=True)

    return release
