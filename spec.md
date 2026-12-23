# Video studio - spec

Story: `stories/john-cuts-a-long-video-into-the-story-he-asked-for.md`
(story-first; the code serves the story, and the story's criteria
map to tests in `stories/story_state.json`). Founding issue #1
carries the full design and John's first live test: a video about
how to use the Lego advent calendar Legos to make something cool
to put on the shelf.

## Semantics worth remembering

- Analysis is per source and cached (`analysis.json`); edits and
  re-directs reuse it. Directing happens in a press (the house
  config travels with the press); the worker only analyses and
  renders. The page auto-directs when analysis lands; Run directs
  anything left waiting.
- Cheap-first: a failed stage or a twice-refused plan errors and
  stops with the reason in place. No fallback montage, no silent
  visual-only when transcription itself failed. No audio / no
  speech is stated and visual-only continues - that is a fact
  about the source, not a failure.
- The director only picks from the catalogue and must name
  segments and a why per clip; code validates bounds, lengths,
  target total and chronology, snaps speech to words, pads
  highlights. Presets are editable prompt text.
- Upload is chunked at a stated bound (16 MB) with offset checks;
  the hooks raw-body route reads a whole body into memory, so one
  giant POST is never an option. Inbox videos are referenced in
  place, never moved or deleted.
- Whisper is openai-whisper on the declared Torch build (one card
  stack on Windows, no second CUDA library set); the judge is
  Qwen3-VL-8B-Instruct, the model image-studio picked, with this
  app's own copy of the asking code and shared weights cache.
  Both download only from their Download presses and are never
  loaded together; stages run in sequence under the card lock and
  the house card queue when the shared package offers it.
- Shared floor `>=0.48.0`: everything used (hooks, models,
  ffmpeg, card hold, jsonfile, panels, settings) exists in the
  fetched shared 0.48.0; the card-queue `turn` is taken only when
  present, as image-studio does.
- Dependencies: Pillow, accelerate, huggingface_hub,
  openai-whisper unpinned (newest passing), imageio-ffmpeg,
  torch/torchvision/transformers pinned to image-studio's proven
  set. Heavy imports live inside functions; page and tests open
  without the card stack. Windows-clean throughout.
- Out of v1: multiple sources, music beds, transitions beyond
  hard cuts, title cards, player tracking, publishing.
