# John cuts a long video into the story he asked for

As John, I want to give Yui a long video and an idea of what I want,
and get back a finished cut that tells that story, so an hour of
footage becomes the few minutes worth watching without me scrubbing
a timeline.

Two examples this is designed around:

1. **Talking build.** A long video of me building a Lego and talking
   about it, cut down to a script using my transcribed audio: the
   best take of each point, pauses, fumbles and repeats gone, clips
   joined so the finished video says the thing cleanly and shows the
   build progressing, ending on the finished thing. John's first
   live test of this shape (2026-12-23): a video about how to use
   the Lego advent calendar Legos - the many small builds and pieces
   - to make something cool to put on the shelf, taught as a how-to
   and ending on the shelf-worthy finished thing.
2. **Game highlights.** A long video of my kid playing soccer, cut
   down to the top parts: the plays that matter, in game order, each
   with its lead-in and the reaction after it, crowd audio kept.

A project is one source video. Analysis is done once per source and
cached - probe, audio loudness and silence map, transcription with
word timestamps when there is speech, timestamp-labelled contact
sheets watched window by window by the judge model - so each edit
(a prompt, a target length, a plan, a render) reuses it, and
re-directing with a different idea never redoes the watching. Every
stage's state is visible on the page (queued, running with progress,
done, failed with the reason), jobs run in a worker process of their
own so a restart never kills work in flight, Stop lands, and a
restart resumes at the first unfinished stage. Cheap-first: analysis
and the plan come before any rendering, and a failed cheap part
errors and stops - never a fallback montage of random clips.

Getting a long video in never needs the whole file in memory: the
page uploads in bounded chunks the app appends in order, checking
the offset each time, so a dropped connection resumes; and an inbox
folder setting lists videos already on the house to take in without
uploading, never moving or deleting my file.

The house model directs from a segment catalogue - transcript
utterances, window descriptions with scores, audio peaks, scene
cuts - and answers with an ordered segment list. Audio and video
are separate picks per segment and may come from different times
(John, 2026-12-23): he talks about a thing in one place and shows
it later, so the talking audio plays over the later showing video;
same-source audio/video is the special case where ranges match, as
in a soccer play with its crowd. Code validates the plan before
anything renders: both tracks inside the source and grounded in
named catalogue segments, sane lengths, total near the target,
chronological when the preset demands it; speech snaps to word
boundaries and sets the segment duration, video extends, holds or
trims to cover it, highlight segments pad both tracks together.
An invalid plan gets one retry with the errors named; a second
invalid plan fails the edit with the reason.

Spoken edit notes are instructions, not script: when John says to
the editor "I want this to show up in the final video for what I
was just talking about", that utterance is excluded from the
finished audio and the link it states is obeyed - the visual that
follows the note attaches to the spoken segment before it. The
plan review surfaces every note heard, with an Undo.

Presets are editable prompt text, not modes: Talking build and Game
highlights prefill the prompt box and the defaults, Free prompt is
just the box, and I can edit every word before pressing. The plan is
shown for review - per segment the audio pick (transcript line,
times) and the video pick (thumbnail, window description, times),
the director's why, total against target - and each segment and
each track can be removed, moved, nudged or matched to the other
track before the
Render press; a "render straight away" tick skips the review.
Rendering joins the clips with hard cuts, original audio kept, a
retimed SRT always written, burn-in captions a toggle, and the
finished MP4 is verified, watchable on the page, and downloadable.

Whisper and the judge model are in the page's model list with
Download presses; nothing downloads itself, and the two are never on
the card together. No audio track, or no speech found, is stated on
the project and analysis continues visual-only - it is not a
failure. No ffmpeg is a stated refusal naming the Install ffmpeg
press.

## Acceptance criteria

1. A long video gets in by chunked upload: chunks append in order at
   the checked offset, a wrong offset is refused with the offset the
   app actually holds (so the page resumes), and finishing verifies
   the received size before the project exists.
2. An inbox folder setting lists videos already on the house; taking
   one in makes a project without moving or deleting the original
   file, and a name that escapes the inbox folder is refused.
3. Analysis is cached per source: probe, audio map, transcript and
   window watching each record their state, a finished stage is not
   redone for a second edit or a re-direct, and a restart resumes at
   the first unfinished stage.
4. Transcription runs only when there is an audio track; no audio or
   no speech is stated on the project and analysis continues
   visual-only, while a transcription failure (model missing, card
   trouble) fails the stage with the reason and stops - no silent
   visual-only fallback pretending the ears worked.
5. The watching stage bounds its work: window size adapts to length
   so a long video is watched in a bounded number of
   timestamp-labelled contact-sheet windows, each returning a
   description and scores into the catalogue.
6. The director is asked through the house model with the config
   threaded from the press, and gets the prompt, preset, target
   length, chronological demand and the segment catalogue; its
   answer is an ordered clip list naming catalogue segments and a
   why per clip.
7. Code validates the plan: clips inside the source, in before out,
   sane min/max clip length, total near the target, chronological
   when demanded, every clip grounded in named catalogue segments;
   an invalid plan retries once with the errors named and a second
   invalid plan fails the edit in words, with nothing rendered.
8. Speech clips snap to word boundaries from the transcript, never
   mid-word, and highlight clips keep their lead-in and reaction
   padding inside the source bounds.
9. The Talking build preset prefills an editable prompt and defaults
   (captions on, reordering allowed) aimed at a clean script from my
   own words showing the build progressing, and its example prompt
   covers many small pieces or builds becoming one display piece,
   taught as a how-to and ending on the finished reveal (John's
   Lego advent calendar shelf build, his first live test); the Game highlights
   preset prefills an editable prompt and defaults (captions off,
   chronological) aimed at the top plays with lead-in, reaction and
   crowd audio; Free prompt is just the box.
10. The plan review shows each clip's thumbnail, in-out times,
    length, source line and why, with the total against the target;
    clips can be removed, moved up/down and nudged, the prompt can
    be changed and re-directed against the cached analysis, and
    Render is its own press unless "render straight away" was ticked.
11. Rendering trims and normalises each clip and joins with hard
    cuts and original audio, writes a retimed SRT from the
    transcript, burns captions in only when the toggle is on, and
    verifies the finished MP4's duration and audio before calling
    it done; a render failure names the clip and keeps ffmpeg's log.
12. The finished video is watchable on the page and downloadable,
    with the SRT beside it; the source, plan and render sizes are
    listed on the page so disk use is visible.
13. Whisper and the judge model appear in the page's model list with
    Download presses and their state (missing, downloading, ready);
    nothing downloads itself, a stage that needs a missing model
    says so and names the press, and the two models are never loaded
    on the card at the same time.
14. Jobs run in a worker process of their own with visible stage
    progress; Stop lands and leaves the project resumable, and a
    failed stage renders its reason and the next action in place -
    never a silent blank, spinner or "loading" that reads as done.
15. The dashboard tile has a Run press; Run re-scans the inbox and
    starts queued work, and the panel summarises projects and edits
    in flight.
16. Settings surface in Controller Settings: inbox folder, default
    target length, whisper and judge model names, captions default,
    model cache; the manifest declares the story, dependencies with
    a venv, the shared floor, and the three disk lists (records,
    transcripts, plans and captions backed up; sources and renders
    kept on disk; contact sheets, thumbnails and upload leftovers
    removed on cleanup).
17. The page opens and the tests run without the card stack: heavy
    imports live inside the functions that use them, and a missing
    ffmpeg is a stated refusal naming the Install ffmpeg press, not
    a crash.
18. Both examples work end to end against fakes in tests: a talking
    build source with a transcript becomes a reordered, word-snapped
    script cut with captions, and a soccer source with window
    descriptions and crowd peaks becomes a chronological highlights
    cut - each through plan review to a verified render command set.
19. Audio and video are separate tracks per segment: a segment's
    audio range and video range may come from different times, so
    narration about a thing plays over the later shot showing it,
    while same-source ranges keep talking-to-camera and soccer
    crowd audio as they were. Validation fits mismatched ranges
    by the stated rules (speech sets duration and never cuts
    mid-word; video extends, holds or trims), the plan review
    shows and edits each track independently, and rendering takes
    video and audio from their separate source ranges.
20. Spoken edit notes are detected, excluded from the finished
    audio, and obeyed as links: a note like "I want this to show
    up in the final video for what I was just talking about"
    attaches the following visual to the spoken segment before
    it, a plan that leaves an obeyed note in the audio is
    refused, and the review surfaces each note heard with an
    Undo that restores same-source video.
