# video-studio

Give it a long video and an idea; it transcribes, watches, picks
the parts that tell that story, and cuts them into a finished
video. This is the app's own repository; installed into the house
by core's Apps page, it runs there as the `video-studio` app, page
at `/video-studio`.

Two shapes it is designed around: a **talking build** (a long Lego
build cut down to a clean script from the transcribed words,
ending on the finished thing - John's first live test is using the
Lego advent calendar Legos to make something cool for the shelf)
and **game highlights** (a kid's soccer game cut to the top plays,
in order, crowd audio kept). Presets are editable prompt text, not
modes; a free prompt works for anything else.

## How it works

A project is one source video, in by chunked upload (bounded
chunks appended at the checked offset, so a multi-GB phone video
never sits in memory and a dropped connection resumes) or taken
in from the `inbox_folder` setting, referenced in place and never
moved or deleted. Analysis runs once per source and is cached:
probe, per-second loudness/silence/peaks, Whisper large-v3-turbo
transcription with word timestamps when there is speech (no audio
or no speech is stated, visual-only continues), then
timestamp-labelled contact sheets per window watched by the
Qwen3-VL-8B judge model into descriptions and scores. Window size
adapts to length so watching stays bounded.

Each edit is a prompt, a target length and a plan. The house model
directs from the segment catalogue (utterances, windows, peaks)
and answers with ordered segments picking audio and video tracks
separately (narration over later B-roll is the normal case),
naming the segments each track comes from and why; spoken
edit notes are excluded from the audio and obeyed as links; code validates the plan against the catalogue, snaps
speech to word boundaries, pads highlights with lead-in and
reaction, retries once with the errors named, then fails in words.
The plan is reviewed on the page - thumbnail, times, source line,
why, total against target - with remove/move/nudge and re-direct
against the cached analysis, before the Render press (a "render
straight away" tick skips review). Rendering is ffmpeg hard cuts
with original audio, a retimed SRT always, optional burn-in
captions, and a verified MP4 to watch or download.

Whisper and the judge are in the page's model list with Download
presses; nothing downloads itself, and the two are never on the
card together. Jobs run in worker processes of their own with
visible stage progress and a Stop that leaves the project
resumable. The tile's Run re-scans the inbox, starts queued work
and directs anything waiting.

Settings (Controller Settings): `inbox_folder`,
`default_target_seconds`, `whisper_model`, `vlm_model`,
`model_cache`, `captions_default`, `max_windows`.

Disk lists: project records, analysis and captions are backed up;
source videos and finished renders are kept on disk (sizes listed
on the page); contact sheets, thumbnails and upload leftovers are
removed on cleanup.

## Running its tests here

The suite needs only the shared package beside it (or its shims)
and Pillow for the contact-sheet test; the card work is faked.

    python -m pytest tests/ -q

Real Whisper/judge/director/ffmpeg behaviour is proven only on
the house machine, by running the two examples.
