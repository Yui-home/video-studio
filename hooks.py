"""What the video studio asks core to serve: its page, its state,
its presses, its finished videos.

The upload is chunked: each chunk is one raw-body request bounded
by MAX_CHUNK, appended at the offset the app holds, so a long
video never sits in memory whole. Refusals are answered in the
shape the page reads - (400, {ok: false, error: <the words>}) -
never a bare failure with the reason thrown away.
"""

from __future__ import annotations

from urllib.parse import unquote

from yui_shared import hooks as shared


def _studio():
    try:
        from . import studio
    except ImportError:  # pragma: no cover - standalone tests
        import studio  # type: ignore[no-redef]

    return studio


def _answered(fn):
    def handler(request: shared.Request):
        try:
            outcome = fn(request)
        except Exception as exc:  # noqa: BLE001 - words for the page
            return 400, {"ok": False, "error": str(exc)}
        return (200 if outcome.get("ok") else 400), outcome

    return handler


def _page(request: shared.Request) -> shared.Page:
    try:
        from . import page
    except ImportError:  # pragma: no cover - standalone tests
        import page  # type: ignore[no-redef]

    return page.page()


def _state(request: shared.Request) -> dict:
    return _studio().view()


def _begin_upload(request: shared.Request):
    return _studio().begin_upload(request.body.get("filename"),
                                  request.body.get("total_bytes"))


def _chunk(request: shared.Request):
    query = request.query
    return _studio().append_chunk(
        (query.get("upload") or [""])[0],
        (query.get("offset") or ["0"])[0],
        request.data)


def _finish_upload(request: shared.Request):
    return _studio().finish_upload(request.body.get("upload"))


def _take_inbox(request: shared.Request):
    return _studio().take_inbox(request.body.get("name"))


def _analyse(request: shared.Request):
    return _studio().queue_analysis(
        str(request.body.get("project") or ""))


def _create_edit(request: shared.Request):
    return _studio().create_edit(
        request.body.get("project"), request.body,
        getattr(request, "config", None))


def _direct(request: shared.Request):
    return _studio().direct_edit(
        request.body.get("project"), request.body.get("edit"),
        getattr(request, "config", None))


def _redirect(request: shared.Request):
    return _studio().redirect_edit(
        request.body.get("project"), request.body.get("edit"),
        request.body.get("prompt"),
        getattr(request, "config", None))


def _plan_remove(request: shared.Request):
    return _studio().plan_remove(request.body.get("project"),
                                 request.body.get("edit"),
                                 request.body.get("index"))


def _plan_move(request: shared.Request):
    return _studio().plan_move(request.body.get("project"),
                               request.body.get("edit"),
                               request.body.get("index"),
                               request.body.get("direction"))


def _plan_nudge(request: shared.Request):
    return _studio().plan_nudge(request.body.get("project"),
                                request.body.get("edit"),
                                request.body.get("index"),
                                request.body.get("which"),
                                request.body.get("seconds"),
                                request.body.get("track"))


def _plan_remove_track(request: shared.Request):
    return _studio().plan_remove_track(
        request.body.get("project"), request.body.get("edit"),
        request.body.get("index"), request.body.get("track"))


def _plan_match(request: shared.Request):
    return _studio().plan_match(
        request.body.get("project"), request.body.get("edit"),
        request.body.get("index"), request.body.get("track"))


def _undo_note(request: shared.Request):
    return _studio().undo_edit_note(
        request.body.get("project"), request.body.get("edit"),
        request.body.get("note"))


def _captions(request: shared.Request):
    return _studio().set_captions(request.body.get("project"),
                                  request.body.get("edit"),
                                  request.body.get("on"))


def _render(request: shared.Request):
    return _studio().queue_render(request.body.get("project"),
                                  request.body.get("edit"))


def _stop(request: shared.Request):
    return _studio().stop_job(request.body.get("job"))


def _download_model(request: shared.Request):
    return _studio().download_model(request.body.get("model"))


def _file(prefix: str, download: bool):
    def handler(request: shared.Request) -> shared.Raw:
        rest = unquote(request.path[len(prefix):])
        project_id, _, name = rest.partition("/")
        target = _studio().served_file(project_id, name)
        if target is None:
            return shared.Raw(b"no", "text/plain", status=404)
        kind = {".mp4": "video/mp4", ".srt": "text/plain",
                ".jpg": "image/jpeg"}.get(target.suffix.lower(),
                                          "application/octet-stream")
        headers = {}
        if download:
            headers["Content-Disposition"] = \
                f'attachment; filename="{target.name}"'
        return shared.Raw(target.read_bytes(), kind, headers=headers)

    return handler


def register(hooks: shared.Hooks) -> None:
    studio = _studio()
    hooks.route("GET", "/video-studio", _page)
    hooks.route("GET", "/api/video-studio/state", _state)
    hooks.route("POST", "/api/video-studio/upload/begin",
                _answered(_begin_upload))
    hooks.route("POST", "/api/video-studio/upload/chunk",
                _answered(_chunk), raw_limit=studio.MAX_CHUNK)
    hooks.route("POST", "/api/video-studio/upload/finish",
                _answered(_finish_upload))
    hooks.route("POST", "/api/video-studio/inbox/take",
                _answered(_take_inbox))
    hooks.route("POST", "/api/video-studio/analyse",
                _answered(_analyse))
    hooks.route("POST", "/api/video-studio/edit",
                _answered(_create_edit))
    hooks.route("POST", "/api/video-studio/direct",
                _answered(_direct))
    hooks.route("POST", "/api/video-studio/redirect",
                _answered(_redirect))
    hooks.route("POST", "/api/video-studio/plan/remove",
                _answered(_plan_remove))
    hooks.route("POST", "/api/video-studio/plan/move",
                _answered(_plan_move))
    hooks.route("POST", "/api/video-studio/plan/nudge",
                _answered(_plan_nudge))
    hooks.route("POST", "/api/video-studio/plan/remove-track",
                _answered(_plan_remove_track))
    hooks.route("POST", "/api/video-studio/plan/match",
                _answered(_plan_match))
    hooks.route("POST", "/api/video-studio/note/undo",
                _answered(_undo_note))
    hooks.route("POST", "/api/video-studio/captions",
                _answered(_captions))
    hooks.route("POST", "/api/video-studio/render",
                _answered(_render))
    hooks.route("POST", "/api/video-studio/stop",
                _answered(_stop))
    hooks.route("POST", "/api/video-studio/download-model",
                _answered(_download_model))
    hooks.route_prefix("GET", "/video-studio/view/",
                       _file("/video-studio/view/", False))
    hooks.route_prefix("GET", "/video-studio/download/",
                       _file("/video-studio/download/", True))
    hooks.route_prefix("GET", "/video-studio/frame/",
                       _file("/video-studio/frame/", False))
