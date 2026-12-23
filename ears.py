"""The studio's ears: Whisper large-v3-turbo, on the card.

The model the old video-edit music tool transcribed with, through
openai-whisper on the Torch build this app already declares for
the judge - one card stack, no second CUDA library set to keep
installed on Windows. Word timestamps are the point: speech clips
snap to whole words, and captions retime from the same words.

Weights live in the shared model cache beside the judge's, under
`whisper/`; a model not on the machine is a refusal naming the
Download press, never a silent download. Heavy imports stay
inside the functions.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Iterable

MODEL_NAME = "large-v3-turbo"
CARD_GB = 4.0


class Unavailable(Exception):
    """Transcription cannot run: missing, cuda, or failed."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


def cache_dir(extra: Iterable[str | Path] = ()) -> Path:
    """Where the whisper weights live: the shared model cache's
    whisper folder, or the configured cache's."""
    for cache in extra:
        if cache:
            return Path(cache) / "whisper"
    try:
        from yui_shared import imagegen

        return Path(imagegen.cache_dir()) / "whisper"
    except Exception:  # noqa: BLE001 - standalone, beside the app
        return Path(__file__).resolve().parent / "var" / "whisper"


def weights_path(name: str, extra: Iterable[str | Path] = ()) -> Path:
    return cache_dir(extra) / f"{name}.pt"


def present(name: str, extra: Iterable[str | Path] = ()) -> bool:
    return weights_path(name, extra).is_file()


def download(name: str, extra: Iterable[str | Path] = ()) -> Path:
    """Fetch the weights (the Download press's work)."""
    import whisper as openai_whisper

    folder = cache_dir(extra)
    folder.mkdir(parents=True, exist_ok=True)
    openai_whisper.load_model(name, download_root=str(folder),
                              device="cpu")
    return weights_path(name, extra)


def transcribe(audio_path: Path, *, name: str = MODEL_NAME,
               extra_caches: Iterable[str | Path] = (),
               progress: Callable[[str], None] | None = None,
               loader: Callable[..., Any] | None = None) -> dict:
    """Transcribe one wav: utterances with word timestamps.

    Returns {"language", "utterances": [{start, end, text,
    words: [{start, end, word}]}]}. An empty utterance list is a
    real answer (no speech), stated by the caller; a missing model
    or a card failure raises Unavailable with the reason."""
    if not present(name, extra_caches):
        raise Unavailable(
            "missing",
            f"Whisper {name} is not on this machine. Press "
            "Download beside Whisper in the Video studio page's "
            "model list.")
    if loader is None:
        loader = _load
    model = loader(name, cache_dir(extra_caches))
    if progress:
        progress("transcribing")
    try:
        result = model.transcribe(
            str(audio_path), word_timestamps=True,
            fp16=_cuda_available())
    except Exception as exc:  # noqa: BLE001 - reason is the answer
        raise Unavailable(
            "failed",
            f"Whisper could not transcribe: {exc}") from exc
    del model
    try:
        import gc

        import torch

        gc.collect()
        torch.cuda.empty_cache()
    except Exception:  # noqa: BLE001 - freeing is best-effort
        pass
    utterances = []
    for segment in result.get("segments") or []:
        text = str(segment.get("text") or "").strip()
        if not text:
            continue
        words = [{
            "start": round(float(w["start"]), 2),
            "end": round(float(w["end"]), 2),
            "word": str(w.get("word") or "").strip(),
        } for w in segment.get("words") or [] if w.get("word")]
        utterances.append({
            "start": round(float(segment["start"]), 2),
            "end": round(float(segment["end"]), 2),
            "text": text, "words": words,
        })
    return {"language": result.get("language") or "",
            "utterances": utterances}


def _cuda_available() -> bool:
    try:
        import torch

        return bool(torch.cuda.is_available())
    except Exception:  # noqa: BLE001 - no torch, no fp16
        return False


def _load(name: str, folder: Path):
    import whisper as openai_whisper

    device = "cuda" if _cuda_available() else "cpu"
    return openai_whisper.load_model(
        name, download_root=str(folder), device=device)
