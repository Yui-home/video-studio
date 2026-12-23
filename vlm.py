"""The studio's eyes: Qwen3-VL-8B-Instruct, on the card.

The same judge model image-studio picked (2026-11-21) for looking
at pictures and answering in JSON, carried here as this app's own
copy of the asking code - apps do not pull each other in - while
the weights themselves are shared through the house model cache,
so the 17 GB snapshot lives on the machine once. It reads a
timestamp-labelled contact sheet per window and says what happens
in that window.

It loads from the model caches only: a snapshot not on the machine
is a refusal naming the Download press in the page's model list,
never a silent download. Heavy packages are imported inside the
functions that use them, so importing this opens nothing.
"""

from __future__ import annotations

import gc
import json
import re
from pathlib import Path
from typing import Any, Iterable

MODEL_ID = "Qwen/Qwen3-VL-8B-Instruct"
# What it takes of the card at bfloat16, for its turn in the house's
# card queue.
CARD_GB = 17.0


class Unavailable(Exception):
    """The model cannot open or answer: cuda, missing, or answer."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


def caches(extra: Iterable[str | Path] = ()) -> list[str | None]:
    """The shared model cache first, then each configured one."""
    found: list[str | None] = []
    try:
        from yui_shared import imagegen

        found.append(str(imagegen.cache_dir()))
    except Exception:  # noqa: BLE001 - no shared cache: the default
        found.append(None)
    for cache in extra:
        if cache and str(cache) not in found:
            found.append(str(cache))
    return found


def locate(model: str, extra: Iterable[str | Path] = ()) -> Path:
    """The snapshot folder of a model already on the machine, or
    Unavailable. A folder is used as it is; a model id is looked
    for in each cache with local files only."""
    if Path(model).is_dir():
        return Path(model)
    from huggingface_hub import snapshot_download

    looked = []
    for cache in caches(extra):
        looked.append(cache or "the default cache")
        try:
            return Path(snapshot_download(
                model, cache_dir=cache, local_files_only=True))
        except Exception:  # noqa: BLE001 - not here; try the next
            continue
    raise Unavailable(
        "missing",
        f"{model} is in none of: {', '.join(looked)}. Press "
        "Download beside the judge model in the Video studio "
        "page's model list.")


def present(model: str, extra: Iterable[str | Path] = ()) -> bool:
    try:
        where = locate(model, extra)
    except Exception:  # noqa: BLE001 - absence is the answer
        return False
    return (where / "config.json").is_file()


def _patch_embed_as_matmul(text_encoder: Any) -> bool:
    """Run the vision tower's patch embedding as the one matmul it
    is. Qwen3-VL embeds each patch with a Conv3d whose kernel
    equals its stride; on this card under Windows cuDNN runs that
    Conv3d pathologically slowly (measured in image-studio,
    2026-11-20: 92 s for one picture against 0.002 s as a matmul).
    Only a Conv3d whose kernel is its stride is replaced."""
    visual = getattr(getattr(text_encoder, "model", None),
                     "visual", None)
    embed = getattr(visual, "patch_embed", None)
    proj = getattr(embed, "proj", None)
    if proj is None or type(proj).__name__ != "Conv3d" \
            or tuple(proj.kernel_size) != tuple(proj.stride):
        return False
    import torch.nn.functional as F

    def forward(hidden_states):
        weight = proj.weight
        flat = hidden_states.to(weight.dtype).reshape(
            -1, weight[0].numel())
        return F.linear(flat, weight.reshape(weight.shape[0], -1),
                        proj.bias)

    embed.forward = forward
    return True


def parse_json(text: str) -> dict[str, Any]:
    """The JSON object in a model's answer, or Unavailable. Models
    wrap answers in fences and prose despite being told not to;
    the object is found by its braces, and anything else is an
    answer that cannot be used, said so."""
    cleaned = re.sub(r"```(?:json)?", "", text or "").strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        raise Unavailable("answer",
                          "the model did not answer in JSON")
    try:
        parsed = json.loads(cleaned[start:end + 1])
    except ValueError as exc:
        raise Unavailable(
            "answer",
            f"the model's JSON could not be read: {exc}") from exc
    if not isinstance(parsed, dict):
        raise Unavailable("answer",
                          "the model answered JSON that is not "
                          "an object")
    return parsed


class Vlm:
    """Qwen3-VL-8B-Instruct, open on the card until closed."""

    def __init__(self, source: str | Path = MODEL_ID, *,
                 extra_caches: Iterable[str | Path] = ()):
        import torch

        if not torch.cuda.is_available():
            raise Unavailable(
                "cuda",
                "Torch is installed without CUDA support, so the "
                "judge model cannot use the graphics card. Press "
                "Install dependencies on the Video studio row on "
                "the Apps page.")
        where = locate(str(source), extra_caches)
        from transformers import (AutoProcessor,
                                  Qwen3VLForConditionalGeneration)

        self.torch = torch
        self.model = Qwen3VLForConditionalGeneration.from_pretrained(
            str(where), dtype=torch.bfloat16, local_files_only=True)
        self.fast_patch_embed = _patch_embed_as_matmul(self.model)
        self.model.to("cuda")
        self.model.eval()
        self.processor = AutoProcessor.from_pretrained(
            str(where), local_files_only=True)

    def ask(self, system: str, lines: list[str],
            pictures: list[tuple[Any, str]] = ()) -> str:
        """One question, answered as text. `pictures` are (picture,
        caption) pairs; each goes in as a picture part followed by
        its caption, after the text lines."""
        content: list[dict[str, Any]] = [
            {"type": "text", "text": "\n".join(lines)}]
        for picture, caption in pictures:
            content.append({"type": "image", "image": picture})
            content.append({"type": "text", "text": caption})
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": content},
        ]
        text = self.processor.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True)
        inputs = self.processor(
            text=[text], images=[p for p, _c in pictures] or None,
            padding=True, return_tensors="pt").to("cuda")
        with self.torch.inference_mode():
            made = self.model.generate(
                **inputs, max_new_tokens=1024, do_sample=False)
        trimmed = [out[len(one):] for one, out in
                   zip(inputs.input_ids, made)]
        return self.processor.batch_decode(
            trimmed, skip_special_tokens=True)[0].strip()

    def ask_json(self, system: str, lines: list[str],
                 pictures: list[tuple[Any, str]] = ()) -> dict:
        """One question, answered as a JSON object."""
        return parse_json(self.ask(system, lines, pictures))

    def close(self) -> None:
        """Let the model go, and give the card its memory back."""
        model = getattr(self, "model", None)
        if model is not None:
            del self.model
        self.processor = None
        gc.collect()
        self.torch.cuda.empty_cache()
