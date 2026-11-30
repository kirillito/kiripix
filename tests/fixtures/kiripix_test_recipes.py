"""The test Kinds `demo` and `sketch` (at the end), loaded through KIRIPIX_TEST_RECIPES. For the test harness only.

Its Stages are trivial and deterministic, so the stage graph can be tested before any image Recipe runs:
- copy: copies src/input.txt. Its Check reports `demo.bad_text` at x=1, y=2 when the text contains "bad".
- concat: joins copy's output, src/extra.txt and the palette's first line, with a separator parameter.
- hold: writes a partial file; while the Asset folder has a `hold` file, it marks `holding` and waits in chunks,
  checking the cancel token between them. Takes the GPU lock, so two Assets holding at once collide.
- fail: fails on purpose, with the message in src/fail.txt, when that file exists.
- choose: downstream of copy only. Takes the `mark` Decision and the `level` parameter (0 to 10), and writes both to
  out.json, so tests can see exactly what the run function was handed.

It also replaces SAM 2 with a fake Runner (at the end), so that no test ever downloads weights.
"""

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import numpy as np

import kiripix.runners
from kiripix.recipes import blender_launcher
from kiripix.recipes import render as render_recipe
from kiripix.recipes.blender_launcher import ScriptFailure, set_launcher
from kiripix.checks import Finding, Position
from kiripix.core.assets import Asset
from kiripix.core.project_checks import register_project_check
from kiripix.recipes import register_kind
from kiripix.recipes.hole import hole_params
from kiripix.runners import (
    DEPTH, INPAINTER, MATTER, SEGMENTER, CheckCancel, Device, EmbeddingRunner, Runner, RunnerError, WeightFile, register_runner,
)
from PIL import Image
from kiripix.recipes.base import (
    PLATE,
    DecisionSpec,
    KindSpec,
    NeedsInput,
    ParamSpec,
    RunnerCall,
    StageFailure,
    StageInputs,
    StageRun,
    StageSpec,
    chain,
    point_decision,
)


def _copy(run: StageRun) -> None:
    text = run.files["src/input.txt"].read_text(encoding="utf-8")
    (run.output_dir / "out.txt").write_text(text, encoding="utf-8")


def _check_reads(run: StageRun) -> list[str]:
    """What the copy Check reads outside its output and the Asset's folder, as the Check declares it (ticket 0367)."""
    return ["style-note.txt"]


def _check_copy(run: StageRun) -> list[Finding]:
    root = run.asset_dir.parents[2]
    (root / ".kiripix").mkdir(exist_ok=True)  # the Check counts its own calls, in a file the Check cache doesn't read
    with (root / ".kiripix" / "check-calls.txt").open("a", encoding="utf-8") as calls:
        calls.write(f"{run.asset_id}\n")
    note = run.asset_dir / "src" / "note.txt"  # a read outside the output, inside the Asset (ticket 0367)
    if note.is_file() and "loud" in note.read_text(encoding="utf-8"):
        return [Finding(code="demo.loud_note", severity="warning", message="the note is loud", position=Position(file="src/note.txt"),
                        fix=f"kiripix set {run.asset_id} concat sep=-")]
    style = root / "style-note.txt"  # a read outside the Asset, declared by `check_reads`
    if style.is_file() and "loud" in style.read_text(encoding="utf-8"):
        return [Finding(code="demo.loud_style", severity="warning", message="the style note is loud",
                        owner_action="Quieten style-note.txt.")]
    text = (run.output_dir / "out.txt").read_text(encoding="utf-8")
    if "owner" in text:  # a finding only the Owner can settle (ticket 0325)
        return [Finding(code="demo.owner_text", message="the text asks for the Owner", position=Position(file="out.txt"),
                        owner_action="Decide what the text should say.")]
    if "bad" not in text:
        return []
    return [Finding(code="demo.bad_text", message="the text says bad", position=Position(file="out.txt", x=1, y=2),
                    fix=f"kiripix set {run.asset_id} concat sep=-")]


@register_project_check
def _check_demo_count(project: object, assets: list[Asset]) -> list[Finding]:
    """The test Project check: at most one demo Asset."""
    demos = [a.id for a in assets if a.kind == "demo"]
    if len(demos) < 2:
        return []
    return [Finding(code="demo.too_many", message=f"{len(demos)} demo Assets: {', '.join(demos)}",
                    owner_action="Remove all but one demo Asset.")]


@register_project_check
def _check_demo_mirror(project: object, assets: list[Asset]) -> list[Finding]:
    """The test Project check that names Assets (ticket 0325): one finding for each demo Asset with a src/mirror.txt."""
    return [Finding(code="demo.mirrored", severity="warning", message=f"{a.id} has a mirror file",
                    position=Position(asset=a.id), owner_action="Look at the mirror.")
            for a in assets if a.kind == "demo" and (a.dir / "src" / "mirror.txt").is_file()]


def _concat(run: StageRun) -> None:
    upstream = (run.upstream["copy"] / "out.txt").read_text(encoding="utf-8")
    extra = run.files["src/extra.txt"].read_text(encoding="utf-8")
    palette_line = run.settings["palette"].read_text(encoding="utf-8").splitlines()[0]
    separator = str(run.params["sep"])
    (run.output_dir / "out.txt").write_text(separator.join([upstream, extra, palette_line]), encoding="utf-8")


def _hold(run: StageRun) -> None:
    (run.output_dir / "partial.txt").write_text("half", encoding="utf-8")
    # `previous`: record what it held (the old out.txt, "none" when None); a `poke-previous` file makes it write there.
    old = run.previous
    saw = "none" if old is None else (old / "out.txt").read_text(encoding="utf-8")
    (run.asset_dir / "saw-previous.txt").write_text(saw, encoding="utf-8")
    if old is not None and (run.asset_dir / "poke-previous").exists():
        (old / "poked.txt").write_text("x", encoding="utf-8")
    hold = run.asset_dir / "hold"
    if hold.exists():
        (run.asset_dir / "holding").write_text("", encoding="utf-8")
        while hold.exists():
            run.check_cancel()
            time.sleep(0.05)  # stands in for one chunk of work
        (run.asset_dir / "holding").unlink()
    run.progress(1, 1, "held")
    (run.output_dir / "out.txt").write_text("held", encoding="utf-8")


def _fail(run: StageRun) -> None:
    reason = run.files.get("src/fail.txt")
    if reason is not None:
        raise StageFailure(reason.read_text(encoding="utf-8"))
    (run.output_dir / "out.txt").write_text("ok", encoding="utf-8")


def _choose(run: StageRun) -> None:
    current = [{"decision": d.name, "data": d.data} for d in run.decisions]
    document = {"level": run.params["level"], "decisions": current}
    (run.output_dir / "out.json").write_text(json.dumps(document), encoding="utf-8")


MARK = DecisionSpec(
    name="mark",
    description="Mark a place by name, with a count.",
    entry_schema={
        "type": "object",
        "properties": {"label": {"type": "string"}, "count": {"type": "integer", "minimum": 0}},
        "required": ["label"],
        "additionalProperties": False,
    },
)

register_kind(
    KindSpec(
        name="demo",
        description="A test Kind with trivial Stages.",
        stages=chain(
            StageSpec(name="copy", description="Copy the input.", inputs=StageInputs(files=["src/input.txt"]),
                      version=int(os.environ.get("KIRIPIX_TEST_COPY_VERSION", "1")),
                      run=_copy, check=_check_copy, check_reads=_check_reads),
            StageSpec(
                name="concat",
                description="Join the copy, the extra file and the palette's first line.",
                version=int(os.environ.get("KIRIPIX_TEST_CONCAT_VERSION", "1")),  # a test bumps it (ticket 0278)
                inputs=StageInputs(files=["src/extra.txt"], settings=["palette"]),
                params=(ParamSpec(name="sep", type="str", description="Separator.", default="+"),),
                run=_concat,
            ),
            StageSpec(name="hold", description="Wait while a hold file exists.", gpu=True, run=_hold),
            StageSpec(name="fail", description="Fail when src/fail.txt exists.",
                      inputs=StageInputs(files=["src/fail.txt"]), run=_fail),
            StageSpec(
                name="choose",
                description="Write the current Decisions and the level to the output.",
                inputs=StageInputs(upstream=["copy"]),
                params=(ParamSpec(name="level", type="int", description="A level.", default=1, minimum=0,
                                  maximum=10),),
                decisions=(MARK,),
                run=_choose,
            ),
        ),
    )
)


# The test Kind `sketch`: two image Stages, for Overrides and replay onto changed input.
# - draw: copies src/input.png; its image is draw.png.
# - trace: takes `click` Decisions on draw's image (with any Overrides of draw applied), copies the image it was
#   handed to trace.png and writes its current Decisions to out.json.


def _draw(run: StageRun) -> None:
    shutil.copyfile(run.files["src/input.png"], run.output_dir / "draw.png")


def _trace(run: StageRun) -> None:
    shutil.copyfile(run.upstream["draw"] / "draw.png", run.output_dir / "trace.png")
    current = [{"decision": d.name, "data": d.data} for d in run.decisions]
    (run.output_dir / "out.json").write_text(json.dumps({"decisions": current}), encoding="utf-8")


register_kind(
    KindSpec(
        name="sketch",
        description="A test Kind with two image Stages.",
        stages=chain(
            StageSpec(name="draw", description="Copy the input image.", inputs=StageInputs(files=["src/input.png"]),
                      image="draw.png", run=_draw),
            StageSpec(name="trace", description="Copy the image it is handed and write its Decisions.",
                      decisions=(point_decision("click", "A click on the image.", on_image=True),),
                      image="trace.png", run=_trace),
        ),
    )
)


# The test Kind `gated` (ticket 0325): one Stage that waits on a file only the Owner can add, src/ok.txt.


def _gate_needs(run: StageRun) -> NeedsInput | None:
    if "src/ok.txt" in run.files:
        return None
    return NeedsInput("src/ok.txt is missing", owner_action="Put the Owner's go-ahead in src/ok.txt.")


def _gate(run: StageRun) -> None:
    (run.output_dir / "out.txt").write_text("open", encoding="utf-8")


register_kind(
    KindSpec(
        name="gated",
        description="A test Kind with one Stage that waits on the Owner.",
        stages=chain(
            StageSpec(name="gate", description="Wait for the Owner's file.", inputs=StageInputs(files=["src/ok.txt"]),
                      needs_input=_gate_needs, run=_gate),
        ),
    )
)


# The test Kind `layered`: a `layers` Stage with the `after_overrides` hook (ticket 0038) and the `plate` Decision.
# - layers: copies src/input.png to plate.png (its image).
# - the hook, run after core paints the Overrides: writes hook.json with the pixel (0, 0) it sees in plate.png, and sets
#   the pixel (3, 3) to blue.
# - the Check: reports `layered.hooked`, with hook.json's corner in its message, when plate.png's pixel (3, 3) is blue.


def _layers(run: StageRun) -> None:
    shutil.copyfile(run.files["src/input.png"], run.output_dir / "plate.png")


def _hook_layers(run: StageRun) -> None:
    from PIL import Image

    with Image.open(run.output_dir / "plate.png") as opened:
        image = np.array(opened.convert("RGBA"))
    (run.output_dir / "hook.json").write_text(json.dumps({"corner": [int(v) for v in image[0, 0]]}), encoding="utf-8")
    image[3, 3] = (41, 173, 255, 255)
    Image.fromarray(image, "RGBA").save(run.output_dir / "plate.png")


def _check_layers(run: StageRun) -> list[Finding]:
    from PIL import Image

    with Image.open(run.output_dir / "plate.png") as opened:
        blue = tuple(opened.convert("RGBA").getpixel((3, 3))) == (41, 173, 255, 255)
    if not blue:
        return []
    corner = json.loads((run.output_dir / "hook.json").read_text(encoding="utf-8"))["corner"]
    return [Finding(code="layered.hooked", message=f"the hook saw {corner} at (0, 0)", position=Position(file="plate.png"),
                    fix="kiripix describe layered")]


register_kind(
    KindSpec(
        name="layered",
        description="A test Kind with a layers Stage: the hook after Overrides and the plate Decision.",
        stages=chain(
            StageSpec(name="layers", description="Copy the input image as the Plate.",
                      inputs=StageInputs(files=["src/input.png"]), decisions=(PLATE,), image="plate.png",
                      run=_layers, after_overrides=_hook_layers, check=_check_layers),
        ),
    )
)


# The test Kind `framed` (ticket 0176): the character's `palette`, `finish` and `sheet` on a frame list from a Stage named `fit`,
# as the sprite Recipe uses them, with no `clips` Stage. `fit` writes one stationary clip `idle`, direction `s`, three frames of
# 12 x 12 with an opaque 8 x 8 square, a fixed pivot (6, 10) and a normal pass of (200, 128, 200). src/frames.json says
# {"feet": {"idle/s/2": [x, y]}, "pivots": {"idle/s/2": [x, y]}} to move the feet or the pivot of a frame (the others have feet
# (6, 9), only when "feet" is there at all).


def _fit_frames(run: StageRun) -> None:
    from PIL import Image

    said = json.loads(run.files["src/frames.json"].read_text(encoding="utf-8"))
    frames = []
    for index in range(3):
        key = f"idle/s/{index:03d}"
        colour = np.zeros((12, 12, 4), dtype=np.uint8)
        colour[1:9, 2:10] = (40 + 60 * index, 120, 200 - 40 * index, 255)
        normal = np.zeros_like(colour)
        normal[1:9, 2:10] = (200, 128, 200, 255)
        files = {"color": f"color/idle/s/{index:03d}.png"}
        for name, image in (("color", colour), ("normal", normal)):
            target = run.output_dir / name / "idle" / "s" / f"{index:03d}.png"
            target.parent.mkdir(parents=True, exist_ok=True)
            Image.fromarray(image, "RGBA").save(target)
        files["normal"] = f"normal/idle/s/{index:03d}.png"
        entry: dict[str, Any] = {"index": index, "pivot": said.get("pivots", {}).get(f"idle/s/{index}", [6.0, 10.0]),
                                 "files": files}
        if "feet" in said:
            entry["feet"] = said["feet"].get(f"idle/s/{index}", [6.0, 9.0])
        frames.append(entry)
    document = {"schema_version": 1, "frame": {"width": 12, "height": 12}, "pivot": [6.0, 10.0], "directions": ["s"], "bands": 3,
                "materials": [], "clips": [{"name": "idle", "fps": 12, "loop": True, "stationary": True,
                                            "directions": {"s": frames}}]}
    (run.output_dir / "render.json").write_text(json.dumps(document), encoding="utf-8")


def _framed_stages() -> tuple[StageSpec, ...]:
    from kiripix.recipes.character import CHARACTER
    from kiripix.recipes.character_finish import finish_stage, normals_params
    from kiripix.recipes.character_palette import palette_stage
    from kiripix.recipes.character_sheet import sheet_stage
    from dataclasses import replace

    stages = {s.name: s for s in CHARACTER.stages}
    palette_run, palette_check = palette_stage("fit")
    finish_run, finish_check = finish_stage("fit")
    sheet_run, sheet_check = sheet_stage("finish")
    return chain(
        StageSpec(name="fit", description="Write a frame list.", inputs=StageInputs(files=["src/frames.json"]), run=_fit_frames),
        replace(stages["palette"], inputs=StageInputs(upstream=["fit"], settings=["palette", "character.ramps"]),
                run=palette_run, check=palette_check),
        replace(stages["finish"], inputs=StageInputs(upstream=["palette", "fit"], settings=["palette"]),
                params=stages["finish"].params + normals_params(), run=finish_run, check=finish_check),
        replace(stages["sheet"], inputs=StageInputs(upstream=["finish"]), run=sheet_run, check=sheet_check),
    )


register_kind(KindSpec(name="framed", description="A test Kind: the character's frame Stages on a frame list from `fit`.",
                       stages=_framed_stages()))


def _sheeted(run: StageRun) -> None:
    (run.output_dir / "out.txt").write_text(",".join(sorted(run.files)), encoding="utf-8")


register_kind(
    KindSpec(
        name="sheeted",
        description="A test Kind that takes sheets, as the sprite Kind does.",
        takes_sheets=True,
        stages=chain(
            StageSpec(name="frames", description="List the sheets.", inputs=StageInputs(files=["src/sheets/*"]),
                      run=_sheeted),
        ),
    )
)


# The fake Runners. Everything a test watches is in the folder the Command runs in:
# - runner-calls.jsonl: one line per call, with the device and the parameters;
# - runner-fails: while it exists, a call fails;
# - runner-out-of-memory: while it exists, a fake depth call at a `size` above 518 fails as the real one does with no VRAM;
# - hold-runner: while it exists, a call marks `runner-holding` and waits in chunks, checking the cancel token;
# - runner-embeds.jsonl, runner-decodes.jsonl: one line per run of a warm Runner's two halves;
# - hold-embed: while it exists, an `embed` marks `embed-holding` and waits in chunks, checking the cancel token;
# - runner-no-gpu: while it exists, a Runner not asked for the CPU says it left the GPU unused;
# - matter-cpu-differs: while it exists, the fake matter's result on the CPU differs from the GPU's by one alpha level;
# - fake-weights-v2: while it exists, the Runner's weights hash is another one, as if it had been upgraded;
# - runner-load-seconds, runner-call-seconds: while they exist, a load or a call takes that many seconds (the file's text).

_WEIGHTS = Path(__file__).parent / "fake_weights.bin"


def _take_time(name: str) -> None:
    """Stand in for a slow load or call: wait the seconds that the file `name` holds, if it exists."""
    path = Path(name)
    if path.exists():
        seconds = float(path.read_text("utf-8"))
        # Until every clock Kiripix might time it with has passed it: on Windows `time.monotonic` ticks about every
        # 16 ms, so a plain sleep can measure a little short.
        start, precise = time.monotonic(), time.perf_counter()
        while min(time.monotonic() - start, time.perf_counter() - precise) < seconds:
            time.sleep(0.005)


def _fake_weight(sha256: str) -> WeightFile:
    return WeightFile("fake_weights.bin", _WEIGHTS.as_uri(), sha256, _WEIGHTS.stat().st_size)


class FakeSegmenter(EmbeddingRunner):
    """Deterministic: the Mask is capped at `max_size` as SAM 2's is. In it, a positive click sets a square reaching an
    eighth of the longer side around it, and a negative click clears one half that size. A box is the Mask itself."""

    id = SEGMENTER
    description = "A fake SAM 2 for the tests."
    licence = "test"
    weights = (_fake_weight(hashlib.sha256(_WEIGHTS.read_bytes()).hexdigest()),)

    def __init__(self) -> None:
        self._device: Device | None = None

    @property
    def weights_hash(self) -> str:
        version = "v2" if Path("fake-weights-v2").exists() else "v1"
        return hashlib.sha256(f"{version} {super().weights_hash}".encode()).hexdigest()

    def load(self, directory: Path, device: Device) -> None:
        assert (directory / "fake_weights.bin").is_file()
        _take_time("runner-load-seconds")
        self._device = device

    @property
    def device_used(self) -> str:
        return "cpu" if self._device == "cpu" else "cuda"

    @property
    def gpu_unused(self) -> str | None:
        return "the fake GPU went unused" if self._device != "cpu" and Path("runner-no-gpu").exists() else None

    def call(self, image: np.ndarray, params: dict[str, Any], check_cancel: CheckCancel) -> np.ndarray:
        assert self._device is not None, "called while not loaded"
        _take_time("runner-call-seconds")
        with Path("runner-calls.jsonl").open("a", encoding="utf-8") as calls:
            calls.write(json.dumps({"device": self._device, "params": params}) + "\n")
        hold = Path("hold-runner")
        if hold.exists():
            Path("runner-holding").write_text("", encoding="utf-8")
            while hold.exists():
                check_cancel()
                time.sleep(0.05)  # stands in for a long inference
        if Path("runner-fails").exists():
            raise RunnerError("the fake Runner was told to fail")
        return self._mask(image.shape[:2], params)

    def embed(self, image: np.ndarray, check_cancel: CheckCancel) -> Any:
        assert self._device is not None, "called while not loaded"
        hold = Path("hold-embed")
        if hold.exists():
            Path("embed-holding").write_text("", encoding="utf-8")
            while hold.exists():
                check_cancel()
                time.sleep(0.05)  # stands in for a long encoder run
        with Path("runner-embeds.jsonl").open("a", encoding="utf-8") as calls:
            calls.write(json.dumps({"device": self._device}) + "\n")
        return "the fake embedding"

    def decode(self, embedding: Any, size: tuple[int, int], params: dict[str, Any],
               check_cancel: CheckCancel) -> np.ndarray:
        assert self._device is not None and embedding == "the fake embedding"
        _take_time("runner-call-seconds")
        with Path("runner-decodes.jsonl").open("a", encoding="utf-8") as calls:
            calls.write(json.dumps({"device": self._device, "params": params}) + "\n")
        if Path("runner-fails").exists():
            raise RunnerError("the fake Runner was told to fail")
        return self._mask(size, params)

    @staticmethod
    def _mask(size: tuple[int, int], params: dict[str, Any]) -> np.ndarray:
        height, width = size
        scale = min(1.0, int(params["max_size"]) / max(width, height))
        rows, columns = round(height * scale), round(width * scale)
        mask = np.zeros((rows, columns), dtype=np.bool_)
        reach = max(rows, columns) // 8
        if "box" in params:  # a box: the Mask is the box itself, its far edges excluded (they are Source pixel edges)
            x0, y0, x1, y1 = params["box"]
            mask[int(y0 * scale):int(y1 * scale), int(x0 * scale):int(x1 * scale)] = True
        for x, y, positive in params.get("points", []):
            cx, cy = int(x * scale), int(y * scale)
            size = reach if positive else reach // 2
            mask[max(cy - size, 0):cy + size + 1, max(cx - size, 0):cx + size + 1] = positive
        return mask

    def unload(self) -> None:
        self._device = None


class TamperedWeights(FakeSegmenter):
    """A Runner whose download doesn't match its declared hash."""

    id = "fake.tampered"
    weights = (_fake_weight("0" * 64),)


class FakeMatter(Runner):
    """Deterministic: the RGBA image back, capped at `max_size` on its longer side, with an alpha that ramps from 0 at
    the left column to 255 at the right one, so partial alpha reaches the result."""

    id = MATTER
    description = "A fake matting Runner for the tests."
    licence = "test"
    weights = (_fake_weight(hashlib.sha256(_WEIGHTS.read_bytes()).hexdigest()),)

    def __init__(self) -> None:
        self._device: Device | None = None

    def load(self, directory: Path, device: Device) -> None:
        assert (directory / "fake_weights.bin").is_file()
        _take_time("runner-load-seconds")
        self._device = device

    @property
    def device_used(self) -> str:
        return "cpu" if self._device == "cpu" else "cuda"

    def call(self, image: np.ndarray, params: dict[str, Any], check_cancel: CheckCancel) -> np.ndarray:
        assert self._device is not None, "called while not loaded"
        _take_time("runner-call-seconds")
        with Path("runner-calls.jsonl").open("a", encoding="utf-8") as calls:
            calls.write(json.dumps({"device": self._device, "params": params}) + "\n")
        # A call with a hole (the `fill` Kind) holds on its own file, so a test can stop between it and the call before.
        hold = Path("hold-hole" if "crop" in params else "hold-runner")
        if hold.exists():
            Path("runner-holding").write_text("", encoding="utf-8")
            while hold.exists():
                check_cancel()
                time.sleep(0.05)  # stands in for a long inference
        if Path("runner-fails").exists():
            raise RunnerError("the fake Runner was told to fail")
        height, width = image.shape[:2]
        scale = min(1.0, int(params["max_size"]) / max(width, height))
        size = (max(1, round(width * scale)), max(1, round(height * scale)))
        result = np.asarray(Image.fromarray(image, "RGBA").resize(size, Image.Resampling.NEAREST)).copy()
        result[..., 3] = np.round(np.linspace(0, 255, size[0]))[None, :].astype(np.uint8)
        if self._device == "cpu" and Path("matter-cpu-differs").exists():
            result[0, 1, 3] += 1  # as BiRefNet's alpha on the CPU differs by one level in a few pixels from the GPU's
        return result

    def unload(self) -> None:
        self._device = None


# The test Kind `matte`: one Stage whose only input is a Runner call on src/input.png, to the MATTER role.
_MATTE_PARAMS = {"max_size": 1536}


def _matte_calls(run: StageRun) -> list[RunnerCall]:
    return [RunnerCall(runner=MATTER, image=run.files["src/input.png"], params=dict(_MATTE_PARAMS), decisions=[])]


def _cutout(run: StageRun) -> None:
    [call] = _matte_calls(run)
    shutil.copyfile(run.pinned(call), run.output_dir / "cutout.png")


register_kind(
    KindSpec(
        name="matte",
        description="A test Kind with one matting Runner call.",
        stages=chain(
            StageSpec(name="cutout", description="The input with the matter's alpha.",
                      inputs=StageInputs(files=["src/input.png"]), image="cutout.png", run=_cutout,
                      runner_calls=_matte_calls),
        ),
    )
)

# The test Kind `fill` (ticket 0039): two chained Runner calls on src/input.png. The first, to the SEGMENTER role, finds a
# hole; the second, to the MATTER role, is made with that hole in its params (a crop and runs), so it isn't listed until the
# first is pinned. Each wraps its Decisions ([{"find": []}], [{"fill": []}]) so core can tell "not run yet" from "input
# changed". Its output is the second call's result and the hole it was made with.


def _fill_calls(run: StageRun) -> list[RunnerCall]:
    image = run.files["src/input.png"]
    find = RunnerCall(runner=SEGMENTER, image=image, params={"max_size": 1536, "points": [[2.0, 2.0, True]]},
                      decisions=[{"find": []}])
    found = run.pinned(find)
    if not found.is_file():
        return [find]
    with Image.open(found) as opened:
        hole = hole_params(np.array(opened.convert("1")), margin=1)
    return [find, RunnerCall(runner=MATTER, image=image, params={"max_size": 1536, **hole}, decisions=[{"fill": []}])]


def _fill(run: StageRun) -> None:
    _, fill = _fill_calls(run)
    shutil.copyfile(run.pinned(fill), run.output_dir / "filled.png")
    (run.output_dir / "hole.json").write_text(json.dumps(fill.params), encoding="utf-8")


register_kind(
    KindSpec(
        name="fill",
        description="A test Kind with two chained Runner calls: the second's hole is the first's pinned result.",
        stages=chain(
            StageSpec(name="filled", description="The second call's result.", inputs=StageInputs(files=["src/input.png"]),
                      run=_fill, runner_calls=_fill_calls),
        ),
    )
)

# The test Kind `counted` (ticket 0372): one Stage with a Decision and a Runner call list that counts its own calls in
# `.kiripix/calls-asked.txt`, which no cache reads. Its `version` comes from KIRIPIX_TEST_SHOT_VERSION.


def _counted_calls(run: StageRun) -> list[RunnerCall]:
    root = run.asset_dir.parents[2]
    (root / ".kiripix").mkdir(exist_ok=True)
    with (root / ".kiripix" / "calls-asked.txt").open("a", encoding="utf-8") as asked:
        asked.write(f"{run.asset_id}\n")
    return [RunnerCall(runner=MATTER, image=run.files["src/input.png"], params=dict(_MATTE_PARAMS), decisions=[])]


def _shot(run: StageRun) -> None:
    (run.output_dir / "out.txt").write_text("shot", encoding="utf-8")


register_kind(
    KindSpec(
        name="counted",
        description="A test Kind whose Runner call list counts how often it is worked out.",
        stages=chain(
            StageSpec(name="shot", description="Write a note.", inputs=StageInputs(files=["src/input.png"]), decisions=(MARK,),
                      version=int(os.environ.get("KIRIPIX_TEST_SHOT_VERSION", "1")), run=_shot, runner_calls=_counted_calls),
        ),
    )
)


class FakeInpainter(Runner):
    """Deterministic, as the INPAINTER contract says: the crop of the image, with the hole's pixels set to the mean colour
    of the others (opaque). A subclass with another ID stands in for a swapped Runner."""

    id = INPAINTER
    description = "A fake inpainting Runner for the tests."
    licence = "test"
    can_stay_warm = True  # as the real one is: `serve` keeps it loaded
    weights = (_fake_weight(hashlib.sha256(_WEIGHTS.read_bytes()).hexdigest()),)

    def __init__(self) -> None:
        self._device: Device | None = None

    def load(self, directory: Path, device: Device) -> None:
        assert (directory / "fake_weights.bin").is_file()
        _take_time("runner-load-seconds")
        self._device = device

    def call(self, image: np.ndarray, params: dict[str, Any], check_cancel: CheckCancel) -> np.ndarray:
        assert self._device is not None, "called while not loaded"
        _take_time("runner-call-seconds")
        with Path("runner-calls.jsonl").open("a", encoding="utf-8") as calls:
            calls.write(json.dumps({"runner": self.id, "device": self._device, "params": params}) + "\n")
        hold = Path("hold-runner")
        if hold.exists():
            Path("runner-holding").write_text("", encoding="utf-8")
            while hold.exists():
                check_cancel()
                time.sleep(0.05)  # stands in for a long inference
        if Path("runner-fails").exists():
            raise RunnerError("the fake Runner was told to fail")
        top, left, bottom, right = params["crop"]
        result = image[top:bottom, left:right].copy()
        hole = np.zeros(result.shape[:2], dtype=np.bool_)
        for y, x, length in params["runs"]:
            hole[y, x:x + length] = True
        if hole.any():
            result[hole] = [*np.rint(result[~hole].mean(axis=0)[:3]).astype(np.uint8), 255] if (~hole).any() else 0
        return result

    def unload(self) -> None:
        self._device = None


class FakeDepth(Runner):
    """Deterministic: a float32 depth at the model's input size (`input_size`, as the real Runner's), 0 at the left column
    and 1 at the right one."""

    id = DEPTH
    description = "A fake depth Runner for the tests."
    licence = "test"
    weights = (_fake_weight(hashlib.sha256(_WEIGHTS.read_bytes()).hexdigest()),)

    def __init__(self) -> None:
        self._device: Device | None = None

    @property
    def weights_hash(self) -> str:
        version = "v2" if Path("fake-weights-v2").exists() else "v1"
        return hashlib.sha256(f"{version} {super().weights_hash}".encode()).hexdigest()

    def load(self, directory: Path, device: Device) -> None:
        assert (directory / "fake_weights.bin").is_file()
        _take_time("runner-load-seconds")
        self._device = device

    @property
    def device_used(self) -> str:
        return "cpu" if self._device == "cpu" else "cuda"

    def call(self, image: np.ndarray, params: dict[str, Any], check_cancel: CheckCancel) -> np.ndarray:
        from kiripix.runners.depth import input_size

        assert self._device is not None, "called while not loaded"
        _take_time("runner-call-seconds")
        with Path("runner-calls.jsonl").open("a", encoding="utf-8") as calls:
            calls.write(json.dumps({"runner": self.id, "device": self._device, "params": params}) + "\n")
        hold = Path("hold-runner")
        if hold.exists():
            Path("runner-holding").write_text("", encoding="utf-8")
            while hold.exists():
                check_cancel()
                time.sleep(0.05)  # stands in for a long inference
        if Path("runner-fails").exists():
            raise RunnerError("the fake Runner was told to fail")
        if Path("runner-out-of-memory").exists() and int(params["size"]) != 518:
            raise RunnerError("the GPU has no room for Depth Anything at size 1036: set the call's `size` to 518, or run with "
                              "--cpu", set_param=("size", 518))
        width, height = input_size(image.shape[1], image.shape[0], int(params["size"]))
        return np.tile(np.linspace(0, 1, width, dtype=np.float32), (height, 1))

    def unload(self) -> None:
        self._device = None


# The test Kind `depth`: one Stage whose only input is a DEPTH call on src/input.png, with the size in a Stage parameter.
def _depth_calls(run: StageRun) -> list[RunnerCall]:
    return [RunnerCall(runner=DEPTH, image=run.files["src/input.png"], params={"size": 1036}, decisions=[])]


def _depth_map(run: StageRun) -> None:
    [call] = _depth_calls(run)
    shutil.copyfile(run.pinned(call), run.output_dir / "depth.png")


register_kind(
    KindSpec(
        name="depth",
        description="A test Kind with one depth Runner call.",
        stages=chain(
            StageSpec(name="relief", description="The pinned depth.", inputs=StageInputs(files=["src/input.png"]),
                      image="depth.png", run=_depth_map, runner_calls=_depth_calls),
        ),
    )
)


class OtherInpainter(FakeInpainter):
    id = "fake.inpainter-b"


# The test Kind `inpaint`: one Stage whose only input is an INPAINTER call on src/input.png, with a fixed hole. While the
# project has an `inpainter-b` file, the call goes to OtherInpainter, as if the Runner behind the role had been replaced.
_HOLE = {"crop": [0, 0, 4, 6], "runs": [[1, 1, 3], [2, 2, 2]]}


def _inpaint_calls(run: StageRun) -> list[RunnerCall]:
    runner = OtherInpainter.id if Path("inpainter-b").exists() else INPAINTER
    return [RunnerCall(runner=runner, image=run.files["src/input.png"], params=dict(_HOLE), decisions=[])]


def _patched(run: StageRun) -> None:
    [call] = _inpaint_calls(run)
    shutil.copyfile(run.pinned(call), run.output_dir / "patched.png")


register_kind(
    KindSpec(
        name="inpaint",
        description="A test Kind with one inpainting Runner call.",
        stages=chain(
            StageSpec(name="patched", description="The crop with the hole filled.", inputs=StageInputs(files=["src/input.png"]),
                      image="patched.png", run=_patched, runner_calls=_inpaint_calls),
        ),
    )
)

register_runner(FakeSegmenter())
register_runner(FakeMatter())
register_runner(FakeInpainter())
register_runner(FakeDepth())
register_runner(OtherInpainter())
register_runner(TamperedWeights())

# The room's `layers` Stage reads the INPAINTER role at call time. While the project has an `inpainter-b` file, the role
# has another Runner behind it, as if its one line had been edited (ticket 0043). Each Command is a fresh process, so the
# file is read at import.
if Path("inpainter-b").exists():
    kiripix.runners.INPAINTER = OtherInpainter.id


# The fake Blender (ticket 0101), in place of the process that runs `kiripix/blender/<script>.py`. Everything a test watches
# is in the folder the Command runs in:
# - blender-calls.jsonl: one line per call, with the script, its args and the `[character] blender` setting;
# - blender-fails: while it exists, a call fails with the file's text;
# - blender-materials: JSON list of the Model's material names, for a render's material pass (default skin, cloth);
# - a toon with `shadow_hue` or `light_hue` (ticket 0382) makes the right half of the colour frame three flat steps, dark and cool, base, light and warm;
# - blender-material-split: while it exists, the material pass is 1 on the left half of a frame and 2 on the right (else all 1);
# - blender-material-frames: JSON {"clip/dir/index" | "clip/dir" | "*": [material indexes]}, what each frame's material pass holds;
# - blender-wearable-reach: JSON {<clip>: [left, top, right, bottom]}, how far a Wearable's frames reach (ticket 0291; else inside the cell);
# - blender-thing-materials: JSON {thing id: material name} for a held thing's one material (default `metal`);
# - blender-wearable-materials: JSON list of the Wearable's material names (default hat), numbered after the body's;
# - blender-depth-step: an integer; the depth pass is 16 bit, with the right half of a frame that many units farther (ticket 0247);
# - hold-blender: while it exists, a call marks `blender-holding` and waits in chunks, checking the cancel token.
# It writes what each script would write, with fixed contents, so a test sees a Stage's own work apart from Blender's.


class FakeBlender:
    def run(self, script: str, args: dict[str, Any], *, executable: str | None, progress: Any,
            check_cancel: Any) -> dict[str, Any]:
        with Path("blender-calls.jsonl").open("a", encoding="utf-8") as calls:
            calls.write(json.dumps({"script": script, "args": args, "executable": executable}) + "\n")
        progress(0, 1, "fake Blender")
        hold = Path("hold-blender")
        if hold.exists():
            Path("blender-holding").write_text("", encoding="utf-8")
            while hold.exists():
                check_cancel()
                time.sleep(0.05)  # stands in for a long Blender run
        failing = Path("blender-fails")
        if failing.exists():
            raise StageFailure(failing.read_text(encoding="utf-8"))
        if script == "validate_rig":
            return self._validate_rig(Path(args["input"]))
        if script == "read_actions":
            return self._read_actions(Path(args["input"]))
        if script == "render_frames":
            return self._render_frames(args)
        if script != "normalise_model":
            raise StageFailure(f"the fake Blender has no script {script}")
        data = Path(args["input"]).read_bytes()
        # A Model whose content is JSON says what it holds ({"bones", "parents", "armature", "source_height"}): its
        # skeleton goes on into `model.blend`, where `validate_rig` reads it. Any other file is the fake Model.
        try:
            said = json.loads(data)
        except ValueError:
            said = None
        if isinstance(said, dict):
            kept = {key: said[key] for key in ("bones", "parents", "armature") if key in said}
            Path(args["output"]).write_text(json.dumps(kept), encoding="utf-8")
        else:
            said = {}
            Path(args["output"]).write_bytes(b"fake normalised model")
        if args.get("still"):
            from PIL import Image

            Image.new("RGBA", (256, 256), (90, 140, 200, 255)).save(args["still"])  # a placeholder still
        rigged = b"mixamorig" in data  # the rigged fixtures name their bones, the others don't
        if not rigged and args.get("upload"):
            Path(args["upload"]).write_bytes(b"fake upload for Mixamo")
        return {
            "height": args["height"],
            "source_height": said.get("source_height", 1.8),  # the Model's own height, before it was scaled
            "up": "+Z",
            "facing": args.get("facing", "-y"),
            "bounds": {"min": [-0.5, -0.25, 0.0], "max": [0.5, 0.25, args["height"]]},
            "vertices": 100,
            "upload": not rigged and bool(args.get("upload")),
            "still": bool(args.get("still")),
            "armature": "Armature" if rigged else None,
            "bones": said.get("bones", FAKE_BONES) if rigged else [],
            "fps": 30,  # as _read_actions says of model.blend
            "actions": [{"name": "idle", "start": 0, "end": 24}, {"name": "walk", "start": 0, "end": 30}] if rigged else [],
            # a file that names an `Icosphere` has a stray mesh that isn't skinned (tests/fixtures/characters/rigged_stray.glb)
            "ignored": [{"name": "Icosphere", "vertices": 12}] if rigged and b"Icosphere" in Path(args["input"]).read_bytes()
            else [],
        }

    def run_file(self, path: Path, args: dict[str, Any], *, executable: str | None, progress: Any,
                 check_cancel: Any) -> dict[str, Any]:
        """A script of the Project's own (a generator, ticket 0224), run with this Python in place of Blender's, the way
        the real launcher runs it: `<script> -- <args.json> <result.json>`. A test writes the generator it needs."""
        with Path("blender-calls.jsonl").open("a", encoding="utf-8") as calls:
            calls.write(json.dumps({"script": path.name, "args": args, "executable": executable}) + "\n")
        progress(0, 1, "fake Blender")
        failing = Path("blender-fails")
        if failing.exists():
            raise StageFailure(failing.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory(prefix="kiripix-fake-blender-") as temporary:
            arguments, result = Path(temporary, "args.json"), Path(temporary, "result.json")
            arguments.write_text(json.dumps(args), encoding="utf-8")
            done = subprocess.run([sys.executable, str(path), "--", str(arguments), str(result)], capture_output=True,
                                  text=True, encoding="utf-8", stdin=subprocess.DEVNULL, timeout=60)
            tail = [line.rstrip() for line in (done.stdout + done.stderr).splitlines() if line.strip()][-20:]
            if done.returncode != 0 or not result.is_file():
                raise ScriptFailure(path.name, done.returncode, tail)
            document: dict[str, Any] = json.loads(result.read_text(encoding="utf-8"))
        if "error" in document:
            raise StageFailure(str(document["error"]))
        return document

    @staticmethod
    def _validate_rig(path: Path) -> dict[str, Any]:
        """A rigged file whose content is JSON says what it holds ({"bones", "parents", "vertices", "size", "armature"});
        any other file, such as the Model's own `model.blend`, is the full Mixamo rig of the fake Model. Without `parents`,
        the bones are one chain: each bone's parent is the bone listed before it (ADR 0012)."""
        found: dict[str, Any] = {"armature": "Armature", "bones": FAKE_BONES, "vertices": 100, "size": [1.0, 0.5, 2.0]}
        try:
            found.update(json.loads(path.read_bytes()))
        except ValueError:
            pass
        bones = list(found["bones"])
        found.setdefault("parents", {bone: bones[index - 1] if index else None for index, bone in enumerate(bones)})
        return found

    @staticmethod
    def _measure(args: dict[str, Any]) -> dict[str, Any]:
        """Where each frame lands (ticket 0155): a figure `height` px tall and half as wide, standing on the pivot, unless
        `blender-reach` (JSON {<clip>: [left, top, right, bottom]}) says how far a clip reaches; and `under` from `_sway`."""
        tall = args["model_height"] * math.cos(math.radians(args["elevation"])) * args["px_per_unit"]
        reach = json.loads(Path("blender-reach").read_text("utf-8")) if Path("blender-reach").exists() else {}
        if args.get("wearable"):  # a Wearable alone: a small hat on the head unless `blender-wearable-reach` says more
            reach = json.loads(Path("blender-wearable-reach").read_text("utf-8")) if Path("blender-wearable-reach").exists() else {}
            tall = tall / 4
            reach = {clip["name"]: reach.get(clip["name"], [-tall / 2, -tall * 4, tall / 2, -tall * 3]) for clip in args["clips"]}
        frames: dict[str, Any] = {}
        for clip in args["clips"]:
            bounds = reach.get(clip["name"], [-tall / 4, -tall, tall / 4, 0.0])
            frames[clip["name"]] = {d["name"]: [{"bounds": bounds, "under": FakeBlender._sway(clip, index)}
                                                for index in range(len(clip["frames"]))] for d in args["directions"]}
        return {"frames": frames}

    @staticmethod
    def _sway(clip: dict[str, Any], index: int) -> list[float]:
        """The point under the root, from the point the camera orbits: still, unless `blender-sway` exists; then a clip without
        root motion sways 0.6 px right on every odd frame, as Mixamo's idle sways the hips (ticket 0154)."""
        if Path("blender-sway").exists() and not clip["root_motion"] and index % 2:
            return [0.6, 0.0]
        return [0.0, 0.0]

    @staticmethod
    def _material_bands(clip: str, direction: str, index: int) -> list[int]:
        """The material indexes a frame's material pass holds, in vertical bands: [1] unless `blender-material-frames` (JSON
        {<key>: [indexes]}) has the key `clip/direction/index`, else `clip/direction`, else `*`."""
        path = Path("blender-material-frames")
        if not path.exists():
            return [1]
        chosen = json.loads(path.read_text("utf-8"))
        for key in (f"{clip}/{direction}/{index}", f"{clip}/{direction}", "*"):
            if key in chosen:
                return [int(v) for v in chosen[key]]
        return [1]

    @staticmethod
    def _render_frames(args: dict[str, Any]) -> dict[str, Any]:
        """Every frame the real script would write, as flat PNGs of the right size, with the pivot where the root is. With
        `eyes` naming one of the materials (ticket 0203), each frame has two eyes, 3.3 px apart round the pivot's column and
        40.4 px above it, facing the camera, or away from it in the direction `n`."""
        from PIL import Image

        bones = json.loads(Path("blender-bones").read_text("utf-8")) if Path("blender-bones").exists() else ["hips", "hand_r", "head"]
        missing = [p["target"] for p in args.get("points") or [] if p["target"] not in bones]
        if missing:  # as the real script reports targets that are no bone and no Empty (ticket 0237)
            return {"points_unknown": missing, "bones": bones, "empties": []}
        if args.get("measure"):
            return FakeBlender._measure(args)
        width, height = args["frame"]
        names = json.loads(Path("blender-materials").read_text("utf-8")) if Path("blender-materials").exists() else ["skin", "cloth"]
        followed = bool(set(args.get("eyes") or []) & set(names))
        frames: dict[str, Any] = {}
        for clip in args["clips"]:
            frames[clip["name"]] = {}
            for direction in args["directions"]:
                frames[clip["name"]][direction["name"]] = []
                for index in range(len(clip["frames"])):
                    for name, mode, colour in (("color", "RGBA", (200, 100, 50, 255)), ("normal", "RGBA", (128, 128, 255, 255)),
                                               ("depth", "L", 90), ("mask", "L", 255),
                                               ("material", "L", 1)):
                        path = Path(args["output"]) / name / clip["name"] / direction["name"] / f"{index:03d}.png"
                        path.parent.mkdir(parents=True, exist_ok=True)
                        image = Image.new(mode, (width, height), colour)
                        if name == "depth" and Path("blender-depth-step").exists():  # 16 bit, the right half this much farther
                            import numpy as np

                            raw = np.full((height, width), 1000, dtype=np.uint16)  # (`paste` of an int into I;16 scales it)
                            raw[:, width // 2:] += int(Path("blender-depth-step").read_text("utf-8"))
                            image = Image.fromarray(raw)
                        if name == "material":
                            bands = FakeBlender._material_bands(clip["name"], direction["name"], index)
                            for band, value in enumerate(bands):  # one vertical band per material present (ticket 0159)
                                image.paste(value, (band * width // len(bands), 0, (band + 1) * width // len(bands), height))
                        if name == "color":  # two colours that differ by frame, so a palette has something to choose
                            tint = (clip["frames"].index(clip["frames"][index]) * 13 + len(direction["name"]) * 29) % 90  # a held pose (`still`) renders alike
                            image.paste((200 - tint, 100 + tint, 50 + tint, 255), (width // 2, 0, width, height))
                            if args["toon"].get("shadow_hue") or args["toon"].get("light_hue"):
                                # ticket 0382: the right half is three flat steps as a toon render with a hue shift has them:
                                # the dark one cooler, the light one warmer, the middle one the Model's colour
                                right = width - width // 2
                                for step, hue in enumerate(((90, 70, 130), (200, 100, 50), (235, 150, 70))):
                                    image.paste((*hue, 255), (width // 2 + step * right // 3, 0, width // 2 + (step + 1) * right // 3, height))
                        if name == "material" and Path("blender-material-split").exists():  # the right half is the 2nd material
                            image.paste(2, (width // 2, 0, width, height))
                        image.save(path)
                    under = FakeBlender._sway(clip, index)
                    placed: dict[str, Any] = {"pivot": [args["pivot"][0] + under[0], args["pivot"][1] + under[1]]}
                    if followed:
                        facing = -1.0 if direction["name"] == "n" else 1.0
                        placed["eyes"] = [{"x": placed["pivot"][0] + dx, "y": placed["pivot"][1] - 40.4, "width": 2.2,
                                           "height": 2.0, "depth": 8.0, "normal": [0.0, 0.0, facing]} for dx in (-1.5, 1.8)]
                    if args.get("points"):  # each point 10 px right of the pivot per its place in the list, 30 px above it
                        placed["points"] = {p["name"]: {"x": placed["pivot"][0] + 10.0 * (n + 1) + 0.4,
                                                        "y": placed["pivot"][1] - 30.0 + 0.7, "depth": 9.0,
                                                        "hidden": direction["name"] == "n"}
                                            for n, p in enumerate(args["points"])}
                    frames[clip["name"]][direction["name"]].append(placed)
        device = "cpu" if Path("blender-no-gpu").exists() else args["device"]  # as Blender falls back with no GPU
        materials = [{"index": i, "name": n} for i, n in enumerate(sorted(names), start=1)]  # by name, from 1 (ticket 0148)
        if args.get("wearable"):  # the Wearable's own materials, numbered after the body's (ticket 0291)
            worn = json.loads(Path("blender-wearable-materials").read_text("utf-8")) if Path("blender-wearable-materials").exists() else ["hat"]
            materials = [{"index": i, "name": n} for i, n in enumerate(sorted(worn), start=len(names) + 1)]
        found: dict[str, Any] = {"device": device, "depth_range": [8.0, 12.0], "materials": materials, "frames": frames}
        if args.get("things"):  # each held thing has the one material `metal`, numbered after the body's (ticket 0302)
            # or, with `blender-thing-materials` (JSON {thing: material name}), the name given there (ticket 0305)
            named = json.loads(Path("blender-thing-materials").read_text("utf-8")) if Path("blender-thing-materials").exists() else {}
            found["things"] = [{"thing": t["id"], "materials": [{"index": len(names) + n, "name": named.get(t["id"], "metal")}]}
                               for n, t in enumerate(args["things"], start=1)]
        return found

    @staticmethod
    def _read_actions(path: Path) -> dict[str, Any]:
        """A clip-source file whose content is JSON says what it holds ({"actions": [{"name", "start", "end", "travel"}],
        "fps", "height"}); any other file, such as `model.blend`, holds the fake Model's `idle` (0-24) and `walk` (0-30),
        in place, at 30 frames a second."""
        found: dict[str, Any] = {
            "armature": "Armature", "bones": FAKE_BONES, "fps": 30, "height": 2.0, "root": "root",
            "actions": [{"name": "idle", "start": 0, "end": 24, "travel": 0.0},
                        {"name": "walk", "start": 0, "end": 30, "travel": 0.0}]}
        try:
            found.update(json.loads(path.read_bytes()))
        except ValueError:
            pass
        return found


FAKE_BONES = ["root", *(f"mixamorig:{n}" for n in (
    "Hips", "Spine", "Spine1", "Neck", "Head", "LeftShoulder", "LeftArm", "LeftForeArm", "RightShoulder", "RightArm",
    "RightForeArm", "LeftUpLeg", "LeftLeg", "LeftFoot", "RightUpLeg", "RightLeg", "RightFoot"))]


# The test Kind `demo_wearable` (ticket 0290): the real `wearable`'s `body` and its `render` reading the body, with `render` made
# a Stage that runs, reading none of the body's built files (the real one waits for them): it writes `out.txt`. Its one Stage has no upstream.
def _wear(run: StageRun) -> None:
    (run.output_dir / "out.txt").write_text("worn", encoding="utf-8")


def _demo_wearable() -> KindSpec:
    from dataclasses import replace
    from kiripix.recipes.wearable import WEARABLE

    render = next(stage for stage in WEARABLE.stages if stage.name == "render")
    assert render.inputs.body is not None
    inputs = render.inputs.model_copy(update={"upstream": [], "body": render.inputs.body.model_copy(update={"wait": False})})
    return replace(WEARABLE, name="demo_wearable", stages=(replace(render, inputs=inputs, run=_wear),))


register_kind(_demo_wearable())


set_launcher(FakeBlender())
if Path("render-format").exists():  # an older Kiripix's render.json format (tickets 0154, 0155)
    render_recipe.RENDER_SCHEMA_VERSION = int(Path("render-format").read_text("utf-8"))
if Path("blender-version").exists():  # the fake reports another Blender version (ADR 0010: it is part of the hashes)
    blender_launcher.BLENDER_VERSION = tuple(int(part) for part in Path("blender-version").read_text("utf-8").split("."))


def _log_state_work() -> None:
    """Ticket 0373: while `.kiripix/log-states` exists in the Project, every `AssetGraph.states` call (the work `status` and
    `queue` do for an Asset) appends the Asset's ID to `.kiripix/states-calls.txt`, after sleeping the seconds the marker
    holds, so a test can see how often `serve` works an Asset out and widen the window in which two calls overlap."""
    from kiripix.core import graph as graph_module

    real = graph_module.AssetGraph.states

    def states(self: Any) -> Any:
        marker = self.project.state_dir / "log-states"
        if marker.exists():
            with (self.project.state_dir / "states-calls.txt").open("a", encoding="utf-8") as calls:
                calls.write(self.asset.id + "\n")
            delay = marker.read_text(encoding="utf-8").strip()
            if delay:
                time.sleep(float(delay))
        return real(self)

    graph_module.AssetGraph.states = states  # type: ignore[method-assign]


_log_state_work()


# The fake Providers (tickets 0379, 0378, 0381, 0380, 0143): no network, no key, a fixed price, so no test costs anything.
# A generation gives flat images, a colour per image from the prompt; an edit gives the first input image re-rendered as
# GPT Image re-renders a canvas (0377): moved by a smooth sub-pixel wave, toned by a per-channel gain, with new noise,
# a different noise per image. A prompt holding FAIL fails the call (FAIL-BILLED: and says it billed $0.01).
from kiripix.providers import Provider, ProviderError, ProviderRequest, ProviderResult, register_provider

FAKE_PRICE = 0.04  # USD per image


def _rerendered(png: bytes, seed: int, amplitude: float = 0.9, period: float = 60.0) -> bytes:
    import io

    with Image.open(io.BytesIO(png)) as image:
        full = np.asarray(image.convert("RGB"), dtype=np.float64)
    height, width = full.shape[:2]
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float64)
    y = np.clip(yy + amplitude * np.cos(2 * np.pi * xx / period), 0, height - 1.001)
    x = np.clip(xx + amplitude * np.sin(2 * np.pi * yy / period), 0, width - 1.001)
    y0, x0 = np.floor(y).astype(int), np.floor(x).astype(int)
    fy, fx = (y - y0)[..., None], (x - x0)[..., None]
    warped = (full[y0, x0] * (1 - fy) * (1 - fx) + full[y0, x0 + 1] * (1 - fy) * fx
              + full[y0 + 1, x0] * fy * (1 - fx) + full[y0 + 1, x0 + 1] * fy * fx)
    toned = warped * np.array([0.993, 0.998, 1.011]) + np.random.default_rng(seed).normal(0, 8, warped.shape)
    out = io.BytesIO()
    Image.fromarray(np.clip(toned + 0.5, 0, 255).astype(np.uint8), "RGB").save(out, format="PNG")
    return out.getvalue()


def _flat(size: tuple[int, int], prompt: str, number: int) -> bytes:
    import io

    digest = hashlib.sha256(f"{prompt}\n{number}".encode("utf-8")).digest()
    out = io.BytesIO()
    Image.new("RGB", size, (digest[0], digest[1], digest[2])).save(out, format="PNG")
    return out.getvalue()


class FakeProvider(Provider):
    description = "A test Provider: fixed images, a fixed price, no network."
    default_model = "fake-model"
    default_quality = "standard"
    qualities = ("standard", "fine")
    max_count = 10
    max_images_in = 16
    prices_date = "2026-11-23"
    rerenders_kept_strip = True

    def __init__(self, id: str, key_name: str | None = None) -> None:
        self.id = id
        self.key_name = key_name

    def estimate_usd(self, model: str, size: tuple[int, int], quality: str, count: int, images_in: int,
                     prompt_chars: int) -> float:
        return FAKE_PRICE * count

    def fit_size(self, model: str, wanted: tuple[int, int]) -> tuple[int, int]:
        return max(1, wanted[0]), max(1, wanted[1])

    def call(self, request: ProviderRequest, key: str | None, check_cancel: CheckCancel,
             wait: Any = None) -> ProviderResult:
        check_cancel()
        if self.key_name is not None and not key:
            raise ProviderError("no key")
        if "FAIL-BILLED" in request.prompt:
            raise ProviderError("the fake Provider failed on purpose", billed_usd=0.01)
        if "FAIL" in request.prompt:
            raise ProviderError("the fake Provider failed on purpose")
        if request.images:
            images = [_rerendered(request.images[0].png, seed) for seed in range(1, request.count + 1)]
        else:
            images = [_flat(request.size, request.prompt, n) for n in range(1, request.count + 1)]
        usage = {"input_tokens": 100, "output_tokens": 1000 * request.count}
        return ProviderResult(images=images, usd=FAKE_PRICE * request.count, usage=usage)


# The OpenAI Provider's own request code runs in tests over a fake HTTP layer: it answers from the request (an edit: the
# first image sent, unchanged; a generation: flat images of the size asked) and keeps each request's JSON body in the
# working folder's `openai-requests/`, without the Authorization header (only whether it was there).
import kiripix.providers.openai as openai_provider


def _fake_openai(request: Any, check_cancel: CheckCancel) -> dict[str, Any]:
    import base64
    import io

    check_cancel()
    body = json.loads(request.data)
    folder = Path.cwd() / "openai-requests"
    folder.mkdir(exist_ok=True)
    number = len(list(folder.glob("*.json"))) + 1
    (folder / f"{number:03}.json").write_text(json.dumps({
        "url": request.full_url, "bearer": str(request.get_header("Authorization", "")).startswith("Bearer "),
        "body": body}), encoding="utf-8")
    if "images" in body:
        first = body["images"][0]["image_url"].split(",", 1)[1]
        images = [first] * int(body["n"])
    else:
        width, height = (int(v) for v in body["size"].split("x"))
        out = io.BytesIO()
        Image.new("RGB", (width, height), (90, 120, 150)).save(out, format="PNG")
        images = [base64.b64encode(out.getvalue()).decode("ascii")] * int(body["n"])
    return {"data": [{"b64_json": b} for b in images],
            "usage": {"input_tokens": 50, "output_tokens": 500, "input_tokens_details": {"text_tokens": 10, "image_tokens": 40}}}


openai_provider.set_transport(_fake_openai)


# The PixelLab Provider over a fake transport (ticket 0387): every request, polls and DELETEs included, is kept as JSON in the
# working folder's `pixellab-requests/` (the key only as `bearer`). Jobs queue for one poll, then run for one, then end. The
# polls come fast (0.05 s). A description, action or state name holding a marker changes the answer: FAIL (the job fails),
# FAIL-BILLED (fails with a charge of $0.01), 402 (the POST is refused), GENERATIONS (charged in generations, 1.0), EMPTY and
# SPECK (an image call answers transparent images, SPECK with 5 opaque pixels: ticket 0412), HOLD (the job
# stays queued while the file `pixellab-hold` exists; `pixellab-holding` appears when it is first polled, so a test can cancel
# it). STOP-<direction word> and STOP-animate fail (free) only the jobs of that direction, or the animation's; STOPBILLED-... the same
# with a $0.01 charge (0388's tests stop a clip's jobs part way). A character from our frames is charged 0.25 generations; the rest in USD at the price list's figures. The first GET of
# a character's ZIP answers 423, and every GET of it answers 500 while the file `pixellab-zip-fails` exists. The ZIP holds
# three states (idle, hop, swipe) in PixelLab's layout.
import kiripix.providers.pixellab as pixellab_provider

pixellab_provider.POLL_S = 0.05
pixellab_provider.POLL_LATE_S = 0.05
_PIXELLAB_JOBS: dict[str, dict[str, Any]] = {}
_PIXELLAB_CHARACTERS: dict[str, dict[str, Any]] = {}
_PIXELLAB_ZIP_ASKED: set[str] = set()
_PIXELLAB_USD = {"generate-image-v2": 0.082, "create-character-v3": 0.03, "create-character-state": 0.075,
                 "estimate-custom-skeleton": 0.005, "estimate-skeleton": 0.005, "animate-with-skeleton-v3": 0.016,
                 "generate-8-rotations-v3": 0.0203, "animate-with-text-v3": 0.022, "generate-ui-v2": 0.0,
                 "create-image-bitforge": 0.0, "create-image-pixflux": 0.0}
# generate-ui-v2's body keys (the OpenAPI's GenerateUIV2Request, read 2026-11-28: no others); it is charged in plan
# generations, 10 at the smallest tier, as a plan's answer is (ticket 0411)
_PIXELLAB_UI_KEYS = {"description", "image_size", "seed", "no_background", "concept_image", "color_palette", "target_palette"}
# create-image-bitforge (ticket 0413; the OpenAPI's CreateImageBitforgeRequest, read 2026-11-29, has more, none of them sent)
# answers at once, `{"usage", "image"}`, the image as a data URL; charged 1 generation. Its description's FAIL-AFTER-<n> is
# refused (HTTP 500, free) once n bitforge requests were sent.
_PIXELLAB_BITFORGE_KEYS = {"description", "image_size", "no_background", "style_image", "style_strength", "color_image", "seed"}
# create-image-pixflux (ticket 0415; the OpenAPI's CreateImagePixfluxRequest, read 2026-11-29, has more, none of them sent)
# answers at once as bitforge does, charged 1 generation. It refuses (422) unknown keys, a size outside its rule and an
# init_image of another size than the canvas, and answers the init image back (so a test sees it kept), else a flat colour.
_PIXELLAB_PIXFLUX_KEYS = {"description", "image_size", "no_background", "init_image", "init_image_strength", "color_image",
                          "seed", "text_guidance_scale"}


def _png_b64(size: tuple[int, int], colour: tuple[int, int, int]) -> str:
    import base64
    import io

    out = io.BytesIO()
    Image.new("RGBA", size, (*colour, 255)).save(out, format="PNG")
    return base64.b64encode(out.getvalue()).decode("ascii")


def _speck_b64(size: tuple[int, int], number: int, opaque: int) -> str:
    """A transparent image (its RGB told apart by `number`) whose first `opaque` pixels of the top row are opaque."""
    import base64
    import io

    image = Image.new("RGBA", size, (200, 180, number, 0))
    for x in range(min(opaque, size[0])):
        image.putpixel((x, 0), (240, 220, 40, 255))
    out = io.BytesIO()
    image.save(out, format="PNG")
    return base64.b64encode(out.getvalue()).decode("ascii")


def _png_size_of(image: dict[str, Any]) -> tuple[int, int]:
    import base64
    import io

    with Image.open(io.BytesIO(base64.b64decode(image["base64"]))) as opened:
        return opened.size


def _pixellab_zip(character: dict[str, Any]) -> bytes:
    import io
    import zipfile

    size = character["size"]
    names = FOUR if character["directions"] == 4 else DIRECTIONS8
    states = ["idle", "hop", "swipe"]
    if character.get("state") and character["state"] not in states:  # the state the call made (`hop_2`) joins the group
        states.append(character["state"])
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("metadata.json", json.dumps({"character": character["id"], "states": states}))
        for state_number, state in enumerate(states):
            for direction_number, direction in enumerate(names):
                colour = (40 + 60 * state_number, 30 + 25 * direction_number, 120)
                png = io.BytesIO()
                Image.new("RGBA", (size, size), (*colour, 255)).save(png, format="PNG")
                archive.writestr(f"{state}/rotations/{direction}.png", png.getvalue())
    return out.getvalue()


FOUR = ("south", "west", "north", "east")
DIRECTIONS8 = ("south", "south-west", "west", "north-west", "north", "north-east", "east", "south-east")


def _fake_pixellab(method: str, path: str, body: Any, key: str, check_cancel: CheckCancel) -> tuple[int, Any]:
    check_cancel()
    folder = Path.cwd() / "pixellab-requests"
    folder.mkdir(exist_ok=True)
    number = len(list(folder.glob("*.json"))) + 1
    (folder / f"{number:03}.json").write_text(json.dumps({"method": method, "path": path, "bearer": bool(key), "body": body}),
                                              encoding="utf-8")
    if not key:
        return 401, {"detail": "no key"}
    text = json.dumps(body) if body else ""
    if method == "DELETE":
        job = _PIXELLAB_JOBS.get(path.rsplit("/", 1)[-1])
        if job is None:
            return 404, {"detail": "no such job"}
        job["cancelled"] = True
        return 200, {"status": "cancelled"}
    if method == "GET" and path.startswith("/characters/"):
        character = _PIXELLAB_CHARACTERS.get(path.split("/")[2])
        if character is None:
            return 404, {"detail": "no such character"}
        if (Path.cwd() / "pixellab-zip-fails").exists():  # the character is made and charged, its ZIP never comes
            return 500, {"detail": "the ZIP failed"}
        if character["id"] not in _PIXELLAB_ZIP_ASKED:
            _PIXELLAB_ZIP_ASKED.add(character["id"])
            return 423, {"detail": "the character is still being made"}
        return 200, _pixellab_zip(character)
    if method == "GET" and path.startswith("/background-jobs/"):
        job = _PIXELLAB_JOBS.get(path.rsplit("/", 1)[-1])
        if job is None:
            return 404, {"detail": "no such job"}
        job["polls"] += 1
        if "HOLD" in job["text"] and (Path.cwd() / "pixellab-hold").exists():
            (Path.cwd() / "pixellab-holding").write_text("", encoding="utf-8")
            return 200, {"id": job["id"], "status": "queued"}
        if job["polls"] == 1:
            return 200, {"id": job["id"], "status": "queued"}
        if job["polls"] == 2:
            return 200, {"id": job["id"], "status": "processing"}
        return 200, _pixellab_job_end(job)
    if method == "POST":
        endpoint = path.lstrip("/")
        if endpoint not in _PIXELLAB_USD:
            return 404, {"detail": f"no endpoint {endpoint}"}
        if "402" in text:
            return 402, {"detail": "out of credits"}
        if endpoint == "animate-with-text-v3" and not (  # the OpenAPI: first_frame and action; frame_count an even 4 to 16
                "first_frame" in body and "action" in body and body.get("frame_count", 8) % 2 == 0
                and 4 <= body.get("frame_count", 8) <= 16):
            return 422, {"detail": "animate-with-text-v3: bad first_frame, action or frame_count"}
        if endpoint == "generate-8-rotations-v3" and "view" in body and not body.get("direction_images"):  # 0390's trial
            return 422, {"detail": "view is only used with direction_images: a single sprite is rotated as drawn. "
                                   "Drop view or add direction_images."}
        if endpoint == "generate-ui-v2" and (set(body) - _PIXELLAB_UI_KEYS or not body.get("description")):
            return 422, {"detail": f"generate-ui-v2: unknown keys {sorted(set(body) - _PIXELLAB_UI_KEYS)} or no description"}
        if endpoint == "create-image-bitforge":
            return _fake_bitforge(body, text, folder)
        if endpoint == "create-image-pixflux":
            return _fake_pixflux(body)
        if "south" in (body or {}).get("direction_images", {}):  # the OpenAPI's enum for create-character-v3 has no south
            return 422, {"detail": "direction_images: south is not allowed (it is the reference_image)"}
        job_id = f"job-{number:03}"
        job = {"id": job_id, "endpoint": endpoint, "body": body, "text": text, "polls": 0, "cancelled": False}
        answer: dict[str, Any] = {"background_job_id": job_id}
        if endpoint in ("create-character-v3", "create-character-state"):
            character_id = f"char-{number:03}"
            size = (body.get("override_frame_size") or body.get("image_size") or {"width": 32})["width"]
            if "reference_image" in body:
                size = _png_size_of(body["reference_image"])[0]
            elif endpoint == "create-character-state" and "override_frame_size" not in body:
                size = _PIXELLAB_CHARACTERS.get(body["character_id"], {}).get("size", 32)
            _PIXELLAB_CHARACTERS[character_id] = {"id": character_id, "size": size, "directions": body.get("n_directions", 8),
                                                  "state": body.get("state_name")}
            job["character_id"] = answer["character_id"] = character_id
        _PIXELLAB_JOBS[job_id] = job
        return 202, answer
    return 405, {"detail": "no such route"}


def _fake_bitforge(body: dict[str, Any], text: str, folder: Path) -> tuple[int, Any]:
    size = body.get("image_size") or {}
    sides = (size.get("width", 0), size.get("height", 0))
    if set(body) - _PIXELLAB_BITFORGE_KEYS or not body.get("description") or not all(16 <= s <= 200 for s in sides):
        return 422, {"detail": f"create-image-bitforge: unknown keys {sorted(set(body) - _PIXELLAB_BITFORGE_KEYS)}, no "
                               f"description or a size {sides} outside 16 to 200"}
    if not 0 <= body.get("style_strength", 0) <= 100:
        return 422, {"detail": "style_strength is 0 to 100"}
    stop = re.search(r"FAIL-AFTER-(\d+)", text)
    sent = sum(1 for p in folder.glob("*.json") if json.loads(p.read_text(encoding="utf-8"))["path"] == "/create-image-bitforge")
    if stop and sent > int(stop.group(1)):  # this request is already kept, so `sent` counts it
        return 500, {"detail": "the fake bitforge failed on purpose"}
    shade = 40 * sent % 250
    return 200, {"usage": {"type": "generations", "generations": 1.0},
                 "image": {"type": "base64", "base64": "data:image/png;base64," + _png_b64(sides, (shade, 120, 60))}}


def _fake_pixflux(body: dict[str, Any]) -> tuple[int, Any]:
    size = body.get("image_size") or {}
    width, height = size.get("width", 0), size.get("height", 0)
    step = 4 if width * height > 150 * 150 else 2
    if (set(body) - _PIXELLAB_PIXFLUX_KEYS or not body.get("description") or not 16 <= min(width, height)
            or max(width, height) > 400 or not 1024 <= width * height <= 160000 or width % step or height % step):
        return 422, {"detail": f"create-image-pixflux: unknown keys {sorted(set(body) - _PIXELLAB_PIXFLUX_KEYS)}, no "
                               f"description or a size {width}x{height} it doesn't take"}
    if "init_image" in body and _png_size_of(body["init_image"]) != (width, height):
        return 422, {"detail": "init_image must be exactly the canvas size"}
    if not 1 <= body.get("init_image_strength", 300) <= 999 or not 1 <= body.get("text_guidance_scale", 8) <= 20:
        return 422, {"detail": "init_image_strength is 1 to 999, text_guidance_scale 1 to 20"}
    image = body["init_image"]["base64"] if "init_image" in body else _png_b64((width, height), (90, 140, 60))
    return 200, {"usage": {"type": "generations", "generations": 1.0},
                 "image": {"type": "base64", "base64": "data:image/png;base64," + image}}


def _pixellab_job_end(job: dict[str, Any]) -> dict[str, Any]:
    text, endpoint, body = job["text"], job["endpoint"], job["body"]
    scopes = [str((body or {}).get("direction"))] + (["animate"] if endpoint == "animate-with-skeleton-v3" else [])
    if any(f"STOPBILLED-{scope}" in text for scope in scopes):  # fails, charged, for the jobs of one direction or the animation
        return {"id": job["id"], "status": "failed", "error": "the fake job failed on purpose",
                "usage": {"type": "usd", "usd": 0.01}}
    if any(f"STOP-{scope}" in text for scope in scopes):
        return {"id": job["id"], "status": "failed", "error": "the fake job failed on purpose"}
    if "FAIL-BILLED" in text:
        return {"id": job["id"], "status": "failed", "error": "the fake job failed on purpose",
                "usage": {"type": "usd", "usd": 0.01}}
    if "FAIL" in text:
        return {"id": job["id"], "status": "failed", "error": "the fake job failed on purpose"}
    if "GENERATIONS" in text:
        usage: dict[str, Any] = {"type": "generations", "generations": 1.0}
    elif endpoint == "generate-ui-v2":
        usage = {"type": "generations", "generations": 10.0}
    elif "reference_image" in (body or {}):  # everything drawn by us: imported for 0.25; else ceil(w*h*n/65536), as the OpenAPI says
        width, height = _png_size_of(body["reference_image"])
        every = len(body.get("direction_images") or {}) >= body.get("n_directions", 8) - 1
        usage = {"type": "generations", "generations": 0.25 if every else float(max(1, -(-width * height * body.get("n_directions", 8) // 65536)))}
    else:
        usage = {"type": "usd", "usd": _PIXELLAB_USD[endpoint]}
    last: dict[str, Any] = {}
    if endpoint in ("generate-image-v2", "generate-ui-v2"):
        width, height = body["image_size"]["width"], body["image_size"]["height"]
        if "EMPTY" in text or "SPECK" in text:  # ticket 0412: background removal took the subject (all of it, or but a speck)
            last = {"images": [{"type": "base64", "format": "png",
                                "base64": _speck_b64((width, height), n, 5 if "SPECK" in text else 0)} for n in range(1, 5)]}
        else:
            last = {"images": [{"type": "base64", "format": "png", "base64": _png_b64((width, height), (30 * n, 90, 150))}
                               for n in range(1, 5)]}
    elif endpoint == "generate-8-rotations-v3":  # the first frame comes back unchanged, the rest are new
        width, height = _png_size_of(body["first_frame"])
        frames = [body["first_frame"]["base64"]] + [_png_b64((width, height), (25 * n, 200, 40)) for n in range(1, 8)]
        last = {"images": [{"type": "base64", "format": "png", "base64": f} for f in frames]}
    elif endpoint == "animate-with-skeleton-v3":
        width, height = _png_size_of(body["first_frame"])
        count = len(body.get("keypoints") or []) or int(body.get("write_motion_frames") or 3)
        frames = [_png_b64((width, height), (20 * n, 60, 60)) for n in range(count)]
        if body.get("keep_first_frame"):
            frames[0] = body["first_frame"]["base64"]
        last = {"images": [{"type": "base64", "format": "png", "base64": f} for f in frames]}
    elif endpoint == "animate-with-text-v3":  # frame_count frames the size of the first, the colours between the two keyframes
        width, height = _png_size_of(body["first_frame"])
        count = int(body.get("frame_count", 8))
        last = {"images": [{"type": "base64", "format": "png", "base64": _png_b64((width, height), (10 * n, 80, 200 - 10 * n))}
                           for n in range(count)]}
    elif endpoint == "estimate-custom-skeleton":
        last = {"rig": {"joints": ["head", "tail"]}, "frames": [[{"name": "head", "x": 0.5, "y": 0.2}] for _ in body["images"]]}
    elif endpoint == "estimate-skeleton":
        # a standing sprite, 18 joints as PixelLab names them (fractions of the image; the character's right is the image's left)
        stand = {"NOSE": (0.5, 0.2), "NECK": (0.5, 0.3), "RIGHT SHOULDER": (0.4, 0.3), "RIGHT ELBOW": (0.35, 0.45),
                 "RIGHT ARM": (0.35, 0.6), "LEFT SHOULDER": (0.6, 0.3), "LEFT ELBOW": (0.65, 0.45), "LEFT ARM": (0.65, 0.6),
                 "RIGHT HIP": (0.45, 0.6), "RIGHT KNEE": (0.45, 0.75), "RIGHT LEG": (0.45, 0.9), "LEFT HIP": (0.55, 0.6),
                 "LEFT KNEE": (0.55, 0.75), "LEFT LEG": (0.55, 0.9), "RIGHT EYE": (0.45, 0.17), "LEFT EYE": (0.55, 0.17),
                 "RIGHT EAR": (0.4, 0.18), "LEFT EAR": (0.6, 0.18)}
        last = {"keypoints": [{"label": label, "x": x, "y": y, "z_index": n} for n, (label, (x, y)) in enumerate(stand.items())]}
    if "character_id" in job:
        last["character_id"] = job["character_id"]
    return {"id": job["id"], "status": "completed", "usage": usage, "last_response": last}


pixellab_provider.set_transport(_fake_pixellab)
register_provider(FakeProvider("fake"))
register_provider(FakeProvider("fake_keyed", key_name="FAKE_PROVIDER_KEY"))
