"""`gen`: painting through a Provider (tickets 0379, 0378, 0381, 0380, 0143; spec §10 "Spend").

A call is planned first (`plan`): what it is for (a Source, a Look's edit, a Prop's state, a portrait's emotion, or the
next `extend` piece), its prompt, its input images, the Provider, model, size, quality and count, and its estimate. The
plan is refused before anything is sent or written when it passes a limit: the images per call, the calls per day, or the
month's budget. With `[providers] approve = "each"` the plan is written as a pending call (`.kiripix/calls/<id>.json`) for
the Owner's `kiripix approve <id>`; with `"none"` it is sent at once. Sending (`send`) checks the input images haven't
changed, calls the Provider, appends the cost ledger line, stores each image as a Variant the way `import` does (an
`extend` piece as a candidate, joined by no one), and logs the call in `history.jsonl`. `gen` never picks.

A sprite is painted through an operation, not an image call (ticket 0388, `kiripix.core.gen_sprite`): a character, a state,
or motion. Its plan is a list of jobs (PixelLab's endpoints) under one pending call, one approval and one estimate (the
jobs' sum); `send` sends them in order, one ledger line each, and stores what came back as a sheet.

PixelLab's plan (ticket 0411): with `[providers] pixellab_generations_month` set, a PixelLab call is estimated and capped in
generations (the month's allowance) instead of USD; `budget_usd_month` then caps the other Providers only.

The key is read from the Project's `.env` only (`OPENAI_API_KEY=...`), never from the environment, and it is written
nowhere. The caller holds the Asset lock (`approve`: the Project lock).
"""

from __future__ import annotations

import io
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from kiripix.checks import Finding, Position
from kiripix.core import atomic, cancel, changes, emotions, extend, journal, ledger, sources
from kiripix.core.assets import HISTORY_FILE, Asset, load_asset
from kiripix.core.errors import ExitCode, fail
from kiripix.core.graph import AssetGraph
from kiripix.core.hashing import HashCache, hash_bytes
from kiripix.core.images import load_rgba, png_bytes, read_as_png
from kiripix.core.kinds import all_providers
from kiripix.core.project import Project
from kiripix.core.settings import ProviderChoice
from kiripix.providers import InputImage, Provider, ProviderError, ProviderRequest
from kiripix.recipes.room_prompt import BIBLE, PROMPT_FILE, PROMPTS

PROVIDER_LOCK = "providers"  # held around a call's last limit check and its send, so two calls can't both pass the cap
CALLS_DIR = "calls"
CALL_SCHEMA_VERSION = 7  # 2 (ticket 0388): the operation, its non-image inputs and its jobs; a version-1 call is a plain image call
# 3 (ticket 0411): the estimate and allowance in generations, the seed and the target palette; a version-2 call has none
# 4 (ticket 0412): `keep_background`; a version-3 call has it false
# 5 (ticket 0413): `style_strength`; a version-4 call has none (the Provider's default)
# 6 (ticket 0415): an `init` input, `init_strength` and `text_guidance`; a version-5 call has none
# 7: `transparent`; a version-6 call has it false
ENV_FILE = ".env"
IMPORT_PROVIDER = "import"
GEN_KINDS = ("room", "prop", "portrait", "sprite")
DEFAULT_SQUARE = (1024, 1024)  # what a Prop or a portrait is painted at when `[providers.<id>] size` is empty
DEFAULT_EDIT = "Edit this image. Keep everything exactly the same except: {edit}"  # Lost-and-Found's wording (ticket 0143)
STRIP_EDGE = {"east": "left", "west": "right", "south": "top", "north": "bottom"}

Target = Literal["source", "look", "state", "emotion", "extend", "character", "sprite_state", "motion"]
Notice = Callable[[str], None]


class CallInput(BaseModel):
    """An image sent with the call: where it is (relative to the Project when inside it) and its hash when planned."""

    model_config = ConfigDict(extra="forbid")

    path: str
    sha256: str
    role: Literal["edited", "canvas", "reference", "frame", "init"]


class PlannedJob(BaseModel):
    """One job of an operation's plan (ticket 0388): a Provider operation, its endpoint, the direction it is for, its estimate,
    its inputs that aren't images (`params`), the images it sends (role -> index into the call's `inputs`) and, when it
    needs what an earlier job gave (a rig, keypoints), that job's index. Everything is fixed at planning; `send` only feeds
    a job its earlier job's answer."""

    model_config = ConfigDict(extra="forbid")

    operation: str = Field(description="The Provider's operation: create_character, create_state, estimate_rig, ...")
    endpoint: str = Field(description="The Provider's own endpoint, which the ledger line names.")
    direction: str | None = Field(None, description="The direction it is for (s, e, ...), when it is for one.")
    estimate_usd: float
    params: dict[str, Any] = Field({}, description="Its inputs that aren't images: a character ID, a description, a frame "
                                                   "count, keypoints.")
    images: dict[str, int] = Field({}, description="The images it sends: their role -> an index into the call's `inputs`.")
    needs: int | None = Field(None, description="The index of an earlier job whose answer it is fed (a rig, keypoints).")


class PendingCall(BaseModel):
    """A planned call, everything the Provider will be sent and what it is estimated to cost. Written to
    `.kiripix/calls/<id>.json` while it waits for the Owner (ticket 0381)."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = CALL_SCHEMA_VERSION
    id: str
    time: str
    asset: str
    target: Target = Field(description="What the images are for: source, look, state, emotion or extend; for a sprite: "
                                       "character, sprite_state or motion.")
    look: str | None = None
    state: str | None = None
    emotion: str | None = None
    sides: list[str] | None = Field(None, description="With extend: the canvas's sides.")
    provider: str
    model: str
    size: str = Field(description="WIDTHxHEIGHT asked for.")
    quality: str
    count: int
    prompt: str
    inputs: list[CallInput]
    estimated_usd: float
    remaining_usd: float = Field(description="The month's budget left before this call, UTC.")
    budget_usd_month: float
    fill: str | None = Field(None, description="With extend: the canvas's fill colour, #rrggbb, where the mask lets the "
                                               "Provider paint.")
    mask_sha256: str | None = Field(None, description="With extend: the SHA-256 of the mask, at the size sent.")
    input_fidelity: str | None = Field(None, description="The input_fidelity sent with the edit; None: left out.")
    again: str = Field(description="The `gen` command that plans this call again.")
    operation: str | None = Field(None, description="For a sprite: character, state or motion; None: a plain image call.")
    params: dict[str, Any] = Field({}, description="For an operation: its inputs that aren't images (the character's ID, "
                                                   "the canvas, the directions, the frame count, the state name), as planned.")
    jobs: list[PlannedJob] = Field([], description="For an operation: its jobs in the order they are sent. `estimated_usd` "
                                                   "is their sum.")
    estimated_generations: float | None = Field(None, description="The estimate in the Provider's generations (PixelLab's); "
                                                                  "None for a Provider that charges in USD.")
    generations_month: float | None = Field(None, description="On PixelLab's plan: the month's generations "
                                                              "(`[providers] pixellab_generations_month`); None: the call "
                                                              "counts in USD.")
    remaining_generations: float | None = Field(None, description="On PixelLab's plan: the month's generations left before "
                                                                  "this call, UTC.")
    seed: int | None = Field(None, description="The seed sent (`--seed`); None: left out.")
    palette: list[str] = Field([], description="The target palette's colours (#rrggbb, `--target-palette`): every pixel of "
                                               "every image is one of them. Empty: none.")
    palette_name: str | None = Field(None, description="The target palette's name, from its file.")
    max_colours: int | None = Field(None, description="The most colours each image may have (`--max-colours`).")
    keep_background: bool = Field(False, description="`--keep-background`: the Provider's own background removal is off "
                                                     "(PixelLab: `no_background: false`).")
    transparent: bool = Field(False, description="`--transparent`: the image is painted on a transparent background "
                                                 "(OpenAI: `background: \"transparent\"`).")
    style_strength: int | None = Field(None, description="`--style-strength`: how strongly the style image steers the "
                                                         "image, 0 to 100 (PixelLab's bitforge); None: the Provider's default.")
    init_strength: int | None = Field(None, description="`--init-strength`: how much of the init image (`--init`, the input "
                                                        "of role `init`) is kept (PixelLab's pixflux: 1 to 999); None: the "
                                                        "model's default.")
    text_guidance: float | None = Field(None, description="`--text-guidance`: how closely the image follows the prompt "
                                                          "(PixelLab's pixflux: 1 to 20); None: the model's default.")

    def on_plan(self) -> bool:
        return self.generations_month is not None


class Candidate(BaseModel):
    """An `extend` piece `gen` kept for the Owner to join (`extend add`), or not (ticket 0380)."""

    piece: str = Field(description="The piece's name, the start of its hash.")
    file: str = Field(description="Its PNG, relative to the Project.")
    add: str = Field(description="The command that joins it.")


class EmptyImage(BaseModel):
    """An image a call gave with next to nothing opaque (ticket 0412): stored all the same, so the spend has its record."""

    name: str = Field(description="The Variant's name (an extend call: the piece's).")
    file: str = Field(description="Its PNG, relative to the Project.")
    opaque: float = Field(description="The share of its pixels with alpha > 0, 0 to 1.")


class Sent(BaseModel):
    """What a sent call stored."""

    call: str
    usd: float
    estimated: bool
    usage: dict[str, int] = Field(description="The token counts the Provider reported; empty when it reported none.")
    month_spent_usd: float = Field(description="This month's spend (UTC), this call included.")
    variants: list[str] = Field(description="The new Variants' names (an extend call: none).")
    files: list[str] = Field(description="Every image stored, relative to the Project.")
    candidates: list[Candidate] = Field([], description="With extend: the pieces kept, joined by no one.")
    empty: list[EmptyImage] = Field([], description="The images stored with less than `[providers] empty_below` of their "
                                                    "pixels opaque, marked empty (ticket 0412).")
    generations: float | None = Field(None, description="What a Provider that charges in generations charged, summed over "
                                                        "the jobs sent; None when it charged in USD.")
    month_generations: float | None = Field(None, description="On PixelLab's plan: this month's generations used (UTC), "
                                                              "this call included.")
    jobs_sent: int = Field(0, description="For an operation: the jobs sent (a failed one included).")
    sheet: str | None = Field(None, description="For a sprite: the sheet stored in `src/sheets/` (its name), if the call made one.")
    clips: list[str] = Field([], description="For a sprite: the clips the sheet holds.")
    character_id: str | None = Field(None, description="For a sprite's character: its PixelLab ID, kept in `[sprite.pixellab]`.")
    replaced_character_id: str | None = Field(None, description="The character this call's replaced in `[sprite.pixellab]`.")
    next: str | None = Field(None, description="For a sprite: the command that goes on (`frames` reads the sheet).")


# planning


def _env_key(project: Project, name: str) -> str | None:
    """`name` from the Project's `.env` (`NAME=value`, `export NAME=value`, quotes stripped); None when it isn't there."""
    path = project.root / ENV_FILE
    if not path.is_file():
        return None
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        text = text.removeprefix("export ").strip()
        key, sep, value = text.partition("=")
        if sep and key.strip() == name:
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            return value or None
    return None


def key_for(project: Project, provider: Provider) -> str | None:
    """The Provider's key from the Project's `.env`, or the refusal `provider.key_missing`. None for a Provider with none."""
    if provider.key_name is None:
        return None
    key = _env_key(project, provider.key_name)
    if key is None:
        raise fail("provider.key_missing", f"the {provider.id} Provider needs {provider.key_name}, and the Project's "
                   f"{ENV_FILE} doesn't have it",
                   owner_action=f"Put a line {provider.key_name}=<your key> in {ENV_FILE} at the Project's root "
                                f"({ENV_FILE} is git-ignored; the key is never written anywhere else).",
                   exit_code=ExitCode.NEEDS_OWNER)
    return key


def provider_for(project: Project, name: str | None, again: str) -> Provider:
    chosen = name or project.settings.providers.default
    known = all_providers()
    if chosen == IMPORT_PROVIDER:
        raise fail("provider.not_generating", "the import Provider paints nothing: it is the Owner's own images, "
                   "brought in with `kiripix import`",
                   owner_action=f"Name a Provider that paints: {again} --provider {next(iter(sorted(known)), 'openai')}, "
                                "or set [providers] default in kiripix.toml.",
                   exit_code=ExitCode.NEEDS_OWNER)
    if chosen not in known:
        raise fail("provider.unknown", f"no Provider '{chosen}'; the Providers are {', '.join(sorted(known))}",
                   fix=f"{again} --provider {next(iter(sorted(known)), 'openai')}")
    return known[chosen]


def _fidelity(project: Project, provider: Provider, model: str, target: Target) -> str | None:
    """The input_fidelity an edit sends: `[providers.<id>] input_fidelity`, where `auto` asks for `high` on an `extend`
    piece and a Look's edit when the model takes it, and leaves it out otherwise."""
    section = getattr(project.settings.providers, provider.id, None)
    chosen = section.input_fidelity if isinstance(section, ProviderChoice) else "auto"
    if chosen == "off":
        return None
    if chosen != "auto":
        return chosen
    return "high" if target in ("extend", "look") and "high" in provider.fidelities(model) else None


# the size sent: an edited image is placed into it, top-left, at scale 1 when it fits and shrunk to fit when it doesn't,
# its right and bottom edges repeated into the rest; each result is cropped back to the placed image and scaled back. So a
# result lines up with the input pixel for pixel, and registration never fights a stretch the call itself made.


def _placement(size: tuple[int, int], sent: tuple[int, int]) -> tuple[float, tuple[int, int]]:
    width, height = size
    scale = 1.0 if width <= sent[0] and height <= sent[1] else min(sent[0] / width, sent[1] / height)
    return scale, (min(sent[0], max(1, round(width * scale))), min(sent[1], max(1, round(height * scale))))


def _resized(rgba: Any, size: tuple[int, int], nearest: bool = False) -> Any:
    import numpy as np
    from PIL import Image

    if (rgba.shape[1], rgba.shape[0]) == size:
        return rgba
    image = Image.fromarray(rgba, "RGBA").resize(size, Image.Resampling.NEAREST if nearest else Image.Resampling.LANCZOS)
    return np.asarray(image, dtype=np.uint8).copy()


def place_for_call(rgba: Any, sent: tuple[int, int]) -> Any:
    """The edited image as it is sent: placed into the size sent."""
    import numpy as np

    _, (width, height) = _placement((rgba.shape[1], rgba.shape[0]), sent)
    placed = _resized(rgba, (width, height))
    return np.pad(placed, ((0, sent[1] - height), (0, sent[0] - width), (0, 0)), mode="edge")


def edit_mask(canvas: Any, fill: tuple[int, int, int], sent: tuple[int, int]) -> Any:
    """The mask sent with an `extend` canvas: alpha 0 (paint) over the fill and over the padding, 255 (keep) over the kept
    strips; for a corner canvas both strips, the L. Black elsewhere, at the size sent."""
    import numpy as np

    kept = ~np.all(canvas[..., :3] == np.array(fill, dtype=np.uint8), axis=-1)
    alpha = np.zeros((*kept.shape, 4), dtype=np.uint8)
    alpha[..., 3] = np.where(kept, 255, 0).astype(np.uint8)
    _, (width, height) = _placement((canvas.shape[1], canvas.shape[0]), sent)
    placed = _resized(alpha, (width, height), nearest=True)
    return np.pad(placed, ((0, sent[1] - height), (0, sent[0] - width), (0, 0)), constant_values=0)


def unplace(result: Any, size: tuple[int, int], sent: tuple[int, int]) -> Any:
    """A result mapped back onto the edited image: brought to the size sent if the Provider answered another, cropped to
    where the image was placed, and scaled back to its size."""
    _, (width, height) = _placement(size, sent)
    return _resized(_resized(result, sent)[:height, :width], size)


def _hex(colour: tuple[int, int, int]) -> str:
    return "#" + "".join(f"{c:02x}" for c in colour)


def _colour(text: str) -> tuple[int, int, int]:
    return int(text[1:3], 16), int(text[3:5], 16), int(text[5:7], 16)


def _choice(project: Project, provider: Provider) -> tuple[str, str, str]:
    """The Owner's model, quality and size for the Provider (`[providers.<id>]`), or the Provider's defaults."""
    section = getattr(project.settings.providers, provider.id, None)
    if not isinstance(section, ProviderChoice):  # no section for this Provider (or a key of [providers] by that name)
        section = ProviderChoice()
    model = section.model or provider.default_model
    quality = section.quality or provider.default_quality
    size = section.size
    if provider.qualities and quality not in provider.qualities:
        raise fail("provider.quality_invalid", f"[providers.{provider.id}] quality '{quality}' is not one of "
                   f"{', '.join(provider.qualities)}",
                   owner_action=f"Set [providers.{provider.id}] quality to one of {', '.join(provider.qualities)}.")
    return model, quality, size


def _relative_or_absolute(project: Project, path: Path) -> str:
    shown = project.relative(path)
    return shown if not Path(shown).is_absolute() else path.resolve().as_posix()


def _resolve(project: Project, shown: str) -> Path:
    path = Path(shown)
    return path if path.is_absolute() else project.root / path


def _input(project: Project, path: Path, role: Literal["edited", "canvas", "reference", "frame", "init"]) -> CallInput:
    try:
        data = path.read_bytes()
    except (FileNotFoundError, IsADirectoryError, PermissionError):
        raise fail("gen.input_not_found", f"no image at {project.relative(path)}",
                   owner_action=f"Check the path {project.relative(path)}.") from None
    return CallInput(path=_relative_or_absolute(project, path), sha256=hash_bytes(data), role=role)


def _image_size(path: Path, shown: str) -> tuple[int, int]:
    rgba = load_rgba(path, shown)
    return int(rgba.shape[1]), int(rgba.shape[0])


def _template(root: Path, stem: str) -> Path | None:
    folder = root / PROMPTS
    if not folder.is_dir():
        return None
    found = sorted(p for p in folder.iterdir() if p.is_file() and p.stem == stem)
    return found[0] if found else None


def _render(project: Project, template: Path, fields: dict[str, Any]) -> str:
    """A prompt template rendered as the brief renders the room's (ticket 0348): sandboxed, a missing field an error."""
    from jinja2 import StrictUndefined, TemplateError, UndefinedError
    from jinja2.sandbox import SandboxedEnvironment

    try:
        import jinja2  # noqa: F401
    except ImportError:
        raise fail("setup.missing_dependency", "jinja2, which renders prompt templates, isn't installed in the environment "
                   "running kiripix: it was set up before jinja2 was a dependency and not synced since",
                   fix="uv sync  (in the Kiripix repository; then run kiripix through `uv run`)") from None
    shown = project.relative(template)
    bible = project.root / BIBLE
    fields = {**fields, "bible": bible.read_text(encoding="utf-8") if bible.is_file() else ""}
    env = SandboxedEnvironment(undefined=StrictUndefined, keep_trailing_newline=True, autoescape=False)
    try:
        return env.from_string(template.read_text(encoding="utf-8")).render(fields)
    except UndefinedError as error:
        raise fail("gen.prompt_field", f"{shown} uses a field gen doesn't have: {error.message}",
                   owner_action=f"Correct {shown}, or use one of: {', '.join(sorted(fields))}.",
                   exit_code=ExitCode.NEEDS_OWNER) from error
    except TemplateError as error:
        raise fail("gen.prompt_template", f"{shown} doesn't render: {error}",
                   owner_action=f"Correct the Jinja2 syntax in {shown}.", exit_code=ExitCode.NEEDS_OWNER) from error


def _edit_prompt(project: Project, asset: Asset, words: str | None, what: dict[str, str], again: str) -> str:
    """An edit's prompt: `style/prompts/<kind>-edit.<ext>` with the words as `edit`, else Lost-and-Found's wording."""
    if not words:
        raise fail("gen.prompt_needed", "an edit needs the words that say what changes", fix=f'{again} --prompt "<what changes>"')
    template = _template(project.root, f"{asset.kind}-edit")
    if template is None:
        return DEFAULT_EDIT.format(edit=words)
    return _render(project, template, {"asset": asset.id, "edit": words, **what})


def _room_prompt(graph: AssetGraph) -> str:
    """The room's prompt, as its brief built it (ticket 0348)."""
    asset = graph.asset.id
    state = graph.state("brief")
    if state.status != "done":
        why = {"stale": "its brief is out of date", "failed": "its brief failed"}.get(state.status, "its brief isn't built")
        raise fail("gen.no_prompt", f"{asset} has no prompt to paint from: {why}", fix=f"kiripix run {asset} brief")
    path = graph.output_dir(graph.spec("brief")) / PROMPT_FILE
    if not path.is_file():
        raise fail("gen.no_prompt", f"{asset}'s brief has no prompt: the Project has no {PROMPTS}/room.<ext>",
                   owner_action=f"Write the room template, {PROMPTS}/room.j2 (spec §4), or give the prompt: "
                                f'kiripix gen {asset} --prompt "<what to paint>".',
                   exit_code=ExitCode.NEEDS_OWNER)
    return path.read_text(encoding="utf-8")


def _picked_path(graph: AssetGraph, what: str, again: str) -> Path:
    asset = graph.asset
    found = sources.variants(asset)
    name = emotions.neutral_source(graph) if emotions.is_portrait(asset) else sources.picked(graph)
    if name is None or name not in found:
        if found:
            raise fail("gen.needs_source", f"{asset.id} has no picked Source for {what} to be made on",
                       fix=f"kiripix pick {asset.id} {next(iter(found))}")
        raise fail("gen.needs_source", f"{asset.id} has no Source for {what} to be made on",
                   owner_action=f"Make the Source first (kiripix gen {asset.id}, or kiripix import {asset.id} <png>), "
                                "then pick it.")
    return found[name]


def _extend_prompt(project: Project, graph: AssetGraph, sides: list[str], words: str | None) -> str:
    """The prompt for the next piece: `style/prompts/room-extend.<ext>`, else what the canvas is, the room's prompt and the
    words saying what the new area holds."""
    room_prompt = _room_prompt(graph)
    template = _template(project.root, "room-extend")
    if template is not None:
        return _render(project, template, {"asset": graph.asset.id, "prompt": room_prompt, "sides": sides,
                                           "edit": words or ""})
    edges = " and ".join(STRIP_EDGE[s] for s in sides)
    toward = " and ".join(sides)
    head = (f"The attached image is a canvas for the next part of a game room. The strip at its {edges} edge is part of "
            f"the finished painting; continue the painting {toward} over the flat fill, keeping the strip's content, "
            "camera, scale, light and style exactly, so the two join without a seam.")
    tail = f"\n\nThe new area holds: {words}" if words else ""
    return f"{head}\n\n{room_prompt.rstrip()}{tail}\n"


def _size_text(size: tuple[int, int]) -> str:
    return f"{size[0]}x{size[1]}"


def _parse_size(text: str) -> tuple[int, int]:
    width, _, height = text.partition("x")
    return int(width), int(height)


def estimate_text(call: PendingCall) -> str:
    """`est. $0.08; $9.92 of $10.00 left this month`, or on PixelLab's plan `est. 10 generations; 1990 of 2000 generations
    left this month`."""
    if call.on_plan():
        return (f"est. {call.estimated_generations or 0:g} generations; {call.remaining_generations or 0:g} of "
                f"{call.generations_month:g} generations left this month")
    return (f"est. ${call.estimated_usd:.2f}; ${call.remaining_usd:.2f} of ${call.budget_usd_month:.2f} left this month")


def notice_line(call: PendingCall) -> str:
    """The line `gen` shows before sending (ticket 0378)."""
    if call.operation is not None:
        jobs = "job" if len(call.jobs) == 1 else "jobs"
        return f"gen: {call.asset}, {call.operation} ({len(call.jobs)} {jobs}), {estimate_text(call)}"
    images = "image" if call.count == 1 else "images"
    return f"gen: {call.asset}, {call.count} {images}, {estimate_text(call)}"


class Left(NamedTuple):
    """What the month has left before a call: USD under `budget_usd_month`, and on PixelLab's plan its generations."""

    usd: float
    generations: float | None = None


def check_limits(project: Project, provider: Provider, count: int, inputs: int, estimate: float, again: str,
                 generations: float | None = None) -> Left:
    """Refuse a call past a limit, before anything is written or sent (tickets 0378, 0381). Returns the month's budget
    left before the call. On PixelLab's plan (ticket 0411) the call is capped by the month's generations, `generations` its
    estimate in them, and not by the USD budget."""
    limits = project.settings.providers
    most = min(limits.max_images_per_call, provider.max_count)
    if count > most:
        source = (f"[providers] max_images_per_call is {limits.max_images_per_call}"
                  if most == limits.max_images_per_call else f"the {provider.id} Provider takes at most {most}")
        raise fail("provider.too_many_images", f"-n {count} asks for more images than one call may: {source}",
                   fix=f"{again} -n {most}")
    if inputs > provider.max_images_in:
        raise fail("provider.too_many_inputs", f"the call sends {inputs} images and the {provider.id} Provider takes "
                   f"{provider.max_images_in}", fix=again.split(" --reference ")[0])
    now = ledger.now()
    day = now.strftime("%Y-%m-%d")
    if ledger.calls_on_day(project, day) >= limits.max_calls_per_day:
        raise fail("provider.daily_limit", f"{limits.max_calls_per_day} Provider calls were sent today (UTC), the most "
                   "[providers] max_calls_per_day allows",
                   owner_action="Wait for tomorrow (UTC), or raise [providers] max_calls_per_day in kiripix.toml.",
                   exit_code=ExitCode.NEEDS_OWNER)
    month = now.strftime("%Y-%m")
    budget = limits.budget_usd_month
    spent = ledger.spent_in_month(project, month)
    remaining = round(budget - spent, ledger.CENTS)
    allowance = limits.pixellab_generations_month
    if allowance is not None and ledger.plan_covers(limits, provider.id, now.isoformat(timespec="seconds")):
        used = ledger.plan_generations_in_month(project, month)
        left = round(allowance - used, ledger.CENTS)
        wanted = generations if generations is not None else provider.generations_for_usd(estimate) or 0.0
        if round(used + wanted, ledger.CENTS) > allowance:
            raise fail("cost.generations_exceeded", f"the call is estimated at {wanted:g} generations and {max(left, 0):g} "
                       f"of PixelLab's {allowance:g} are left this month (UTC): it would go over the plan, so it wasn't sent",
                       owner_action="Wait for next month, or raise [providers] pixellab_generations_month in kiripix.toml "
                                    "if the plan gives more.",
                       exit_code=ExitCode.NEEDS_OWNER)
        return Left(remaining, left)
    if round(spent + estimate, ledger.CENTS) > budget:
        raise fail("cost.budget_exceeded", f"the call is estimated at ${estimate:.4f} and ${max(remaining, 0):.4f} of the "
                   f"${budget:.2f} budget is left this month (UTC): it would go over the cap, so it wasn't sent",
                   owner_action="Raise [providers] budget_usd_month in kiripix.toml, or wait for next month.",
                   exit_code=ExitCode.NEEDS_OWNER)
    return Left(remaining)


def plan_fields(project: Project, provider: Provider, left: Left, generations: float | None) -> dict[str, Any]:
    """The pending call's spend fields: the USD left and, on PixelLab's plan, the generations."""
    return {"remaining_usd": left.usd, "budget_usd_month": project.settings.providers.budget_usd_month,
            "estimated_generations": generations, "remaining_generations": left.generations,
            "generations_month": project.settings.providers.pixellab_generations_month
            if left.generations is not None else None}


class PlainOptions(BaseModel):
    """What `gen` may say of a plain image call beyond its prompt (ticket 0411): the Provider's model, the size, a seed and a
    target palette (its colours from a list or a palette file, its name, the most colours an image may have)."""

    model_config = ConfigDict(extra="forbid")

    model: str | None = None
    size: str | None = None
    seed: int | None = None
    palette: str | None = None
    max_colours: int | None = None
    keep_background: bool = False
    transparent: bool = False
    style_strength: int | None = None
    init: Path | None = None
    init_strength: int | None = None
    text_guidance: float | None = None


def check_style_strength(provider: Provider, model: str, strength: int | None, styled: bool, flag: str,
                         again: str) -> None:
    """Refuse `--style-strength` for a model that takes none, or with no style image (`flag`, the option that gives one)."""
    if strength is None:
        return
    if not provider.takes_style_strength(model):
        takes = [m for m in provider.models if provider.takes_style_strength(m)]
        named = f"; {', '.join(takes)} does" if takes else ""
        raise fail("gen.style_strength_unsupported", f"{provider.id}'s {model} takes no style strength{named}",
                   fix=_without(again, "--style-strength"))
    if not styled:
        raise fail("gen.style_strength_unsupported", f"--style-strength {strength} steers a style image, and the call "
                   f"sends none ({flag})", fix=_without(again, "--style-strength"))


def _without(again: str, *flags: str) -> str:
    """`again` with each named flag and its value taken out, every other flag kept (a fix replaces only the faulty one). A
    value is a word or a JSON string (`--prompt "..."`); a flag with no value (`--from-frames`) goes alone."""
    for flag in flags:
        again = re.sub(rf' {re.escape(flag)}(?= |$)(?: (?!--)(?:"(?:[^"\\]|\\.)*"|\S+))?', "", again)
    return again


def read_palette(cwd: Path, text: str, again: str) -> tuple[list[str], str | None]:
    """`--target-palette`: a palette file (`.gpl`, `.hex`, or any text of one `#rrggbb` a line) or colours `#rrggbb` (`#`
    optional) split by commas or spaces. The colours and the palette's name (a file's `Name:`, else its stem)."""
    from kiripix.ops.palette import PaletteSyntaxError, parse_gpl, parse_hex

    path = Path(text)
    path = path if path.is_absolute() else cwd / path
    fix = _without(again, "--target-palette")
    if path.is_file():
        shown = text
        try:
            body = path.read_text(encoding="utf-8-sig")
            found = parse_gpl(body) if body.lstrip().startswith("GIMP Palette") else parse_hex(body, path.stem)
        except (PaletteSyntaxError, UnicodeDecodeError) as error:
            raise fail("gen.palette_invalid", f"{shown} is not a palette: {error}",
                       owner_action=f"Fix {shown}: one #rrggbb a line, or a GIMP .gpl palette.") from None
        colours = [f"#{e.r:02x}{e.g:02x}{e.b:02x}" for e in found.entries]
        return list(dict.fromkeys(colours)), found.name or path.stem
    parts = [p for p in re.split(r"[,\s]+", text.strip()) if p]
    colours = []
    for part in parts:
        if re.fullmatch(r"#?[0-9a-fA-F]{6}", part) is None:
            raise fail("gen.palette_invalid", f"--target-palette {text}: '{part}' is neither a colour #rrggbb nor a file "
                       "that exists", fix=f'{fix} --target-palette "#081820,#346856,#88c070,#e0f8d0"')
        colours.append("#" + part.lstrip("#").lower())
    return list(dict.fromkeys(colours)), None


def _plain_choices(project: Project, provider: Provider, options: PlainOptions, cwd: Path,
                   again: str) -> tuple[str, str, str, list[str], str | None]:
    """The model, quality and size (as `_choice`), with `gen --model` and `--size` over the Owner's settings, and the target
    palette's colours and name, each refused here when the Provider can't take it (ticket 0411)."""
    model, quality, size_choice = _choice(project, provider)
    if options.model:
        if provider.models and options.model not in provider.models:
            raise fail("provider.model_unknown", f"the {provider.id} Provider has no model '{options.model}': "
                       f"{', '.join(provider.models)}", fix=f"{_without(again, '--model')} --model {provider.models[0]}")
        model = options.model
    if options.size:
        if re.fullmatch(r"[1-9][0-9]*x[1-9][0-9]*", options.size) is None:
            raise fail("input.invalid", f"--size {options.size} is not WIDTHxHEIGHT", fix=f"{_without(again, '--size')} "
                       "--size 256x256")
        size_choice = options.size
    if size_choice:
        refusal = provider.size_refusal(model, _parse_size(size_choice))
        if refusal:
            fitted = provider.fit_size(model, _parse_size(size_choice))
            raise fail("provider.size_unsupported", refusal,
                       fix=f"{_without(again, '--size')} --size {_size_text(fitted)}")
    if options.keep_background and not provider.removes_background:
        raise fail("gen.keep_background_unsupported", f"the {provider.id} Provider removes no background, so there is none "
                   "to keep", fix=_without(again, "--keep-background"))
    if options.transparent and not provider.takes_transparent:
        raise fail("gen.transparent_unsupported", f"the {provider.id} Provider paints no transparent background",
                   fix=_without(again, "--transparent"))
    if options.seed is not None and not provider.takes_seed:
        raise fail("gen.seed_unsupported", f"the {provider.id} Provider takes no seed", fix=_without(again, "--seed"))
    colours: list[str] = []
    name: str | None = None
    if options.palette is not None or options.max_colours is not None:
        if not provider.takes_palette:
            raise fail("gen.palette_unsupported", f"the {provider.id} Provider takes no target palette",
                       fix=_without(again, "--target-palette", "--max-colours"))
        if options.palette is not None:
            colours, name = read_palette(cwd, options.palette, again)
        refusal = provider.palette_refusal(model, colours, options.max_colours)
        if refusal:
            raise fail("gen.palette_invalid", refusal, fix=_without(again, "--target-palette", "--max-colours"))
    return model, quality, size_choice, colours, name


def plan(project: Project, asset: Asset, *, count: int, provider_name: str | None, prompt: str | None,
         look: str | None, state: str | None, emotion: str | None, side: str | None, references: list[Path],
         again: str, options: PlainOptions | None = None, cwd: Path | None = None) -> PendingCall:
    """The call `gen` would send, checked against every limit. Writes nothing, except the `extend` canvas it sends."""
    if asset.kind not in GEN_KINDS:
        raise fail("gen.kind_unsupported", f"gen paints a room, a Prop, a portrait or a sprite; {asset.id} is a {asset.kind}",
                   owner_action=f"Make the {asset.kind}'s image elsewhere and bring it in with kiripix import.")
    chosen = [n for n, v in (("--look", look), ("--state", state), ("--emotion", emotion), ("--side", side)) if v]
    if len(chosen) > 1:
        raise fail("gen.one_target", f"{' and '.join(chosen)} are two things to paint: use one", fix=f"kiripix gen {asset.id}")
    provider = provider_for(project, provider_name, again)
    if chosen and not provider.edits:  # it would paint a new, unrelated image and bill it
        others = [p for p, v in all_providers().items() if v.edits]
        raise fail("gen.provider_cannot_edit", f"{provider.id} can't edit an image or extend a canvas ({chosen[0]})",
                   fix=f"{re.sub(r' --provider \S+', '', again)} --provider {others[0]}" if others else None,
                   owner_action=None if others else "No Provider here edits images.")
    options = options or PlainOptions()
    model, quality, size_choice, palette, palette_name = _plain_choices(project, provider, options, cwd or project.root,
                                                                        again)
    check_style_strength(provider, model, options.style_strength, bool(references), "--reference", again)
    _check_init_options(provider, model, options, bool(references), bool(chosen), again)
    key_for(project, provider)
    graph = AssetGraph(project, asset, HashCache(project.state_dir))
    inputs: list[CallInput] = []
    target: Target
    sides: list[str] | None = None
    planned: extend.PlannedCanvas | None = None
    if side:
        if asset.kind != "room":
            raise fail("gen.side_needs_room", f"--side extends a room; {asset.id} is a {asset.kind}",
                       fix=f"kiripix gen {asset.id} --prompt \"<what to paint>\"")
        target = "extend"
        sides = extend.parse_sides(asset, side, f"kiripix gen {asset.id} --side east")
        canvas = project.settings.extend.canvas
        planned = extend.plan_canvas(project, asset, sides, canvas, None, 0, f"kiripix gen {asset.id}")
        canvas_png = png_bytes(planned.image)
        inputs.append(CallInput(path=project.relative(extend.folder(asset) / extend.CANVAS_PNG),
                                sha256=hash_bytes(canvas_png), role="canvas"))
        text = _extend_prompt(project, graph, sides, prompt)
        wanted = canvas
    elif look or state or emotion:
        if look:
            if asset.kind != "room":
                raise fail("gen.look_needs_room", f"--look is for a room; {asset.id} is a {asset.kind}",
                           fix=f"kiripix gen {asset.id} --prompt \"<what to paint>\"")
            sources.check_look_id(asset, look)
            target, what = "look", {"look": look}
        elif state:
            sources.declared_state(graph, state, "gen")
            target, what = "state", {"state": state}
        else:
            emotions.declared_emotion(graph, str(emotion), "gen")
            target, what = "emotion", {"emotion": str(emotion)}
        edited = _picked_path(graph, f"the {target}", again)
        inputs.append(_input(project, edited, "edited"))
        text = _edit_prompt(project, asset, prompt, what, again)
        wanted = _image_size(edited, project.relative(edited))
    else:
        target = "source"
        if prompt:
            text = prompt
        elif asset.kind == "room":
            text = _room_prompt(graph)
        else:
            raise fail("gen.prompt_needed", f"a {asset.kind} has no prompt template: give the words for the image",
                       fix=f'{again} --prompt "<what to paint>"')
        if asset.kind == "room":
            brief = graph.params(graph.spec("brief"))
            wanted = (int(str(brief.get("canvas_width", 1376))), int(str(brief.get("canvas_height", 768))))
        else:
            wanted = DEFAULT_SQUARE
    if options.init is not None:
        inputs.append(_input(project, options.init, "init"))
        size = _init_size(project, provider, model, options.init, options.size, again)
    else:
        size = provider.fit_size(model, _parse_size(size_choice) if size_choice else wanted)
    inputs += [_input(project, reference, "reference") for reference in references]
    if provider.removes_background and not options.keep_background:
        refusal = provider.background_refusal(model, size)
        if refusal:
            raise fail("provider.background_unsupported", f"{refusal}: plan it with --keep-background (and key the colour "
                       "out, such as with `fit` chroma), or at a smaller size", fix=f"{again} --keep-background")
    estimate = round(provider.estimate_usd(model, size, quality, count, len(inputs), len(text)), ledger.CENTS)
    generations = provider.estimate_generations(model, size, quality, count, len(inputs), len(text))
    left = check_limits(project, provider, count, len(inputs), estimate, again, generations)
    fill = mask_sha256 = None
    if planned is not None and sides is not None:  # the canvas is written only once the call passed every limit
        extend.store_canvas(project, asset, sides, canvas, planned)
        fill = _hex(planned.fill)
        mask_sha256 = hash_bytes(png_bytes(edit_mask(planned.image, planned.fill, size)))
    fidelity = _fidelity(project, provider, model, target) if inputs and inputs[0].role in ("edited", "canvas") else None
    return PendingCall(
        id=journal.new_ulid(), time=ledger.now().isoformat(timespec="seconds"), asset=asset.id, target=target,
        look=look, state=state, emotion=emotion, sides=sides, provider=provider.id, model=model, size=_size_text(size),
        quality=quality, count=count, prompt=text, inputs=inputs, estimated_usd=estimate, fill=fill,
        mask_sha256=mask_sha256, input_fidelity=fidelity, again=again, seed=options.seed, palette=palette,
        palette_name=palette_name, max_colours=options.max_colours, keep_background=options.keep_background,
        transparent=options.transparent,
        style_strength=options.style_strength, init_strength=options.init_strength, text_guidance=options.text_guidance,
        **plan_fields(project, provider, left, generations))


def _check_init_options(provider: Provider, model: str, options: PlainOptions, referenced: bool, editing: bool,
                        again: str) -> None:
    """Refuse `--init`, `--init-strength`, `--text-guidance` and `--reference` where the model can't take them (ticket 0415)."""
    plain = _without(again, "--init", "--init-strength")
    if options.init is not None or options.init_strength is not None:
        if not provider.takes_init(model):
            takes = [m for m in provider.models if provider.takes_init(m)]
            raise fail("gen.init_unsupported", f"{provider.id}'s {model} starts from no init image (--init)"
                       + (f"; {', '.join(takes)} does" if takes else ""),
                       fix=f"{_without(again, '--model')} --model {takes[0]}" if takes and options.init is not None else plain)
        if editing:
            raise fail("gen.init_unsupported", "--init starts a Source from an image; it isn't for --look, --state, "
                       "--emotion or --side", fix=plain)
        if options.init is None:
            raise fail("gen.init_unsupported", f"--init-strength {options.init_strength} says how much of an init image is "
                       "kept, and the call sends none (--init)", fix=_without(again, "--init-strength"))
        strengths = provider.init_strengths(model)
        if options.init_strength is not None and strengths is not None and not (
                strengths[0] <= options.init_strength <= strengths[1]):
            raise fail("gen.init_unsupported", f"--init-strength {options.init_strength}: {model} takes {strengths[0]} to "
                       f"{strengths[1]} (how much of the init image is kept: ~500 barely moves it, ~300 subtle, ~150 a real "
                       "edit, ~50 the composition only)", fix=f"{_without(again, '--init-strength')} --init-strength 150")
    if options.text_guidance is not None:
        guidances = provider.text_guidances(model)
        if guidances is None:
            raise fail("gen.text_guidance_unsupported", f"{provider.id}'s {model} takes no text guidance",
                       fix=_without(again, "--text-guidance"))
        if not guidances[0] <= options.text_guidance <= guidances[1]:
            raise fail("gen.text_guidance_unsupported", f"--text-guidance {options.text_guidance:g}: {model} takes "
                       f"{guidances[0]:g} to {guidances[1]:g}", fix=f"{_without(again, '--text-guidance')} --text-guidance 8")
    if referenced and not provider.takes_references(model):
        raise fail("gen.reference_unsupported", f"{provider.id}'s {model} takes no style or concept image (--reference)"
                   + ("; --init is the image it starts from" if provider.takes_init(model) else ""),
                   fix=_without(again, "--reference"))


def _init_size(project: Project, provider: Provider, model: str, init: Path, size: str | None, again: str) -> tuple[int, int]:
    """The canvas of a call with an init image: `--size` when given, else the init image's own size; the init image must be
    exactly the canvas (`provider.reference_size`), since padding or scaling it would change the picture being edited."""
    shown = project.relative(init)
    if not init.is_file():
        raise fail("gen.input_not_found", f"no image at {shown}", owner_action=f"Check the path {shown}.")
    own = _image_size(init, shown)
    own_refusal = provider.size_refusal(model, own)
    if size is None:
        if own_refusal:
            raise fail("provider.reference_size", f"the init image {shown} is {_size_text(own)} px and the canvas is taken "
                       f"from it, but {own_refusal}",
                       owner_action=f"Crop {shown} to a size {model} takes; Kiripix never pads or scales an init image, "
                                    "which would change the picture being edited.")
        return own
    wanted = _parse_size(size)
    if wanted != own:
        message = (f"the init image {shown} is {_size_text(own)} px and the canvas (--size) {_size_text(wanted)}: {model}'s "
                   "init image must be exactly the canvas size, and Kiripix never pads or scales it")
        if own_refusal is None:
            raise fail("provider.reference_size", message, fix=_without(again, "--size"))
        raise fail("provider.reference_size", f"{message}; and {own_refusal}",
                   owner_action=f"Crop {shown} to the canvas size, {_size_text(wanted)}.")
    return wanted


# pending calls


def calls_dir(project: Project) -> Path:
    return project.state_dir / CALLS_DIR


def write_pending(project: Project, call: PendingCall) -> Path:
    path = calls_dir(project) / f"{call.id}.json"
    atomic.write_json(path, call.model_dump(mode="json"))
    return path


def _pending_path(project: Project, call_id: str) -> Path:
    if re.fullmatch(r"[0-9A-Z]{26}", call_id) is None:
        raise fail("provider.call_unknown", f"'{call_id}' is not a pending call's ID", fix="kiripix approve --list")
    return calls_dir(project) / f"{call_id}.json"


def _existing(project: Project, call_id: str) -> Path:
    path = _pending_path(project, call_id)
    if not path.is_file():
        raise fail("provider.call_unknown", f"no pending call {call_id}: it was sent, rejected, or never written",
                   fix="kiripix approve --list")
    return path


def read_pending(project: Project, call_id: str) -> PendingCall:
    path = _existing(project, call_id)
    invalid = f".kiripix/{CALLS_DIR}/{call_id}.json"
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(document, dict):
            raise ValueError("it is not an object")
        if document.get("schema_version") in (1, 2, 3, 4, 5, 6):  # 1: a plain image call (no operation, no jobs); 2: no
            document = {**document, "schema_version": CALL_SCHEMA_VERSION}  # generations, seed or palette; 3: no
            # keep_background; 4: no style_strength; 5: no init input, init_strength or text_guidance; 6: no transparent
        call = PendingCall.model_validate(document)
    except ValidationError as error:
        raise fail("provider.call_invalid", f"{invalid} is not valid: {error.errors()[0]['msg']}",
                   fix=f"kiripix reject {call_id}") from None
    except ValueError as error:
        raise fail("provider.call_invalid", f"{invalid} is not valid: {error}", fix=f"kiripix reject {call_id}") from None
    if call.schema_version != CALL_SCHEMA_VERSION:
        raise fail("provider.call_invalid", f"{invalid} has schema_version {call.schema_version}; "
                   f"this Kiripix reads {CALL_SCHEMA_VERSION}", fix=f"kiripix reject {call_id}")
    return call


def list_pending(project: Project) -> list[PendingCall]:
    folder = calls_dir(project)
    if not folder.is_dir():
        return []
    return [read_pending(project, p.stem) for p in sorted(folder.glob("*.json"))]


def remove_pending(project: Project, call_id: str) -> None:
    changes.remove(_existing(project, call_id))


def recheck(project: Project, call: PendingCall) -> PendingCall:
    """A pending call's limits again, with the ledger as it is now (the month may have moved, other calls sent)."""
    provider = provider_for(project, call.provider, call.again)
    key_for(project, provider)
    if call.operation is not None:  # an operation's images are its jobs', not a call's reference images
        left = check_limits(project, provider, 1, 0, call.estimated_usd, call.again, call.estimated_generations)
    else:
        left = check_limits(project, provider, call.count, len(call.inputs), call.estimated_usd, call.again,
                            call.estimated_generations)
    return call.model_copy(update=plan_fields(project, provider, left, call.estimated_generations))


# sending


def _read_inputs(project: Project, call: PendingCall) -> list[InputImage]:
    """The input images, refused whole if any changed since the call was planned (`provider.call_stale`)."""
    images = []
    for number, item in enumerate(call.inputs, 1):
        path = _resolve(project, item.path)
        try:
            data = path.read_bytes()
        except (FileNotFoundError, IsADirectoryError, PermissionError):
            data = b""
        if not data or hash_bytes(data) != item.sha256:
            raise fail("provider.call_stale", f"{item.path} changed since call {call.id} was planned, so it would paint "
                       "on an image that isn't there any more", fix=call.again)
        png, _ = read_as_png(path, item.path)
        images.append(InputImage(name=f"input{number}.png", png=png))
    return images


def _history(asset: Asset, call: PendingCall, outcome: str, **extra: Any) -> None:
    stage = {"look": "looks", "extend": "extend", "character": "frames", "sprite_state": "frames",
             "motion": "frames"}.get(call.target, "source")
    entry: dict[str, Any] = {
        "time": ledger.now().isoformat(timespec="seconds"), "stage": stage, "provider": call.provider,
        "provider_model": call.model, "size": call.size, "quality": call.quality, "count": call.count, "call": call.id,
        "prompt": call.prompt, "inputs": [i.model_dump(mode="json") for i in call.inputs], "mask": call.mask_sha256,
        "input_fidelity": call.input_fidelity, "outcome": outcome}
    for name in ("look", "state", "emotion", "sides"):
        if getattr(call, name) is not None:
            entry[name] = getattr(call, name)
    if call.transparent:
        entry["transparent"] = True
    if call.operation is not None:
        entry["operation"] = call.operation
        entry["params"] = call.params
        entry["jobs"] = [job.endpoint for job in call.jobs]
        if "character_id" in call.params:
            entry["character_id"] = call.params["character_id"]
    atomic.append_jsonl(asset.dir / HISTORY_FILE, {**entry, **extra})


def _ledger(project: Project, call: PendingCall, provider: Provider, usd: float | None, images: int,
            outcome: Literal["done", "failed", "cancelled"], usage: dict[str, int] | None = None,
            generations: float | None = None) -> tuple[float, bool]:
    estimated = usd is None
    cost = round(call.estimated_usd if usd is None else usd, ledger.CENTS)
    if estimated and generations is None and call.on_plan():  # a cancelled plan call counts its estimate in generations
        generations = call.estimated_generations
    ledger.append(project, ledger.LedgerLine(
        time=ledger.now().isoformat(timespec="seconds"), call=call.id, asset=call.asset, provider=call.provider,
        model=call.model, size=call.size, quality=call.quality, count=call.count, images=images, usd=cost,
        estimated=estimated, prices_date=provider.prices_date, mask=call.mask_sha256,
        input_fidelity=call.input_fidelity, usage=usage or {}, generations=generations, outcome=outcome))
    return cost, estimated


def _store(project: Project, asset: Asset, call: PendingCall, provider: Provider, png: bytes, number: int,
           ) -> tuple[str, Path]:
    """One image stored as `import` stores it (named `gen-<call>-<n>.png` in `imported.jsonl`), or as an extend
    candidate."""
    temporary = project.state_dir / "gen" / f"gen-{call.id}-{number}.png"
    atomic.write_bytes(temporary, png)
    try:
        shown = temporary.name
        if call.target == "extend":
            data, _ = read_as_png(temporary, shown)
            name = hash_bytes(data)[:extend.HASH_LENGTH]
            folder = extend.folder(asset) / extend.CANDIDATES
            atomic.write_bytes(folder / f"{name}.png", data)
            record = extend.CandidateRecord(call=call.id, provider=provider.id, model=call.model, sides=call.sides or [],
                                     rerenders_kept_strip=provider.rerenders_kept_strip)
            atomic.write_json(folder / f"{name}.json", record.model_dump(mode="json"))
            return name, folder / f"{name}.png"
        if call.target == "look":
            name, path, _ = sources.import_look(project, asset, temporary, shown, "variant", str(call.look))
        elif call.target == "state":
            _, name, path, _ = sources.import_state(project, asset, temporary, shown, "variant", str(call.state))
        elif call.target == "emotion":
            _, name, path, _ = emotions.import_emotion(project, asset, temporary, shown, "variant", str(call.emotion))
        elif sources.takes_sheets(asset):  # a sprite's image candidate (0390): `pick` makes it a sheet
            name, path, _ = sources.import_generated_variant(asset, temporary, shown, provider.id, call.id)
        else:
            name, path, _ = sources.import_file(asset, temporary, shown, "variant")
        return name, path
    finally:
        temporary.unlink(missing_ok=True)


def send(project: Project, call: PendingCall) -> Sent:
    """Send the call, record what it cost, store its images. Nothing is recorded for a call cancelled or refused before
    the Provider was called; one cancelled during the Provider's call is recorded at its estimate (it may have been sent
    and billed), and one the Provider refused only when it says it billed it. The caller holds `PROVIDER_LOCK`, so the
    limits checked just before and the ledger line written here can't interleave with another call's."""
    asset = load_asset(project, call.asset)
    provider = provider_for(project, call.provider, call.again)
    key = key_for(project, provider)
    if call.operation is not None:
        from kiripix.core import gen_sprite

        return gen_sprite.send(project, asset, call, provider, key)
    images = _read_inputs(project, call)
    sent = _parse_size(call.size)
    edited: tuple[int, int] | None = None
    mask: bytes | None = None
    init: InputImage | None = None
    if call.inputs and call.inputs[0].role == "init":  # sent as it is: planned at exactly the canvas
        init = images.pop(0)
    elif call.inputs and call.inputs[0].role in ("edited", "canvas"):  # the edited image goes at the size sent, the mask with it
        rgba = load_rgba(io.BytesIO(images[0].png), call.inputs[0].path)
        edited = (int(rgba.shape[1]), int(rgba.shape[0]))
        images[0] = InputImage(name=images[0].name, png=png_bytes(place_for_call(rgba, sent)))
        if call.fill is not None:
            mask = png_bytes(edit_mask(rgba, _colour(call.fill), sent))
            if hash_bytes(mask) != call.mask_sha256:
                raise fail("provider.call_stale", f"the mask for call {call.id} isn't the one planned", fix=call.again)
    request = ProviderRequest(prompt=call.prompt, model=call.model, size=sent, quality=call.quality, count=call.count,
                              images=tuple(images), mask=mask, input_fidelity=call.input_fidelity, seed=call.seed,
                              palette=tuple(call.palette), palette_name=call.palette_name, max_colours=call.max_colours,
                              keep_background=call.keep_background, style_strength=call.style_strength,
                              init_image=init, init_strength=call.init_strength, text_guidance=call.text_guidance,
                              transparent=call.transparent)
    cancel.check()
    try:
        result = provider.call(request, key, cancel.check, cancel.sleep)
    except (KeyboardInterrupt, cancel.Cancelled):
        cost, _ = _ledger(project, call, provider, None, 0, "cancelled")
        _history(asset, call, "cancelled", usd=cost, estimated=True)
        raise
    except ProviderError as error:
        message = str(error)
        if key:
            message = message.replace(key, "<key>")
        if error.billed_usd is not None:
            cost, _ = _ledger(project, call, provider, error.billed_usd, 0, "failed",
                              generations=error.billed_generations)
            _history(asset, call, "failed", usd=cost, estimated=False, message=message)
        else:
            _history(asset, call, "failed", message=message)
        raise fail("provider.call_failed", f"the {provider.id} call for {call.asset} failed: {message}",
                   owner_action=f"Read the message; when it is fixed, plan the call again: {call.again}",
                   exit_code=ExitCode.NEEDS_OWNER) from None
    cost, estimated = _ledger(project, call, provider, result.usd, len(result.images), "done", result.usage,
                              result.generations)
    month = ledger.spent_in_month(project, ledger.now().strftime("%Y-%m"))
    month_generations = month_plan_generations(project, call)
    names: list[str] = []
    files: list[str] = []
    empty: list[EmptyImage] = []
    below = project.settings.providers.empty_below
    for number, png in enumerate(result.images, 1):
        rgba = load_rgba(io.BytesIO(png), f"result {number}")
        if edited is not None:
            rgba = unplace(rgba, edited, sent)
            png = png_bytes(rgba)
        opaque = opaque_share(rgba)
        is_empty = opaque == 0 or opaque < below
        name, path = _store(project, asset, call, provider, png, number)
        if call.target != "extend":  # a piece isn't a Variant: `extend add` shows what it joins
            sources.record_generated(asset, path, f"gen-{call.id}-{number}.png", provider.id, call.id, opaque, is_empty)
        names.append(name)
        files.append(project.relative(path))
        if is_empty:
            empty.append(EmptyImage(name=name, file=project.relative(path), opaque=round(opaque, 6)))
    _history(asset, call, "done", usd=cost, estimated=estimated, usage=result.usage, variants=names,
             generations=result.generations, **({"empty": [e.name for e in empty]} if empty else {}))
    if call.target == "extend":
        candidates = [Candidate(piece=n, file=f, add=f"kiripix extend {asset.id} add {f}") for n, f in zip(names, files)]
        return Sent(call=call.id, usd=cost, estimated=estimated, usage=result.usage, month_spent_usd=month, variants=[],
                    files=files, candidates=candidates, empty=empty, generations=result.generations,
                    month_generations=month_generations)
    return Sent(call=call.id, usd=cost, estimated=estimated, usage=result.usage, month_spent_usd=month, variants=names,
                files=files, empty=empty, generations=result.generations, month_generations=month_generations)


def opaque_share(rgba: Any) -> float:
    """The share of an RGBA image's pixels with alpha > 0, 0 to 1 (ticket 0412)."""
    return float((rgba[..., 3] > 0).mean()) if rgba.size else 0.0


def empty_findings(call: PendingCall, sent: Sent) -> list[Finding]:
    """A warning for each image stored empty (ticket 0412), naming it and its opaque share, and for a Provider whose
    background removal was on, the likely cause and the call again with `--keep-background`."""
    found = all_providers().get(call.provider)
    removed = found is not None and found.removes_background and not call.keep_background
    findings = []
    for image in sent.empty:
        what = "piece" if call.target == "extend" else "Variant"
        message = (f"{call.asset}: {what} {image.name} came back empty, {image.opaque:.1%} of its pixels opaque; it is "
                   f"stored ({image.file})" + ("" if call.target == "extend" else ", marked empty, and `pick` refuses it"))
        if removed:
            message += "; background removal may have taken the subject; try again with --keep-background"
            remedy: dict[str, str] = {"fix": f"{_without(call.again, '--keep-background')} --keep-background"}
        else:
            remedy = {"owner_action": f"Look at {image.file}; plan the call again with other words: {call.again}"}
        findings.append(Finding(code="gen.variant_empty", severity="warning", message=message,
                                position=Position(asset=call.asset, file=image.file),
                                data={"variant": image.name, "opaque": image.opaque}, **remedy))
    return findings


def month_plan_generations(project: Project, call: PendingCall) -> float | None:
    """On PixelLab's plan: the month's generations used, this call included; else None."""
    if not call.on_plan():
        return None
    return ledger.plan_generations_in_month(project, ledger.now().strftime("%Y-%m"))


def month_text(call: PendingCall, sent: Sent) -> str:
    """`$1.20 of $10.00 spent this month`, or on PixelLab's plan `35 of 2000 generations used this month`."""
    if call.on_plan() and sent.month_generations is not None:
        return f"{sent.month_generations:g} of {call.generations_month:g} generations used this month"
    return f"${sent.month_spent_usd:.2f} of ${call.budget_usd_month:.2f} spent this month"


def sent_line(call: PendingCall, sent: Sent) -> str:
    """The line `gen` and `approve` show after the call: what it actually cost, its tokens, and the month so far."""
    if sent.jobs_sent:
        charged = f", {sent.generations:g} generations" if sent.generations is not None else ""
        return (f"gen: {call.asset}, call {call.id} cost ${sent.usd:.4f} ({sent.jobs_sent} job(s){charged}); "
                f"{month_text(call, sent)}")
    how = "estimated: no usage reported" if sent.estimated else "from the reported usage"
    shown = [f"{sent.usage[k]:,} {k.split('_')[0]}" for k in ("input_tokens", "output_tokens") if k in sent.usage]
    tokens = f"; tokens {', '.join(shown)}" if shown else ""
    if sent.generations is not None:
        tokens += f"; {sent.generations:g} generations"
    return (f"gen: {call.asset}, call {call.id} cost ${sent.usd:.4f} ({how}{tokens}); {month_text(call, sent)}")


def approval_finding(call: PendingCall) -> Finding:
    what = (f"{call.operation} ({len(call.jobs)} job(s)) from {call.provider} at {call.size}" if call.operation is not None
            else f"{call.count} image(s) from {call.provider} {call.model} at {call.size}"
            + (f", {call.quality}" if call.quality else ""))
    return Finding(code="provider.approval_needed",
                   message=f"call {call.id} for {call.asset} waits for the Owner: {what}, "
                           + (f"est. {call.estimated_generations or 0:g} generations" if call.on_plan()
                              else f"est. ${call.estimated_usd:.2f}"),
                   owner_action=f"kiripix approve {call.id}  (or kiripix reject {call.id})",
                   position=Position(asset=call.asset), data={"call": call.id})

