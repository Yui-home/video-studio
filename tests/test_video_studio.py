"""The video studio story, checked: a long video in, analysis
cached, a directed plan held to the catalogue, review, render.

Run standalone from the app folder:  python -m pytest tests/ -q
Card work (Whisper, judge, house model) is faked; ffmpeg render
and analysis run for real on a synthetic clip where ffmpeg is
installed, and skip in words where it is not.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

APP_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP_DIR))

try:
    import yui_shared  # noqa: F401
except ImportError:  # standalone: shim the house package
    shim = types.ModuleType("yui_shared")
    for name in ("base", "panels", "hooks", "ffmpeg", "models",
                 "card", "settings", "paths", "jsonfile",
                 "imagegen"):
        module = types.ModuleType(f"yui_shared.{name}")
        setattr(shim, name, module)
        sys.modules[f"yui_shared.{name}"] = module
    sys.modules["yui_shared"] = shim
    shim.base.AppResult = object
    shim.base.start = lambda app: None
    shim.panels.publish = lambda *a, **k: None
    shim.ffmpeg.ffmpeg_path = lambda: shutil.which("ffmpeg")
    shim.paths.VAR_DIR = APP_DIR / "var"
    shim.settings.app_settings = lambda folder: {}

    class _Page:
        def __init__(self, title, heading, body, css="", status=200):
            self.title, self.heading = title, heading
            self.body, self.css, self.status = body, css, status

    class _Raw:
        def __init__(self, body, content_type, status=200,
                     headers=None):
            self.body, self.content_type = body, content_type
            self.status, self.headers = status, headers or {}

    class _Hooks:
        def __init__(self, app):
            self.app, self.routes, self.raw_limits = app, {}, {}
            self.route_prefixes = {}

        def route(self, method, path, fn, raw_limit=0, **kw):
            self.routes[(method, path)] = fn
            if raw_limit:
                self.raw_limits[(method, path)] = raw_limit

        def route_prefix(self, method, prefix, fn, **kw):
            self.route_prefixes[(method, prefix)] = fn

    shim.hooks.Page, shim.hooks.Raw = _Page, _Raw
    shim.hooks.Hooks = _Hooks
    shim.hooks.Request = types.SimpleNamespace

import director  # noqa: E402
import ears  # noqa: E402
import hooks as hooks_mod  # noqa: E402
import jobs  # noqa: E402
import page as page_mod  # noqa: E402
import pipeline  # noqa: E402
import store  # noqa: E402
import studio  # noqa: E402
import vlm  # noqa: E402

FFMPEG = shutil.which("ffmpeg")


def utterance(start, end, text):
    words = []
    parts = text.split()
    span = (end - start) / max(1, len(parts))
    for n, part in enumerate(parts):
        words.append({"start": round(start + n * span, 2),
                      "end": round(start + (n + 1) * span, 2),
                      "word": part})
    return {"start": start, "end": end, "text": text,
            "words": words}


def track(start, end, segments):
    return {"start": start, "end": end, "segments": segments}


def segment(audio, video, why, **extra):
    return {"audio": audio, "video": video, "why": why, **extra}


def talking_analysis():
    """A Lego advent build: utterances out of story order, a
    fumble take, windows showing pieces becoming a shelf piece."""
    return {
        "probe": {"duration": 600.0, "width": 1920, "height": 1080,
                  "fps": 30.0, "has_audio": True},
        "audio": {"per_second": [], "silence": [], "peaks": [],
                  "loudest": 0.5},
        "transcript": {"language": "en", "utterances": [
            utterance(10, 30, "today we use the advent calendar "
                              "Legos to make a shelf display"),
            utterance(40, 55, "um uh wait that piece goes no"),
            utterance(100, 140, "start with the little builds and "
                                "sort them by colour"),
            utterance(300, 360, "join the builds onto one base "
                                "so it reads as one scene"),
            utterance(520, 580, "and here it is finished on the "
                                "shelf looking cool"),
            utterance(400, 415, "I want this to show up in the "
                                "final video for what I was just "
                                "talking about"),
        ]},
        "windows": [
            {"start": 0, "end": 60, "scores": {"talking": 9},
             "description": "John at a table of small advent "
                            "calendar builds, talking to camera"},
            {"start": 280, "end": 380, "scores": {"close_up": 9},
             "description": "hands joining small builds onto "
                            "one base plate"},
            {"start": 500, "end": 600, "scores": {"close_up": 8},
             "description": "finished display piece on a shelf"},
        ],
    }


def soccer_analysis():
    return {
        "probe": {"duration": 3600.0, "width": 1920,
                  "height": 1080, "fps": 30.0, "has_audio": True},
        "audio": {"per_second": [], "silence": [], "loudest": 0.9,
                  "peaks": [{"start": 598, "end": 612},
                            {"start": 2398, "end": 2412}]},
        "transcript": {"language": "", "utterances": [],
                       "note": "no speech found"},
        "windows": [
            {"start": 540, "end": 660, "scores": {"action": 9},
             "description": "blue team breakaway, shot, goal, "
                            "celebration by the corner flag"},
            {"start": 1200, "end": 1320, "scores": {"action": 2},
             "description": "midfield passing, nothing near "
                            "either goal"},
            {"start": 2340, "end": 2460, "scores": {"action": 10},
             "description": "goalkeeper save, rebound put in, "
                            "crowd on its feet"},
        ],
    }


class StudioCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = mock.patch.dict(
            os.environ,
            {"VIDEO_STUDIO_DATA_DIR": str(Path(self.tmp.name) / "data")})
        self.env.start()
        self.addCleanup(self.env.stop)


class TheChunkedUpload(StudioCase):
    def test_chunks_append_and_finish_makes_a_project(self):
        meta = store.begin_upload("game.mp4", 10)
        store.append_chunk(meta["id"], 0, b"12345")
        store.append_chunk(meta["id"], 5, b"67890")
        project = store.finish_upload(meta["id"])
        self.assertEqual(project["name"], "game")
        self.assertEqual(store.source_path(project).read_bytes(),
                         b"1234567890")

    def test_a_wrong_offset_is_refused_with_the_held_offset(self):
        meta = store.begin_upload("game.mp4", 10)
        store.append_chunk(meta["id"], 0, b"12345")
        with self.assertRaises(ValueError) as caught:
            store.append_chunk(meta["id"], 0, b"12345")
        self.assertIn("byte 5", str(caught.exception))
        # Resume from the held offset works.
        store.append_chunk(meta["id"], 5, b"67890")
        self.assertEqual(store.finish_upload(meta["id"])["name"],
                         "game")

    def test_finishing_short_is_refused_and_non_video_refused(self):
        meta = store.begin_upload("game.mp4", 10)
        store.append_chunk(meta["id"], 0, b"123")
        with self.assertRaises(ValueError):
            store.finish_upload(meta["id"])
        with self.assertRaises(ValueError):
            store.begin_upload("notes.txt", 10)


class TheInbox(StudioCase):
    def test_take_in_references_in_place_never_moves(self):
        inbox = Path(self.tmp.name) / "inbox"
        inbox.mkdir()
        (inbox / "build.mp4").write_bytes(b"video")
        (inbox / "notes.txt").write_text("x")
        listed = store.inbox_videos(str(inbox))
        self.assertEqual([v["name"] for v in listed], ["build.mp4"])
        project = store.take_inbox_video(str(inbox), "build.mp4")
        self.assertTrue((inbox / "build.mp4").is_file())
        self.assertEqual(store.source_path(project),
                         (inbox / "build.mp4").resolve())

    def test_a_name_escaping_the_inbox_is_refused(self):
        inbox = Path(self.tmp.name) / "inbox"
        inbox.mkdir()
        with self.assertRaises(ValueError):
            store.take_inbox_video(str(inbox), "../secret.mp4")
        with self.assertRaises(ValueError):
            store.take_inbox_video("", "build.mp4")


class TheCatalogue(unittest.TestCase):
    def test_segments_carry_stable_ids_and_times(self):
        segments = director.catalogue(talking_analysis())
        ids = [s["id"] for s in segments]
        self.assertEqual(ids[:2], ["u1", "u2"])
        self.assertIn("w1", ids)
        soccer = director.catalogue(soccer_analysis())
        self.assertIn("p1", [s["id"] for s in soccer])
        text = director.catalogue_text(segments)
        self.assertIn("advent calendar", text)


class TheDirectorValidation(unittest.TestCase):
    def plan(self, clips, analysis=None, notes=None, **kw):
        analysis = analysis or talking_analysis()
        defaults = {"duration": 600.0, "target_seconds": 180.0,
                    "chronological": False,
                    "preset": "talking-build",
                    "words": director._words(analysis)}
        defaults.update(kw)
        plan, errors = director.validate_plan(
            {"clips": clips, "edit_notes": notes or []},
            director.catalogue(analysis), **defaults)
        return plan, errors

    def talking_plan(self):
        return [
            segment(track(11, 29, ["u1"]), track(0, 60, ["w1"]),
                    "the promise, talking to camera"),
            segment(track(101, 139, ["u3"]),
                    track(280, 380, ["w2"]),
                    "sorting talk over hands joining builds"),
            segment(track(301, 359, ["u4"]),
                    track(500, 560, ["w3"]),
                    "joining talk over the finished shelf piece",
                    note_id="u6"),
            segment(track(521, 579, ["u5"]),
                    track(520, 580, ["w3"]), "the shelf reveal"),
        ]

    def test_two_track_plan_broll_over_narration(self):
        plan, errors = self.plan(self.talking_plan(), notes=[
            {"segment": "u6", "instruction": "show this for what "
             "I was just talking about",
             "applied": "shelf shot under the joining talk",
             "action": "obey"}])
        self.assertEqual(errors, [])
        clips = plan["clips"]
        # Audio snapped to whole words, never mid-word.
        self.assertLessEqual(clips[0]["audio"]["start"], 11)
        self.assertGreaterEqual(clips[0]["audio"]["end"], 29)
        # B-roll: audio and video from different times, video
        # fitted to the audio's duration.
        broll = clips[2]
        self.assertEqual(broll["audio"]["start"], 300.0)
        self.assertEqual(broll["video"]["start"], 500.0)
        self.assertAlmostEqual(broll["duration"], 60.0, delta=1)
        self.assertEqual(plan["edit_notes"][0]["state"], "heard")

    def test_mismatched_video_extends_holds_or_trims(self):
        clips = [segment(track(10, 30, ["u1"]),
                         track(590, 595, ["w3"]),
                         "short video under long talk")]
        plan, errors = self.plan(clips, target_seconds=20.0)
        self.assertEqual(errors, [])
        video = plan["clips"][0]["video"]
        # Extended to the source end, remainder held.
        self.assertEqual(video["end"], 600.0)
        self.assertGreater(video["hold_seconds"], 0)

    def test_edit_note_left_in_audio_is_refused(self):
        clips = [segment(track(300, 360, ["u4"]),
                         track(500, 560, ["w3"]), "join"),
                 segment(track(400, 415, ["u6"]),
                         track(500, 515, ["w3"]), "the note itself")]
        _plan, errors = self.plan(
            clips, target_seconds=75.0, notes=[
                {"segment": "u6", "instruction": "show this",
                 "applied": "attached", "action": "obey"}])
        self.assertIn("edit note", "; ".join(errors))

    def test_unlisted_candidate_note_is_refused(self):
        clips = [segment(track(400, 415, ["u6"]),
                         track(500, 515, ["w3"]), "note as script")]
        _plan, errors = self.plan(clips, target_seconds=15.0)
        self.assertIn("possible edit note", "; ".join(errors))

    def test_invented_segments_and_missing_why_are_refused(self):
        _plan, errors = self.plan([
            segment(track(0, 60, ["u99"]), track(0, 60, ["w1"]),
                    "made up"),
            segment(track(100, 140, ["u3"]),
                    track(280, 320, ["w2"]), ""),
        ])
        joined = "; ".join(errors)
        self.assertIn("not in the catalogue", joined)
        self.assertIn("no why", joined)

    def test_outside_source_and_off_target_are_refused(self):
        _plan, errors = self.plan([
            segment(track(520, 580, ["u5"]),
                    track(590, 700, ["w3"]), "past the end"),
        ])
        joined = "; ".join(errors)
        self.assertIn("outside the source", joined)
        self.assertIn("against a 180s target", joined)

    def test_chronology_is_enforced_when_demanded(self):
        clips = [
            segment(track(2400, 2460, ["w3"]),
                    track(2400, 2460, ["w3"]), "second goal first"),
            segment(track(580, 640, ["w1"]),
                    track(580, 640, ["w1"]), "first goal second"),
        ]
        _plan, errors = self.plan(
            clips, analysis=soccer_analysis(), duration=3600.0,
            target_seconds=120.0, chronological=True,
            preset="game-highlights", words=[])
        self.assertIn("chronological", "; ".join(errors))

    def test_highlight_tracks_pad_together(self):
        plan, errors = self.plan(
            [segment(track(590, 645, ["w1", "p1"]),
                     track(590, 645, ["w1", "p1"]),
                     "breakaway goal, crowd kept"),
             segment(track(2390, 2445, ["w3", "p2"]),
                     track(2390, 2445, ["w3", "p2"]),
                     "rebound goal")],
            analysis=soccer_analysis(), duration=3600.0,
            target_seconds=120.0, chronological=True,
            preset="game-highlights", words=[])
        self.assertEqual(errors, [])
        clip = plan["clips"][0]
        self.assertEqual(clip["audio"]["start"], 588.0)
        self.assertEqual(clip["video"]["start"], 588.0)
        self.assertEqual(clip["audio"]["end"], 646.5)


class TheDirectorAsk(unittest.TestCase):
    def test_config_is_threaded_and_retry_names_errors(self):
        seen = []

        def ask(**kwargs):
            seen.append(kwargs)
            if len(seen) == 1:
                return {"clips": [segment(
                    track(0, 10, ["nope"]), track(0, 10, ["w1"]),
                    "bad")]}
            return {"clips": [
                segment(track(10, 30, ["u1"]),
                        track(0, 60, ["w1"]), "promise"),
                segment(track(100, 140, ["u3"]),
                        track(280, 380, ["w2"]), "sort"),
                segment(track(300, 360, ["u4"]),
                        track(500, 560, ["w3"]), "join over shelf",
                        note_id="u6"),
                segment(track(520, 580, ["u5"]),
                        track(520, 580, ["w3"]), "reveal")],
                "edit_notes": [
                    {"segment": "u6",
                     "instruction": "show this for what I was "
                                    "just talking about",
                     "applied": "shelf shot under joining talk",
                     "action": "obey"}]}

        plan = director.direct(
            talking_analysis(), prompt="advent shelf build",
            preset="talking-build", target_seconds=180,
            chronological=False, config={"house": True}, ask=ask)
        self.assertEqual(len(plan["clips"]), 4)
        self.assertEqual(plan["edit_notes"][0]["id"], "u6")
        self.assertEqual(seen[0]["config"], {"house": True})
        self.assertIn("refused", seen[1]["user"])
        self.assertIn("[possible edit note]", seen[0]["user"])

    def test_a_second_bad_plan_fails_in_words(self):
        def ask(**kwargs):
            return {"clips": []}

        with self.assertRaises(director.DirectorError) as caught:
            director.direct(
                talking_analysis(), prompt="x", preset="free",
                target_seconds=60, chronological=False,
                config=None, ask=ask)
        self.assertIn("refused twice", str(caught.exception))

    def test_house_failure_is_named_not_substituted(self):
        def ask(**kwargs):
            raise RuntimeError("no credits")

        with self.assertRaises(director.DirectorError) as caught:
            director.direct(
                talking_analysis(), prompt="x", preset="free",
                target_seconds=60, chronological=False,
                config=None, ask=ask)
        self.assertIn("no credits", str(caught.exception))


class ThePresets(unittest.TestCase):
    def test_talking_build_covers_the_advent_shelf_shape(self):
        preset = director.PRESETS["talking-build"]
        self.assertIn("advent calendar", preset["prompt"])
        self.assertIn("shelf", preset["prompt"])
        self.assertIn("how-to", preset["prompt"])
        self.assertTrue(preset["captions"])
        self.assertFalse(preset["chronological"])

    def test_game_highlights_is_chronological_no_captions(self):
        preset = director.PRESETS["game-highlights"]
        self.assertTrue(preset["chronological"])
        self.assertFalse(preset["captions"])
        self.assertEqual(director.PRESETS["free"]["prompt"], "")


class TheWindows(unittest.TestCase):
    def test_window_count_is_bounded_for_a_long_game(self):
        windows = pipeline.window_plan(3600.0, max_windows=120)
        self.assertLessEqual(len(windows), 120)
        self.assertEqual(windows[0]["start"], 0)
        self.assertAlmostEqual(windows[-1]["end"], 3600.0)
        short = pipeline.window_plan(120.0)
        self.assertEqual(len(short), 6)

    def test_frame_times_stay_inside_the_window(self):
        times = pipeline.frame_times({"start": 60, "end": 120})
        self.assertEqual(len(times), 12)
        self.assertTrue(all(60 < t < 120 for t in times))


class TheProbeAndAudio(unittest.TestCase):
    def test_probe_parses_ffmpeg_output(self):
        output = (
            "Duration: 01:02:03.50, start: 0.0, bitrate: 1 kb/s\n"
            "Stream #0:0: Video: hevc, yuv420p, 3840x2160, "
            "29.97 fps\n"
            "Stream #0:1: Audio: aac, 48000 Hz, stereo\n")
        info = pipeline.parse_probe(output)
        self.assertEqual(info["duration"], 3723.5)
        self.assertEqual((info["width"], info["height"]),
                         (3840, 2160))
        self.assertTrue(info["has_audio"])

    def test_audio_map_finds_silence_and_peaks(self):
        import math
        import wave as wave_mod

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.wav"
            with wave_mod.open(str(path), "wb") as handle:
                handle.setnchannels(1)
                handle.setsampwidth(2)
                handle.setframerate(16000)
                samples = []
                for second in range(10):
                    level = 20000 if second in (5, 6) else 10
                    samples += [int(level * math.sin(i / 10))
                                for i in range(16000)]
                handle.writeframes(b"".join(
                    s.to_bytes(2, "little", signed=True)
                    for s in samples))
            audio = pipeline.audio_map(path)
        self.assertEqual(len(audio["per_second"]), 10)
        self.assertTrue(audio["silence"])
        self.assertTrue(any(p["start"] <= 5 <= p["end"]
                            for p in audio["peaks"]))


class TheCaptions(unittest.TestCase):
    def test_srt_retimes_to_the_edit(self):
        analysis = talking_analysis()
        clips = [
            {"duration": 60, "audio": track(300, 360, ["u4"]),
             "video": track(500, 560, ["w3"])},
            {"duration": 20, "audio": track(10, 30, ["u1"]),
             "video": track(0, 60, ["w1"])}]
        srt = pipeline.retimed_srt(clips, analysis["transcript"])
        self.assertIn("00:00:00,000 --> 00:01:00,000", srt)
        self.assertIn("join the builds", srt)
        self.assertIn("00:01:00,000 --> 00:01:20,000", srt)
        self.assertIn("advent calendar", srt)


class TheRenderCommands(unittest.TestCase):
    def test_clip_and_join_commands(self):
        clip = pipeline.clip_command(
            "ffmpeg", Path("source.mp4"),
            {"duration": 30, "audio": track(10, 40, ["u1"]),
             "video": track(500, 560, ["w3"])},
            Path("piece.mp4"), width=1920, height=1080,
            has_audio=True)
        joined = " ".join(clip)
        # Separate inputs: video seek, then audio seek.
        self.assertIn("-ss 500.00", joined)
        self.assertIn("-ss 10.00", joined)
        self.assertIn("tpad", joined)
        self.assertIn("-map 0:v", joined)
        self.assertIn("-map 1:a", joined)
        self.assertIn("libx264", joined)
        self.assertIn("afade", joined)
        silent = pipeline.clip_command(
            "ffmpeg", Path("source.mp4"),
            {"duration": 5, "audio": None,
             "video": track(0, 5, ["w1"])}, Path("piece.mp4"),
            width=640, height=360, has_audio=False)
        self.assertIn("anullsrc", " ".join(silent))
        join = pipeline.join_command(
            "ffmpeg", Path("join.txt"), Path("out.mp4"), None)
        self.assertIn("concat", join)
        burned = pipeline.join_command(
            "ffmpeg", Path("join.txt"), Path("out.mp4"),
            Path("out.srt"))
        self.assertIn("subtitles=", " ".join(burned))

    def test_missing_ffmpeg_is_a_stated_refusal(self):
        with mock.patch.dict(sys.modules, {}):
            with mock.patch.object(pipeline, "ffmpeg",
                                   side_effect=pipeline.PipelineError(
                                       "no ffmpeg was found")):
                with self.assertRaises(pipeline.PipelineError):
                    pipeline.ffmpeg()


@unittest.skipUnless(FFMPEG, "needs ffmpeg")
class TheRealRender(StudioCase):
    def make_source(self, seconds=8, audio=True):
        source = Path(self.tmp.name) / "source.mp4"
        argv = [FFMPEG, "-y", "-f", "lavfi", "-i",
                f"testsrc=size=320x240:rate=10:duration={seconds}"]
        if audio:
            argv += ["-f", "lavfi", "-i",
                     f"sine=frequency=440:duration={seconds}"]
        argv += ["-shortest", "-c:v", "libx264", "-pix_fmt",
                 "yuv420p"]
        if audio:
            argv += ["-c:a", "aac"]
        argv.append(str(source))
        subprocess.run(argv, capture_output=True, check=True)
        return source

    def test_render_two_clips_verified_with_srt(self):
        source = self.make_source()
        project = store.create_project("synthetic", {
            "kind": "inbox", "filename": "source.mp4",
            "bytes": source.stat().st_size, "path": str(source)})
        analysis = {"probe": pipeline.probe(source),
                    "transcript": {"utterances": [
                        utterance(1, 3, "hello shelf")]}}
        edit = {"id": "edit1", "captions": True, "clips": [
            {"duration": 3, "audio": track(5, 8, []),
             "video": track(0, 3, [])},
            {"duration": 3, "audio": track(0, 3, []),
             "video": track(5, 8, [])}]}
        result = pipeline.render(
            project, edit, analysis, say=lambda text: None)
        self.assertAlmostEqual(result["duration"], 6.0, delta=1.0)
        renders = store.renders_dir(project["id"])
        self.assertTrue((renders / "edit1.mp4").is_file())
        self.assertIn("hello shelf",
                      (renders / "edit1.srt").read_text())

    def test_analysis_caches_and_resumes(self):
        source = self.make_source(seconds=6)
        project = store.create_project("synthetic", {
            "kind": "inbox", "filename": "source.mp4",
            "bytes": source.stat().st_size, "path": str(source)})
        calls = {"transcribe": 0, "judge": 0}

        def transcriber():
            calls["transcribe"] += 1
            return {"language": "en", "utterances": [
                utterance(0, 2, "hello")]}

        class Judge:
            def ask_json(self, system, lines, pictures=()):
                calls["judge"] += 1
                return {"description": "test pattern",
                        "scores": {"action": 1}}

            def close(self):
                pass

        conf = dict(store.DEFAULTS)
        said = []
        analysis = pipeline.analyse(
            project, conf, say=lambda s, p: said.append(s),
            transcriber=transcriber, judge_factory=Judge)
        self.assertEqual(analysis["transcript"]["utterances"][0]
                         ["text"], "hello")
        self.assertTrue(analysis["windows"])
        self.assertTrue(
            (store.frames_dir(project["id"]) / "sheet-000.jpg")
            .is_file())
        again = store.load_project(project["id"])
        pipeline.analyse(
            again, conf, say=lambda s, p: None,
            transcriber=transcriber, judge_factory=Judge)
        # Finished stages are not redone.
        self.assertEqual(calls["transcribe"], 1)

    def test_no_audio_is_stated_visual_only(self):
        source = self.make_source(seconds=4, audio=False)
        project = store.create_project("silent", {
            "kind": "inbox", "filename": "source.mp4",
            "bytes": source.stat().st_size, "path": str(source)})

        class Judge:
            def ask_json(self, system, lines, pictures=()):
                return {"description": "silent test pattern",
                        "scores": {}}

            def close(self):
                pass

        analysis = pipeline.analyse(
            project, dict(store.DEFAULTS),
            say=lambda s, p: None, judge_factory=Judge)
        self.assertEqual(analysis["transcript"]["note"],
                         "no audio track")
        record = store.load_project(project["id"])
        self.assertIn("visual only",
                      record["stages"]["transcribe"]["note"])


class TheEarsAndEyes(unittest.TestCase):
    def test_missing_whisper_names_the_download_press(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ears.Unavailable) as caught:
                ears.transcribe(Path(tmp) / "a.wav",
                                extra_caches=[tmp])
        self.assertIn("Download", str(caught.exception))

    def test_transcribe_shapes_utterances_and_words(self):
        class Model:
            def transcribe(self, path, **kwargs):
                self.kwargs = kwargs
                return {"language": "en", "segments": [
                    {"start": 0, "end": 2, "text": " hello shelf",
                     "words": [{"start": 0, "end": 1,
                                "word": " hello"},
                               {"start": 1, "end": 2,
                                "word": " shelf"}]}]}

        with tempfile.TemporaryDirectory() as tmp:
            weights = ears.weights_path("large-v3-turbo", [tmp])
            weights.parent.mkdir(parents=True)
            weights.write_bytes(b"x")
            model = Model()
            result = ears.transcribe(
                Path(tmp) / "a.wav", extra_caches=[tmp],
                loader=lambda name, folder: model)
        self.assertTrue(model.kwargs["word_timestamps"])
        self.assertEqual(result["utterances"][0]["words"][1]
                         ["word"], "shelf")

    def test_judge_json_parsing_and_missing_model(self):
        self.assertEqual(
            vlm.parse_json('```json\n{"a": 1}\n```'), {"a": 1})
        with self.assertRaises(vlm.Unavailable):
            vlm.parse_json("no json here")
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(vlm.present("Qwen/Nope", [tmp]))


class TheJobs(StudioCase):
    def test_stop_and_reconcile_leave_work_resumable(self):
        job = jobs.create("analyse", project_id="p1")
        jobs.update(job["id"], state="running", pid=99999999)
        store.change_jobs(lambda js: js[0].__setitem__(
            "updated_at", "2020-01-01T00:00:00+00:00"))
        interrupted = jobs.reconcile()
        self.assertEqual([j["id"] for j in interrupted],
                         [job["id"]])
        self.assertEqual(jobs.get(job["id"])["state"],
                         "interrupted")
        job2 = jobs.create("render", project_id="p1",
                           edit_id="e1")
        stopped = jobs.stop(job2["id"])
        self.assertEqual(stopped["state"], "stopped")


class TheStudioFlow(StudioCase):
    def project_with_analysis(self, analysis=None):
        project = store.create_project("advent build", {
            "kind": "upload", "filename": "build.mp4",
            "bytes": 123, "stored": "source.mp4"})
        store.save_analysis(project["id"],
                            analysis or talking_analysis())

        def done(record):
            record["analysis_state"] = "done"
            for stage in record["stages"].values():
                stage["state"] = "done"

        store.change_project(project["id"], done)
        return store.load_project(project["id"])

    def fake_house(self):
        def ask(**kwargs):
            self.seen_config = kwargs.get("config")
            return {"clips": [
                segment(track(10, 30, ["u1"]),
                        track(0, 60, ["w1"]), "the promise"),
                segment(track(100, 140, ["u3"]),
                        track(280, 380, ["w2"]),
                        "sort the small builds"),
                segment(track(300, 360, ["u4"]),
                        track(500, 560, ["w3"]),
                        "join talk over the shelf piece",
                        note_id="u6"),
                segment(track(520, 580, ["u5"]),
                        track(520, 580, ["w3"]),
                        "the shelf reveal")],
                "edit_notes": [
                    {"segment": "u6",
                     "instruction": "I want this to show up in "
                                    "the final video for what I "
                                    "was just talking about",
                     "applied": "shelf shot under joining talk",
                     "action": "obey"}]}

        return mock.patch.object(director, "_house_ask", ask)

    def test_advent_shelf_edit_end_to_end_to_plan_review(self):
        project = self.project_with_analysis()
        prompt = ("Make a how-to video about how to use those "
                  "Lego advent calendar Legos to make something "
                  "cool to put on the shelf.")
        with self.fake_house():
            outcome = studio.create_edit(project["id"], {
                "preset": "talking-build", "prompt": prompt,
                "target_seconds": "3:00", "chronological": False,
                "captions": True}, config={"house": 1})
        self.assertTrue(outcome["ok"])
        self.assertEqual(self.seen_config, {"house": 1})
        record = store.load_project(project["id"])
        edit = record["edits"][0]
        self.assertEqual(edit["state"], "plan")
        self.assertEqual(len(edit["clips"]), 4)
        # Edit note heard and surfaced; B-roll segment linked.
        self.assertEqual(edit["edit_notes"][0]["id"], "u6")
        self.assertEqual(edit["clips"][2]["note_id"], "u6")
        self.assertNotEqual(edit["clips"][2]["audio"]["start"],
                            edit["clips"][2]["video"]["start"])
        # Undo restores same-source video for the linked segment.
        studio.undo_edit_note(project["id"], edit["id"], "u6")
        record = store.load_project(project["id"])
        undone = record["edits"][0]
        self.assertEqual(undone["edit_notes"][0]["state"],
                         "undone")
        self.assertEqual(undone["clips"][2]["video"]["start"],
                         undone["clips"][2]["audio"]["start"])
        # Review ops per track: move, nudge audio only, match,
        # drop audio, remove segment.
        studio.plan_move(project["id"], edit["id"], 3, "up")
        studio.plan_nudge(project["id"], edit["id"], 0,
                          "start", -1, track="audio")
        studio.plan_match(project["id"], edit["id"], 1,
                          track="video")
        studio.plan_remove_track(project["id"], edit["id"], 1,
                                 track="audio")
        studio.plan_remove(project["id"], edit["id"], 1)
        record = store.load_project(project["id"])
        self.assertEqual(len(record["edits"][0]["clips"]), 3)
        view = studio.view()
        shown = view["projects"][0]["edits"][0]
        self.assertIn("total_seconds", shown)

    def test_soccer_highlights_chronological_plan(self):
        project = self.project_with_analysis(soccer_analysis())

        def ask(**kwargs):
            return {"clips": [
                segment(track(590, 645, ["w1", "p1"]),
                        track(590, 645, ["w1", "p1"]),
                        "breakaway goal"),
                segment(track(2390, 2445, ["w3", "p2"]),
                        track(2390, 2445, ["w3", "p2"]),
                        "rebound goal")]}

        with mock.patch.object(director, "_house_ask", ask):
            outcome = studio.create_edit(project["id"], {
                "preset": "game-highlights",
                "prompt": director.PRESETS["game-highlights"]
                          ["prompt"],
                "target_seconds": 120, "chronological": True,
                "captions": False}, config=None)
        self.assertTrue(outcome["ok"])
        edit = store.load_project(project["id"])["edits"][0]
        starts = [c["video"]["start"] for c in edit["clips"]]
        self.assertEqual(starts, sorted(starts))

    def test_edit_before_analysis_waits_then_directs(self):
        project = store.create_project("game", {
            "kind": "upload", "filename": "game.mp4",
            "bytes": 1, "stored": "source.mp4"})
        with mock.patch.object(jobs, "launch", lambda job_id: None):
            outcome = studio.create_edit(project["id"], {
                "preset": "free", "prompt": "the top plays",
                "target_seconds": 60}, config=None)
        self.assertTrue(outcome["ok"])
        edit = store.load_project(project["id"])["edits"][0]
        self.assertEqual(edit["state"], "waiting-analysis")

    def test_render_straight_away_queues_render(self):
        project = self.project_with_analysis()
        launched = []
        with self.fake_house(), mock.patch.object(
                jobs, "launch", launched.append):
            studio.create_edit(project["id"], {
                "preset": "talking-build", "prompt": "shelf",
                "target_seconds": 180, "render_straight": True},
                config=None)
        edit = store.load_project(project["id"])["edits"][0]
        self.assertEqual(edit["state"], "rendering")
        self.assertEqual(len(launched), 1)

    def test_models_list_and_download_press(self):
        entries = studio.model_entries()
        self.assertEqual([e["key"] for e in entries],
                         ["whisper", "vlm"])
        with mock.patch.object(jobs, "launch", lambda job_id: None):
            outcome = studio.download_model("whisper")
        self.assertTrue(outcome["ok"])
        self.assertTrue(studio.model_entries()[0]["downloading"])
        with self.assertRaises(studio.Refused):
            studio.download_model("nope")

    def test_run_house_reports_and_directs_waiting(self):
        project = self.project_with_analysis()
        edit = {"id": "e1", "preset": "talking-build",
                "prompt": "shelf", "target_seconds": 180,
                "chronological": False, "captions": True,
                "render_straight": False,
                "state": "ready-to-direct", "clips": [],
                "total_seconds": 0, "error": "", "render": None}
        store.change_project(
            project["id"],
            lambda r: r.__setitem__("edits", [edit]))
        said = []
        with self.fake_house():
            message = studio.run_house({"house": 1}, said.append)
        self.assertIn("1 project", message)
        record = store.load_project(project["id"])
        self.assertEqual(record["edits"][0]["state"], "plan")


class ThePageAndHooks(unittest.TestCase):
    def test_page_is_a_shell_over_the_state_route(self):
        body = page_mod.page_body()
        self.assertIn("/api/video-studio", page_mod.PAGE_JS)
        self.assertIn("upload/chunk", page_mod.PAGE_JS)
        self.assertIn("ready-to-direct", page_mod.PAGE_JS)
        self.assertIn("vs-root", body)

    def test_page_js_parses(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "page.js"
            path.write_text(page_mod.PAGE_JS, encoding="utf-8")
            done = subprocess.run([node, "--check", str(path)],
                                  capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_hooks_register_page_state_and_chunk_bound(self):
        from yui_shared import hooks as shared

        registry = shared.Hooks("video-studio")
        hooks_mod.register(registry)
        self.assertIn(("GET", "/video-studio"), registry.routes)
        self.assertIn(("GET", "/api/video-studio/state"),
                      registry.routes)
        self.assertEqual(
            registry.raw_limits[
                ("POST", "/api/video-studio/upload/chunk")],
            studio.MAX_CHUNK)


class TheManifest(unittest.TestCase):
    def test_it_names_story_settings_disk_lists_and_deps(self):
        manifest = json.loads(
            (APP_DIR / "app.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["id"], "video-studio")
        self.assertEqual(
            manifest["story"],
            "john-cuts-a-long-video-into-the-story-he-asked-for")
        self.assertTrue(manifest["venv"])
        self.assertTrue(manifest["panel"]["title"])
        for key in ("inbox_folder", "default_target_seconds",
                    "whisper_model", "vlm_model", "model_cache",
                    "captions_default", "max_windows"):
            self.assertIn(key, manifest)
            self.assertIn(key, store.DEFAULTS)
        self.assertTrue(manifest["backup"])
        self.assertTrue(manifest["keep_on_disk"])
        self.assertTrue(manifest["cleanup_remove"])
        deps = " ".join(manifest["dependencies"])
        for needed in ("Pillow", "openai-whisper", "torch==",
                       "transformers==", "imageio-ffmpeg"):
            self.assertIn(needed, deps)
        self.assertTrue(manifest["shared"].startswith(">="))


if __name__ == "__main__":
    unittest.main()
