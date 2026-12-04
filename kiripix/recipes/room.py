"""The room Recipe (spec §6.1): brief, source, fit, layers, masks, normals, palette, looks, loops, place, reach, export."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from kiripix.ops.lazy import lazy_module
if TYPE_CHECKING:
    import numpy as np
else:
    np = lazy_module("numpy")
if TYPE_CHECKING:
    from PIL import Image
else:
    Image = lazy_module("PIL.Image")

from kiripix.checks import Finding, Position
from kiripix.recipes.base import (
    FIT_PARAMS,
    PALETTE_PARAMS,
    PICK,
    PLATE,
    CheckSpec,
    ClickPoint,
    BoxCorners,
    CurrentDecision,
    DecisionSpec,
    KindSpec,
    NeedsInput,
    ParamSpec,
    LayerStatsHooks,
    ReachHooks,
    RunnerCall,
    SegmentHooks,
    SortPosition,
    StageFailure,
    StageInputs,
    StageRun,
    StageSpec,
    box_decision,
    chain,
    point_decision,
)
from kiripix.ops import (
    collision_shapes,
    contours,
    fill_polygon,
    flood_region,
    narrowest_gaps,
    open_edges,
    navigation_polygon,
    paint_stroke,
    parse_hex,
    reachable_via,
    simplify,
    snap_cell,
    srgb_to_oklab,
    split_painted,
    walkable,
    walkable_island_labels,
    walkable_islands,
    wall_off,
)
from kiripix.ops.masks import RGB, SIDES
from kiripix.ops.reach import Link
from kiripix.recipes.common import (
    box_of,
    box_params,
    padded_click,
    palette_rgb,
    whole_tiles,
    box_problem,
    check_fit,
    check_unchanged,
    click_groups,
    click_params,
    lift_call,
    read_grid,
    read_rgba,
    run_fit,
    run_source,
    runner_mask_to_target,
    source_needs_input,
    stored_image,
)
from kiripix.recipes.layers import (
    DECISIONS as LAYER_DECISIONS,
    DIFFERENCE,
    GROW,
    MIN_PIECE,
    check_layers,
    needs_input as layers_needs_input,
    run_layers,
    runner_calls as layers_runner_calls,
)
from kiripix.recipes.layers import (LAYER_ID, LAYERS_FILE, layer_file, polygon_region, read_layer_files, read_layers,
                                     read_removed)
from kiripix.recipes.kit_record import KIT_GLOB, KIT_REVIEW_REASON, kits_moved
from kiripix.recipes.looks import (
    CHECKS as LOOK_CHECKS,
    DECISIONS as LOOK_DECISIONS,
    LOOKS_DIR,
    LOOK_ID,
    PARAMS as LOOK_PARAMS,
    LOOKS_STAGE,
    check_looks,
    looks_needs_input,
    read_looks,
    run_looks,
)
from kiripix.recipes.loops import (
    CHECKS as LOOP_CHECKS,
    DECISIONS as LOOP_DECISIONS,
    LOOPS_FILE,
    LOOPS_STAGE,
    STAGE_TEXT as LOOP_TEXT,
    apply_edits as apply_loop_edits,
    check_loops,
    loops_needs_input,
    read_loops,
    run_loops,
)
from kiripix.recipes.room_normals import (
    CHECKS as NORMALS_CHECKS,
    NORMAL_FILE,
    NORMALS_STAGE,
    PARAMS as NORMALS_PARAMS,
    check_normals,
    flatten_decision,
    needs_input as normals_needs_input,
    run_normals,
    runner_calls as normals_runner_calls,
)
from kiripix.recipes.room_prompt import parse_exits, project_files as brief_project_files, render_prompt
from kiripix.recipes.room_palette import (
    after_overrides as palette_after_overrides,
    check_room_palette,
    run_room_palette,
)
from kiripix.runners import SEGMENTER

# brief


def _brief(run: StageRun) -> None:
    """Writes the brief and, when the Project has a room template, renders `prompt.txt` from it (ticket 0348)."""
    exits = parse_exits(str(run.params["exits"]), run.asset_id)
    brief = {
        "width": run.params["width"],
        "height": run.params["height"],
        "view": run.asset_params["view"],
        "mood": run.params["mood"],
        "tile": run.settings["project.tile"],
    }
    (run.output_dir / "brief.json").write_text(json.dumps(brief, indent=2) + "\n", encoding="utf-8")
    render_prompt(run, exits)


def _whole_tiles(size: int, tile: int) -> int:
    """Rounded up, so that a room asked to fill the screen still does."""
    return whole_tiles(size, tile)


def _check_brief(run: StageRun) -> list[Finding]:
    brief = json.loads((run.output_dir / "brief.json").read_text(encoding="utf-8"))
    width, height, tile = int(brief["width"]), int(brief["height"]), int(brief["tile"])
    if width % tile == 0 and height % tile == 0:
        return []
    return [
        Finding(
            code="brief.size_not_tiles",
            message=f"the brief's size {width}x{height} isn't a whole number of {tile} px tiles",
            position=Position(asset=run.asset_id, stage="brief",
                              field="stages.brief.width" if width % tile else "stages.brief.height"),
            fix=f"kiripix set {run.asset_id} brief width={_whole_tiles(width, tile)} "
                f"height={_whole_tiles(height, tile)}",
        )
    ]


# source: the Variants are src/<hash>.png, imported (or, from M4, generated); the Pick chooses one.


# source and fit: the shared work is in `kiripix.recipes.common`.


def _fit(run: StageRun) -> None:
    run_fit(run, run.upstream["source"] / "source.png")


# layers: the Plate and the foreground Layers, in `kiripix.recipes.layers`.


# masks: the Decisions replayed in order onto the Plate's size, one 1-bit PNG per painted Mask of the room's view.
#
# A `click` segments the object under it: one Runner call, and a positive click adds its result to the Mask, a negative
# click takes it away from the Mask (whatever put it there) at its place in the replay. So a new object keeps the pinned
# results of the earlier ones. The Runner works on the Source, capped; the clicks map to it through the Grid transform,
# and its Mask maps back through the same transform when the Stage replays (ADR 0004).

LAYERS_STAGE = "layers"
MASKS_STAGE = "masks"


@dataclass(frozen=True)
class _ViewMasks:
    """The room's view's Masks from `[masks.<view>]`, partitioned once."""

    painted: dict[str, str]  # name to colour, in the project file's order
    meanings: dict[str, str | None]  # each painted Mask's meaning, as the Project gives it (ticket 0345)
    derived: list[str]
    colours: list[tuple[RGB, list[str]]]  # the defined colours in order: each painted Mask's own, then the imports


def _view_masks(run: StageRun) -> _ViewMasks:
    entries: dict[str, Any] = dict(run.settings["masks"][str(run.asset_params["view"])])
    table: dict[str, list[str]] = entries.pop("import", {})
    painted = {name: str(entry["colour"]) for name, entry in entries.items() if not entry.get("derived", False)}
    meanings = {name: entries[name].get("meaning") for name in painted}
    derived = [name for name, entry in entries.items() if entry.get("derived", False)]
    colours = [(_rgb(colour), [name]) for name, colour in painted.items()]
    colours.extend((_rgb(colour), list(names)) for colour, names in table.items())
    return _ViewMasks(painted, meanings, derived, colours)


def _rgb(colour: str) -> RGB:
    entry = parse_hex(colour).entries[0]
    return entry.r, entry.g, entry.b


def _masks_needs_input(run: StageRun) -> NeedsInput | None:
    read = read_grid(run)
    undo = f"Undo it: kiripix undo {run.asset_id} {MASKS_STAGE}"
    for group in click_groups(run.decisions):
        first = group[0]
        if first.name == "box":
            problem = (box_problem(box_of(first), read[0].width, read[0].height, read[0].pad_right, read[0].pad_bottom)
                       if read is not None else None)
            if problem is not None:
                x0, y0, x1, y1 = box_of(first)
                return NeedsInput(f"the box ({x0}, {y0}) to ({x1}, {y1}) {problem}", owner_action=f"{undo}.")
            continue
        if first.name != "click":
            continue
        for decision in group:
            x, y = int(decision.data["x"]), int(decision.data["y"])
            if read is not None and not (x < read[0].width and y < read[0].height):
                return NeedsInput(f"the click at ({x}, {y}) is outside the {read[0].width}x{read[0].height} Plate",
                                  owner_action=f"{undo}.")
            if read is not None and padded_click(read[0], x, y):
                return NeedsInput(f"the click at ({x}, {y}) is in the padded strip of the fit image, which has no "
                                  "Source pixels", owner_action=f"{undo}.")
    return None


def _masks_runner_calls(run: StageRun) -> list[RunnerCall]:
    read = read_grid(run)
    source = run.upstream["source"] / "source.png"
    if read is None or not source.is_file() or _masks_needs_input(run) is not None:
        return []
    return [lift_call(group, read[0], source) for group in click_groups(run.decisions)
            if group[0].name in ("click", "box")]


def _segmented(run: StageRun, group: list[CurrentDecision]) -> np.ndarray:
    """The pinned result of a click or a box, on the target grid."""
    read = read_grid(run)
    assert read is not None  # `fit` is upstream, and built
    path = run.pinned(lift_call(group, read[0], run.upstream["source"] / "source.png"))
    with Image.open(path) as image:
        return runner_mask_to_target(image, read)


def _preview_call(run: StageRun, clicks: list[ClickPoint]) -> RunnerCall | None:
    """The call a `segment-preview` makes. Its `decisions` stay empty, since nothing was decided."""
    read = read_grid(run)
    source = run.upstream["source"] / "source.png"
    if read is None or not source.is_file():
        return None
    for x, y, _ in clicks:
        if not (x < read[0].width and y < read[0].height):
            raise StageFailure(f"the point ({x}, {y}) is outside the {read[0].width}x{read[0].height} Plate")
        if padded_click(read[0], x, y):
            raise StageFailure(f"the point ({x}, {y}) is in the padded strip of the fit image, which has no "
                               "Source pixels")
    return RunnerCall(runner=SEGMENTER, image=source, params=click_params(clicks, read[0]), decisions=[])


def _preview_box_call(run: StageRun, box: BoxCorners) -> RunnerCall | None:
    """The call a `segment-preview` of a box makes: the call a `box` Decision makes, with no `decisions`."""
    read = read_grid(run)
    source = run.upstream["source"] / "source.png"
    if read is None or not source.is_file():
        return None
    problem = box_problem(box, read[0].width, read[0].height, read[0].pad_right, read[0].pad_bottom)
    if problem is not None:
        raise StageFailure(f"the box ({box[0]}, {box[1]}) to ({box[2]}, {box[3]}) {problem}")
    return RunnerCall(runner=SEGMENTER, image=source, params=box_params(box, read[0]), decisions=[])


def _preview_to_target(run: StageRun, mask: np.ndarray) -> np.ndarray:
    read = read_grid(run)
    assert read is not None  # `_preview_call` found it
    return runner_mask_to_target(Image.fromarray(mask), read)


def _decision_mask(run: StageRun, view: _ViewMasks, name: str, decision: str) -> str:
    if name in view.painted:
        return name
    undo = f"undo it with kiripix undo {run.asset_id} {MASKS_STAGE}"
    if name in view.derived:
        raise StageFailure(f"the {decision} Decision paints '{name}', which is derived and never painted; {undo}")
    raise StageFailure(f"the {decision} Decision paints '{name}', which is not a painted Mask of the "
                       f"{run.asset_params['view']} view ({', '.join(view.painted)})", code="masks.unknown",
                       # The Owner removed the Mask: whether its painting goes too is theirs, not an agent's to undo.
                       owner_action=f"Either {undo}, or add the Mask back (kiripix masks-add {name} --colour ... "
                                    "--meaning ...).")


def _write_mask(path: Path, mask: np.ndarray) -> None:
    """A Mask as a 1-bit PNG. The Stage's output folder is swapped into place whole by core, so the write is atomic."""
    Image.fromarray(mask).save(path, format="PNG")


def _read_mask(path: Path) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("1"), dtype=np.bool_).copy()


def _flood_decision() -> DecisionSpec:
    """`point_decision` requires every property, and `tolerance` is optional: one left out is 0, as every flood was."""
    spec = point_decision("flood", "Fill the region of the Plate under this point whose colour is within `tolerance` "
                          "of the clicked pixel's (OKLab distance, 0 to 0.2; left out or 0 is exactly equal). A "
                          "painted Plate has thousands of colours, so it needs a tolerance (0.04 is a start).",
                          on_image=True, mask={"type": "string"})
    schema = spec.entry_schema
    schema["properties"]["tolerance"] = {"type": "number", "minimum": 0, "maximum": FLOOD_TOLERANCE_MAX}
    return spec


BORDER_THICKNESS = 2  # px: simplifying at the `export` Stage's default tolerance (1) keeps a wall of 1, and this has room


def _border_decision() -> DecisionSpec:
    return DecisionSpec(
        name="border",
        description=f"Wall off the room's edges: set a wall `thickness` px deep (default {BORDER_THICKNESS}, which "
                    "survives the export's simplifying at its default tolerance; a thickness over a side fills it) "
                    "along each of `sides` on a Mask, normally `solid`. It depends only on the room's size, so a "
                    "changed Plate leaves it as it is. It replays in order, so a later brush erase opens a gap in it; "
                    "an Exit needs none, since it stands on walkable ground inside the wall. A side left out stays "
                    "open (`masks.open_edge` says so, as info).",
        entry_schema={
            "type": "object",
            "properties": {
                "mask": {"type": "string"},
                "sides": {"type": "array", "items": {"enum": list(SIDES)}, "minItems": 1, "uniqueItems": True},
                "thickness": {"type": "integer", "minimum": 1, "default": BORDER_THICKNESS},
            },
            "required": ["mask", "sides"],
            "additionalProperties": False,
        },
    )


def _masks(run: StageRun) -> None:
    plate = read_rgba(run.upstream["layers"] / "plate.png")
    height, width = plate.shape[:2]
    view = _view_masks(run)
    masks = {name: np.zeros((height, width), dtype=np.bool_) for name in view.painted}
    floods: list[dict[str, Any]] = []
    for group in click_groups(run.decisions):
        decision = group[0]
        data = decision.data
        if decision.name in ("click", "box"):
            name = _decision_mask(run, view, str(data["mask"]), decision.name)
            if data["positive"]:
                masks[name] |= _segmented(run, group)
            else:
                masks[name] &= ~_segmented(run, group)
        elif decision.name == "flood":
            name = _decision_mask(run, view, str(data["mask"]), "flood")
            try:
                region = flood_region(plate, int(data["x"]), int(data["y"]), float(data.get("tolerance", 0)))
            except ValueError as error:
                raise StageFailure(str(error)) from None
            masks[name] |= region
            floods.append({"mask": name, "x": int(data["x"]), "y": int(data["y"]),
                           "tolerance": float(data.get("tolerance", 0)), "pixels": int(region.sum())})
        elif decision.name == "brush":
            name = _decision_mask(run, view, str(data["mask"]), "brush")
            masks[name] = paint_stroke(masks[name], [(int(x), int(y)) for x, y in data["points"]],
                                       int(data["radius"]), erase=bool(data["erase"]))
        elif decision.name == "polygon":
            name = _decision_mask(run, view, str(data["mask"]), "polygon")
            masks[name] = fill_polygon(masks[name], [(int(x), int(y)) for x, y in data["points"]],
                                       erase=bool(data["erase"]))
        elif decision.name == "border":
            name = _decision_mask(run, view, str(data["mask"]), "border")
            masks[name] = wall_off(masks[name], [str(side) for side in data["sides"]],
                                   int(data.get("thickness", BORDER_THICKNESS)))
        elif decision.name == "import":
            masks.update(_split_import(run, view, str(data["png"]), (width, height)))
    (run.output_dir / FLOODS_FILE).write_text(json.dumps(floods, indent=1) + "\n", encoding="utf-8")
    cell = int(run.params["snap_cell"])
    read = read_grid(run)
    strip = np.zeros((height, width), dtype=np.bool_)  # the padded cells `fit` added: solid, derived from grid.json
    if read is not None:
        strip[:, read[0].cells_x:] = True
        strip[read[0].cells_y:, :] = True
    for name, mask in masks.items():
        written = snap_cell(mask, cell) if cell > 1 else mask
        _write_mask(run.output_dir / f"{name}.png", written | strip if name == "solid" else written)


def _split_import(run: StageRun, view: _ViewMasks, png_hash: str,
                  size: tuple[int, int]) -> dict[str, np.ndarray]:
    """The Masks of a painted image: each Mask the colour table names is replaced by what the image paints in it."""
    path = stored_image(run, png_hash)
    if not path.is_file():
        raise StageFailure(f"the import Decision names {path.relative_to(run.asset_dir).as_posix()}, which is "
                           f"missing; undo it with kiripix undo {run.asset_id} {MASKS_STAGE}")
    check_unchanged(path, png_hash)
    image = read_rgba(path)
    if image.shape[1] > size[0] or image.shape[0] > size[1]:
        raise StageFailure(f"the imported image is {image.shape[1]}x{image.shape[0]} but the Plate is "
                           f"{size[0]}x{size[1]}; paint it at the Plate's size")
    try:
        split = split_painted(image, view.colours)
    except ValueError as error:
        raise StageFailure(f"the imported image {path.name}: {error}") from None
    result = {}
    for name, mask in split.items():
        if name in view.painted:
            full = np.zeros((size[1], size[0]), dtype=np.bool_)  # an image smaller than the Plate (the fit before it was
            full[:mask.shape[0], :mask.shape[1]] = mask           # padded) is "off" right and bottom: coordinates kept
            result[name] = full
    return result


# A flood that fills fewer pixels than this is probably a miss on painted art, which has no two equal colours.
FLOOD_MIN_PIXELS = 16
FLOOD_TOLERANCE_MAX = 0.2
FLOODS_FILE = "floods.json"


def _flood_findings(run: StageRun) -> list[Finding]:
    path = run.output_dir / FLOODS_FILE
    if not path.is_file():
        return []
    findings = []
    for flood in json.loads(path.read_text(encoding="utf-8")):
        if flood["pixels"] >= FLOOD_MIN_PIXELS:
            continue
        findings.append(
            Finding(
                code="mask.flood_filled_almost_nothing",
                severity="warning",
                message=f"the flood at ({flood['x']}, {flood['y']}) into {flood['mask']} filled {flood['pixels']} px "
                        f"at a tolerance of {flood['tolerance']:g}",
                position=Position(asset=run.asset_id, stage=MASKS_STAGE, x=flood["x"], y=flood["y"]),
                owner_action=f"Undo it and flood again with a `tolerance` (0 to {FLOOD_TOLERANCE_MAX:g}, in OKLab "
                             f"distance; try 0.04) in the decision, or paint the region with the brush "
                             f"(kiripix decide {run.asset_id} {MASKS_STAGE} --help).",
            )
        )
    return findings


def _open_edge_findings(run: StageRun) -> list[Finding]:
    """Info: a room edge the Body can walk off, since no wall of `solid` or `pit` lies along all of it. Silent when
    neither is painted."""
    solid = run.output_dir / "solid.png"
    if not solid.is_file():
        return []
    blocked = _read_mask(solid)
    pit = run.output_dir / "pit.png"
    if pit.is_file():
        blocked = blocked | _read_mask(pit)
    if not blocked.any():
        return []  # nothing painted: `mask.none_painted` says so already, and four open edges would only repeat it
    height, width = blocked.shape
    findings = []
    for side, (first, last) in open_edges(blocked).items():
        along = last - first + 1
        box = {"top": (first, 0, along, 1), "bottom": (first, height - 1, along, 1),
               "left": (0, first, 1, along), "right": (width - 1, first, 1, along)}[side]
        decision = {"decision": "border", "data": {"mask": "solid", "sides": [side]}}
        findings.append(
            Finding(
                code="masks.open_edge",
                severity="info",
                message=f"the {side} edge of the room has no wall along {along} px of it, so the Body can walk off it",
                position=Position(asset=run.asset_id, stage=MASKS_STAGE, x=box[0], y=box[1], width=box[2], height=box[3]),
                fix=f"kiripix decide {run.asset_id} {MASKS_STAGE} --decision '{json.dumps(decision)}'",
            )
        )
    return findings


def _check_masks(run: StageRun) -> list[Finding]:
    findings = _flood_findings(run) + _open_edge_findings(run)
    names = []
    painted = False
    for path in sorted(run.output_dir.glob("*.png")):
        names.append(path.stem)
        with Image.open(path) as image:  # opened once: its mode, and whether any pixel is set
            mode = image.mode
            painted = painted or bool(np.asarray(image.convert("1")).any())
        if mode != "1":
            findings.append(
                Finding(
                    code="mask.not_binary",
                    message=f"the Mask {path.stem} is a {mode} image, not a 1-bit one",
                    position=Position(asset=run.asset_id, stage=MASKS_STAGE, file=path.name),
                    fix=f"kiripix run {run.asset_id} {MASKS_STAGE} --force",
                )
            )
    if not painted:
        paint = "solid" if "solid" in names else (names[0] if names else "solid")
        findings.append(
            Finding(
                code="mask.none_painted",
                severity="info",
                message=f"no Mask is painted yet, so nothing blocks movement ({run.asset_id} masks is empty)",
                position=Position(asset=run.asset_id, stage=MASKS_STAGE),
                owner_action=f"Paint the {paint} Mask: flood a region, brush it, or import a painted image "
                             f"(kiripix decide {run.asset_id} {MASKS_STAGE} --help).",
            )
        )
    return findings


# palette: the whole composite mapped once to the palette (ADR 0004), then orphan pixels removed; each Layer is that image
# cut by its alpha, after the Overrides. The work is in `kiripix.recipes.room_palette`.


# place: the `marker` Decisions replayed into markers.json, and walkable derived from `solid` and the Body's footprint.

_MARKER_ID = "^[a-z0-9_]+(\\.[a-z0-9_]+)*$"
# Each Marker type's own fields, and the JSON Schema of each: a type requires its own and refuses the others'.
_MARKER_FIELDS: dict[str, dict[str, dict[str, Any]]] = {
    "exit": {
        "target_room": {"type": "string", "pattern": "^room\\.[a-z0-9_]+$"},
        "target_exit": {"type": "string", "pattern": _MARKER_ID},
        "one_way": {"type": "boolean"},
    },
    "spawn": {},
    "interactable": {},
    "light": {
        "colour": {"type": "string", "pattern": "^#[0-9A-Fa-f]{6}$"},
        "radius": {"type": "number", "exclusiveMinimum": 0},
        "energy": {"type": "number", "minimum": 0},
    },
    # An emitter (ticket 0185): the game fills it with its own particles. `shape`, `direction` and `colours` are optional.
    "emitter": {
        "name": {"type": "string", "minLength": 1},
        "shape": {"oneOf": [
            {"type": "object", "properties": {"type": {"const": "point"}}, "required": ["type"],
             "additionalProperties": False},
            {"type": "object",
             "properties": {"type": {"enum": ["line", "box"]}, "x2": {"type": "integer", "minimum": 0},
                            "y2": {"type": "integer", "minimum": 0}},
             "required": ["type", "x2", "y2"], "additionalProperties": False},
            {"type": "object",
             "properties": {"type": {"const": "polygon"},
                            "points": {"type": "array", "minItems": 3,
                                       "items": {"type": "array", "minItems": 2, "maxItems": 2,
                                                 "items": {"type": "integer", "minimum": 0}}}},
             "required": ["type", "points"], "additionalProperties": False},
        ]},
        "direction": {"type": "object",
                      "properties": {"x": {"type": "integer", "minimum": 0}, "y": {"type": "integer", "minimum": 0}},
                      "required": ["x", "y"], "additionalProperties": False},
        "colours": {"type": "array", "minItems": 1, "maxItems": 16,
                    "items": {"type": "string", "pattern": "^#[0-9A-Fa-f]{6}$"}},
    },
    "ysort": {
        "layer": {"type": "string", "pattern": LAYER_ID},
        "x2": {"type": "integer", "minimum": 0},
        "y2": {"type": "integer", "minimum": 0},
    },
    # A box on the room (ticket 0137): (x, y) to (x2, y2), corners inclusive; `cell` and `walkable` are optional.
    "area": {
        "x2": {"type": "integer", "minimum": 0},
        "y2": {"type": "integer", "minimum": 0},
        "cell": {"type": "integer", "minimum": 1},
        "walkable": {"type": "boolean"},
    },
}
_OPTIONAL_FIELDS = {"exit": ("one_way",), "area": ("cell", "walkable"), "emitter": ("shape", "direction", "colours")}  # the rest of a type's own fields are required
_ON_WALKABLE = ("exit", "spawn")


def _shape_problem(name: str, x: int, y: int, shape: dict[str, Any]) -> str | None:
    """What is wrong with an emitter's `shape` drawn from (x, y), or None. Used by the Decision and by the Check."""
    kind = shape.get("type")
    if kind == "polygon":
        points = shape.get("points") or []
        return None if len(points) >= 3 else (f"the polygon of the emitter '{name}' has {len(points)} points; it needs "
                                              "at least three")
    if kind not in ("line", "box"):
        return None
    x2, y2 = int(shape["x2"]), int(shape["y2"])
    if kind == "line" and (x2, y2) == (x, y):
        return f"the line of the emitter '{name}' has no length: its end (x2 {x2}, y2 {y2}) is its start (x {x}, y {y})"
    if kind == "box" and x2 < x:
        return f"the box of the emitter '{name}' has its corner (x2 {x2}) left of its corner (x {x}); give (x, y) as " \
               "the top-left corner and (x2, y2) as the bottom-right"
    if kind == "box" and y2 < y:
        return f"the box of the emitter '{name}' has its corner (y2 {y2}) above its corner (y {y}); give (x, y) as " \
               "the top-left corner and (x2, y2) as the bottom-right"
    return None


def _marker_problem(data: dict[str, Any]) -> str | None:
    """What the schema can't say: an area's corners are top-left then bottom-right, and an emitter's shape has a size."""
    if data.get("type") == "emitter" and data.get("shape") is not None:
        return _shape_problem(str(data["id"]), int(data["x"]), int(data["y"]), data["shape"])
    if data.get("type") != "area":
        return None
    x, y, x2, y2 = int(data["x"]), int(data["y"]), int(data["x2"]), int(data["y2"])
    if x2 < x:
        return f"the area '{data['id']}' has its corner (x2 {x2}) left of its corner (x {x}); give (x, y) as the " \
               "top-left corner and (x2, y2) as the bottom-right"
    if y2 < y:
        return f"the area '{data['id']}' has its corner (y2 {y2}) above its corner (y {y}); give (x, y) as the " \
               "top-left corner and (x2, y2) as the bottom-right"
    return None


def _marker_decision() -> DecisionSpec:
    point = {"type": "integer", "minimum": 0}
    fields = {name: schema for own in _MARKER_FIELDS.values() for name, schema in own.items()}
    owners: dict[str, list[str]] = {}
    for marker_type, own in _MARKER_FIELDS.items():
        for name in own:
            owners.setdefault(name, []).append(marker_type)
    return DecisionSpec(
        name="marker",
        description="Place a Marker at a target pixel. A Marker with the same ID and type moves it. An Exit also takes "
                    "target_room and target_exit (where the player arrives), and `one_way` (default false) when no return is "
                    "meant, so the target Exit needn't point back; a light colour, radius and energy; an emitter name; and a y-sort "
                    "line runs from (x, y) to (x2, y2) and sorts the Layer it names (a sloped line sorts at its mean y). "
                    "An `area` is a box from (x, y), its top-left, to (x2, y2), its bottom-right, corners included; a "
                    "room holds any number, each with its own ID, and Kiripix reads nothing into an ID's prefix (the "
                    "game does). With `cell` (px) its edges snap outward to multiples of `cell` from the room's "
                    "top-left, and `place` reports cells the Masks half-block (`area.ambiguous_cells`). Set "
                    "`walkable` true on an area that is for standing in, such as a battle area: `place` then checks "
                    "that it holds walkable ground (`area.no_walkable`) and `reach` that the Body can get there "
                    "(`area.not_reached`). Left out, `walkable` is false, and an area over a wall, a fence or an "
                    "Exit's trigger box has no finding. An `emitter` may also have a `shape` (the area the game "
                    "fills with particles, in target px: {\"type\": \"point\"} by default, a line or a box from "
                    "(x, y) to (x2, y2), or a polygon of at least three `points`), a `direction` (a second point: the "
                    "arrow from the emitter to it is where the particles go, and its length is how far) and `colours` "
                    "(at most 16 hex colours, each on the Project palette). The `colours` are what the game draws: "
                    "opaque, exactly these. Choose them from the room around the emitter, so the particles belong to "
                    "the painting. The game's particle kind, count and seed stay in its data; Kiripix gives an emitter "
                    "no meaning. A light, an emitter or an interactable may name a `look` (a built Look's ID): it then "
                    "belongs to that Look and the game shows it with the Look (ADR 0013). A new Decision with the same "
                    "ID and type moves a Marker into or out of a Look; IDs stay one set over the room and its Looks.",
        entry_schema={
            "type": "object",
            "properties": {
                "id": {"type": "string", "pattern": _MARKER_ID},
                "type": {"enum": list(_MARKER_FIELDS)},
                "x": point,
                "y": point,
                "look": {"type": "string", "pattern": LOOK_ID},
                **fields,
            },
            "required": ["id", "type", "x", "y"],
            "additionalProperties": False,
            "allOf": [
                *[
                    {
                        "if": {"properties": {"type": {"const": marker_type}}, "required": ["type"]},
                        "then": {"required": [n for n in own if n not in _OPTIONAL_FIELDS.get(marker_type, ())]},
                    }
                    for marker_type, own in _MARKER_FIELDS.items() if own
                ],
                # a field of a type is refused on every other type (`x2` and `y2` belong to two)
                *[
                    {
                        "if": {"properties": {"type": {"enum": types}}, "required": ["type"]},
                        "else": {"properties": {name: False}},
                    }
                    for name, types in owners.items()
                ],
            ],
        },
        problem=_marker_problem,
    )


def _no_walking(run: StageRun, solid_file: Path | None = None) -> np.ndarray:
    """Where the Body can't walk: `solid` (a Look's own, with `solid_file`), and `pit` where the project defines it."""
    solid = _read_mask(solid_file or run.upstream[MASKS_STAGE] / "solid.png")
    pit = run.upstream[MASKS_STAGE] / "pit.png"
    return solid | _read_mask(pit) if pit.is_file() else solid


def _snapped(data: dict[str, Any]) -> dict[str, Any]:
    """An area with a `cell` has its box widened outward to whole cells from the room's top-left corner; `walkable` is
    written out whatever the Decision left to its default, so a reader needs no default."""
    data = {**data, "look": data.get("look")}  # a Look's ID or null, always written (markers.json schema 3)
    if data["type"] == "emitter":  # the optional fields are written out, `null` when unset, so a reader needs no default
        return {**data, "shape": data.get("shape"), "direction": data.get("direction"), "colours": data.get("colours")}
    if data["type"] == "exit":  # written out, `false` when unset, so a reader needs no default (markers.json schema 4)
        return {**data, "one_way": bool(data.get("one_way", False))}
    if data["type"] != "area":
        return data
    area = {**data, "walkable": bool(data.get("walkable", False))}
    cell = area.get("cell")
    if cell is not None:
        cell = int(cell)
        area["x"], area["y"] = int(area["x"]) // cell * cell, int(area["y"]) // cell * cell
        area["x2"], area["y2"] = (int(area["x2"]) // cell + 1) * cell - 1, (int(area["y2"]) // cell + 1) * cell - 1
    return area


def _current_markers(decisions: tuple[CurrentDecision, ...]) -> list[dict[str, Any]]:
    """The Markers the `marker` Decisions placed, in order of first placing; a `remove` takes away every Marker of its ID
    placed before it, and a later `marker` of that ID places it afresh (ticket 0417)."""
    markers: dict[tuple[str, str], dict[str, Any]] = {}
    for decision in decisions:
        if decision.name == "marker":
            markers[str(decision.data["id"]), str(decision.data["type"])] = _snapped(decision.data)  # a move keeps its first place
        elif decision.name == "remove":
            markers = {key: marker for key, marker in markers.items() if key[0] != decision.data["id"]}
    return list(markers.values())


def _place_needs_input(run: StageRun) -> NeedsInput | None:
    """A `remove` of a Marker ID no earlier `marker` Decision placed (or a remove of it already took away)."""
    placed: set[str] = set()
    for decision in run.decisions:
        if decision.name == "marker":
            placed.add(str(decision.data["id"]))
        elif decision.name == "remove":
            marker_id = str(decision.data["id"])
            if marker_id not in placed:
                return NeedsInput(f"the remove of {marker_id} comes before any Marker {marker_id} was placed",
                                  owner_action=f"Undo it: kiripix undo {run.asset_id} place.")
            placed.discard(marker_id)
    return None


_LINK_KIND = "^[a-z][a-z0-9_]*$"


def _link_decision() -> DecisionSpec:
    end = {"type": "array", "minItems": 2, "maxItems": 2, "items": {"type": "integer", "minimum": 0}}
    return DecisionSpec(
        name="link",
        description="Place a Link: a Marker with two ends on this Room, where an actor crosses by a scripted move. `from` "
                    "and `to` are points [x, y] in target pixels. `kind` is free text in snake_case, such as hop, climb "
                    "or jump; Kiripix reads no meaning into it (the game does). `two_way` (default true) says the move "
                    "can be made from `to` back to `from`; false makes it one way, from `from` to `to`. The ID is "
                    "unique among the room's Markers, and a Link with the same ID moves it. Each end must be inside "
                    "the room and on walkable ground (`link.outside`, `link.not_walkable`).",
        entry_schema={
            "type": "object",
            "properties": {
                "id": {"type": "string", "pattern": _MARKER_ID},
                "from": end,
                "to": end,
                "kind": {"type": "string", "pattern": _LINK_KIND},
                "two_way": {"type": "boolean"},
            },
            "required": ["id", "from", "to", "kind"],
            "additionalProperties": False,
        },
    )


def _current_links(decisions: tuple[CurrentDecision, ...]) -> list[dict[str, Any]]:
    """The Links the `link` Decisions place, `two_way` written out so a reader needs no default."""
    links: dict[str, dict[str, Any]] = {}
    for decision in decisions:
        if decision.name == "link":
            data = decision.data
            links[str(data["id"])] = {"id": data["id"], "from": list(data["from"]), "to": list(data["to"]),
                                      "kind": data["kind"], "two_way": bool(data.get("two_way", True))}
    return list(links.values())


def _markers_and_links(decisions: tuple[CurrentDecision, ...]) -> list[dict[str, Any]]:
    """For `show` and the freeze: the Markers, then each Link as a Marker of type `link`."""
    return [*_current_markers(decisions), *({"type": "link", **link} for link in _current_links(decisions))]


def _marker_remove_decision() -> DecisionSpec:
    return DecisionSpec(
        name="remove",
        description="Take a Marker away: every Marker of this ID placed before it, of any type. A later marker "
                    "Decision of the ID places it afresh, and undo brings it back. For a y-sort line whose Layer was "
                    "removed (`marker.ysort_no_layer`) or any Marker no longer wanted. Refused for a Marker already "
                    "exported to the game (its ID is frozen); a y-sort line makes no node, so its ID never is.",
        entry_schema={
            "type": "object",
            "properties": {"id": {"type": "string", "pattern": _MARKER_ID}},
            "required": ["id"],
            "additionalProperties": False,
        },
    )


def _above_decision() -> DecisionSpec:
    return DecisionSpec(
        name="above",
        description="Put a Layer always above the Body (above true), or take that back (above false). A Layer that is "
                    "always above needs no y-sort line, and its sort position is none. The latest Decision on a Layer "
                    "counts.",
        entry_schema={
            "type": "object",
            "properties": {"layer": {"type": "string", "pattern": LAYER_ID}, "above": {"type": "boolean"}},
            "required": ["layer", "above"],
            "additionalProperties": False,
        },
    )


def _sort_positions(decisions: tuple[CurrentDecision, ...], layers: list[str] | None = None,
                    removed: list[str] | None = None) -> list[SortPosition]:
    """Each Layer's sort position (see `SortPosition`): the first y-sort line placed on it, its `y` the line's mean y
    rounded half up, `(y + y2 + 1) // 2`, unless an `above` Decision puts it always above. With `layers` (the built
    Layers) every one is listed, in their order, with `y` None when it has neither line nor flag, then any other Layer a
    line or flag names; without it only Layers a line or flag names are listed (`show`, before any build). A line or
    flag naming a `removed` Layer (ticket 0091) counts for nothing.
    """
    gone = set(removed or [])
    flags: dict[str, bool] = {}
    for decision in decisions:
        if decision.name == "above" and decision.data["layer"] not in gone:
            flags[str(decision.data["layer"])] = bool(decision.data["above"])  # the latest counts
    lines: dict[str, dict[str, Any]] = {}
    for marker in _current_markers(decisions):
        if marker["type"] == "ysort" and "layer" in marker and marker["layer"] not in gone:
            lines.setdefault(str(marker["layer"]), marker)
    named = list(dict.fromkeys([*lines, *(layer for layer, above in flags.items() if above)]))
    order = list(dict.fromkeys([*(layers or []), *named]))
    positions = []
    for layer in order:
        line = lines.get(layer)
        above = flags.get(layer, False)
        if above or line is None:
            positions.append(SortPosition(layer=layer, above=above, marker=None, y=None, slope=0))
        else:
            y1, y2 = int(line["y"]), int(line["y2"])
            positions.append(SortPosition(layer=layer, above=False, marker=str(line["id"]), y=(y1 + y2 + 1) // 2,
                                          slope=abs(y2 - y1)))
    return positions


def _ysort_line(layer: str, left: int, right: int, bottom: int) -> dict[str, Any]:
    """A y-sort line along a Layer's lowest row, from its left to its right column: `data` for a `marker` Decision."""
    return {"id": f"ysort.{layer}", "type": "ysort", "layer": layer, "x": left, "y": bottom, "x2": right, "y2": bottom}


def _built_layers(run: StageRun) -> list[str]:
    layers_dir = run.upstream[LAYERS_STAGE]
    if not (layers_dir / LAYERS_FILE).is_file():
        return []
    return [str(entry["id"]) for entry in read_layers(layers_dir, run.asset_id)]


def _removed_layers(run: StageRun) -> list[str]:
    layers_dir = run.upstream[LAYERS_STAGE]
    return read_removed(layers_dir) if (layers_dir / LAYERS_FILE).is_file() else []


MARKERS_FILE = "markers.json"
LOOKS_FOLDER = "looks"  # in `place`'s output: `looks/<look>/walkable.png` and `clear.png`, per Look with its own `solid`
MARKERS_SCHEMA_VERSION = 4  # 1: `sort`, each Layer's sort position, beside `markers` (ticket 0046); 2: `links` (0265);
# 3: each Marker has `look`, a Look's ID or null (ticket 0314); 4: each Exit has `one_way` (0352)


def _read_markers_file(place_dir: Path, asset: str) -> dict[str, Any]:
    """A built `markers.json`. An older file is refused, naming the rebuild."""
    built: dict[str, Any] = json.loads((place_dir / MARKERS_FILE).read_text(encoding="utf-8"))
    version = built.get("schema_version")
    if version != MARKERS_SCHEMA_VERSION:
        raise StageFailure(f"{MARKERS_FILE} has schema_version {version}; this Kiripix reads "
                           f"{MARKERS_SCHEMA_VERSION}. Rebuild it: kiripix run {asset} place")
    return built


def _read_placed(place_dir: Path, asset: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[SortPosition]]:
    """The Markers, Links and sort positions a built `markers.json` holds."""
    built = _read_markers_file(place_dir, asset)
    markers: list[dict[str, Any]] = built["markers"]
    links: list[dict[str, Any]] = built["links"]
    return markers, links, [SortPosition.model_validate(entry) for entry in built["sort"]]


def _read_markers(place_dir: Path, asset: str) -> tuple[list[dict[str, Any]], list[SortPosition]]:
    """The Markers and sort positions a built `markers.json` holds."""
    markers, _, sort = _read_placed(place_dir, asset)
    return markers, sort


def _placed_markers(run: StageRun, layers: list[str]) -> list[dict[str, Any]]:
    """The current Markers, less each y-sort line naming a Layer the built `layers` output doesn't have (a removed one,
    ticket 0417): it sorts nothing, so it isn't written or exported. A line is kept by its Layer's ID, not by one lift of
    it, so a Layer lifted again under the same ID is sorted by its line again."""
    built = set(layers)
    return [marker for marker in _current_markers(run.decisions)
            if marker["type"] != "ysort" or "layer" not in marker or marker["layer"] in built]


def _place(run: StageRun) -> None:
    layers = _built_layers(run)
    sort = _sort_positions(run.decisions, layers, _removed_layers(run))
    built = {"schema_version": MARKERS_SCHEMA_VERSION, "markers": _placed_markers(run, layers),
             "links": _current_links(run.decisions), "sort": [position.model_dump() for position in sort]}
    (run.output_dir / MARKERS_FILE).write_text(json.dumps(built, indent=2) + "\n", encoding="utf-8")
    if "walkable" not in _view_masks(run).derived:
        return  # the side view's reachability is over platforms (not planned yet)
    path = run.upstream[MASKS_STAGE] / "solid.png"
    if not path.is_file():
        raise StageFailure(f"walkable is derived from the 'solid' Mask, and the {run.asset_params['view']} view "
                           "doesn't define one; add it under [masks] in kiripix.toml")
    width, height = run.settings["body"]["size"]
    footprint = (int(width), int(height))
    _write_mask(run.output_dir / "walkable.png", walkable(_no_walking(run), footprint))
    # Where a dash may pass: only `solid` stops it. The walk test reads it, as `reach` works it out.
    _write_mask(run.output_dir / "clear.png", walkable(_read_mask(path), footprint))
    # Each Look with its own `solid`: its walkable and clear, derived from that `solid` and the room's `pit` (ADR 0013)
    looks_dir = run.upstream[LOOKS_STAGE]
    for look in read_looks(looks_dir, run.asset_id):
        if not look["solid"]:
            continue
        run.check_cancel()
        own = looks_dir / str(look["solid"])
        folder = run.output_dir / LOOKS_FOLDER / str(look["id"])
        folder.mkdir(parents=True, exist_ok=True)
        _write_mask(folder / "walkable.png", walkable(_no_walking(run, own), footprint))
        _write_mask(folder / "clear.png", walkable(_read_mask(own), footprint))


def _check_sort(run: StageRun, markers: list[dict[str, Any]], sort: list[SortPosition]) -> list[Finding]:
    asset = run.asset_id
    layers = _built_layers(run)
    tile = float(run.settings["project.tile"])
    findings = []
    removed = set(_removed_layers(run))
    lines = [m for m in markers if m["type"] == "ysort" and m.get("layer") not in removed]
    for marker in lines:
        at = Position(asset=asset, stage="place", x=int(marker["x"]), y=int(marker["y"]))
        if "layer" not in marker:
            findings.append(Finding(
                code="ysort.no_layer",
                severity="warning",
                message=f"the ysort '{marker['id']}' sorts no Layer, so it does nothing",
                position=at,
                owner_action=f"Place {marker['id']} again with the Layer it sorts: a marker Decision of the same ID with "
                             "a layer.",
            ))
        elif abs(int(marker["y2"]) - int(marker["y"])) > tile / 2:
            findings.append(Finding(
                code="ysort.sloped",
                severity="warning",
                message=f"the ysort '{marker['id']}' for {marker['layer']} has ends {abs(int(marker['y2']) - int(marker['y']))}"
                        f" px apart in y, more than half a tile ({tile / 2:g} px); it sorts at its mean y",
                position=at,
                owner_action=f"Level {marker['id']} if the whole of {marker['layer']} should sort at one line, or leave it.",
            ))
    for marker in _current_markers(run.decisions):  # dropped from markers.json; said here until it's placed again
        if marker["type"] == "ysort" and marker.get("layer") in removed:
            findings.append(Finding(
                code="marker.ysort_no_layer",
                severity="warning",
                message=f"the ysort '{marker['id']}' names the Layer '{marker['layer']}', which was removed, so it sorts "
                        "nothing and isn't exported",
                position=Position(asset=asset, stage="place", x=int(marker["x"]), y=int(marker["y"])),
                owner_action=f"Place {marker['id']} for the Layer's new ID (a marker Decision of the same ID with that "
                             f"layer; `kiripix probe layer-stats {asset}` gives a ready line), or let it go: kiripix "
                             f"decide {asset} place --decision "
                             f"'{json.dumps({'decision': 'remove', 'data': {'id': marker['id']}})}'",
            ))
    sorted_by = {position.layer: position.marker for position in sort}
    for marker in lines:
        if sorted_by.get(str(marker.get("layer"))) not in (None, marker["id"]):
            findings.append(Finding(
                code="ysort.extra_line",
                severity="warning",
                message=f"the ysort '{marker['id']}' is a second line for {marker['layer']}, and only the first line "
                        "placed on a Layer sorts it, so it does nothing",
                position=Position(asset=asset, stage="place", x=int(marker["x"]), y=int(marker["y"])),
                owner_action=f"Keep one y-sort line for {marker['layer']}: undo {marker['id']} (kiripix undo {asset} "
                             "place), or move the first line with a marker Decision of its ID.",
            ))
    for entry in sort:
        layer = entry.layer
        if layer not in layers:
            findings.append(Finding(
                code="ysort.unknown_layer",
                message=f"a y-sort line or flag names the Layer '{layer}', and the room has no such Layer",
                position=Position(asset=asset, stage="place"),
                owner_action=f"Name a Layer the room has ({', '.join(layers) or 'none yet'}) with a new marker or above "
                             f"Decision, or undo it (kiripix undo {asset} place).",
            ))
        elif entry.y is None and not entry.above:
            example = json.dumps({"decision": "above", "data": {"layer": layer, "above": True}})
            findings.append(Finding(
                code="layer.no_ysort",
                message=f"the Layer '{layer}' has no y-sort line and isn't always above",
                position=Position(asset=asset, stage="place", file=layer_file(layer)),
                owner_action=f"Place a ysort Marker with layer {layer}, or mark it always above: kiripix decide {asset} "
                             f"place --decision '{example}'",
            ))
    return findings


def _check_place(run: StageRun) -> list[Finding]:
    markers, links, sort = _read_placed(run.output_dir, run.asset_id)
    asset = run.asset_id
    findings = _check_sort(run, markers, sort)
    seen: dict[str, str] = {}

    def position(marker: dict[str, Any]) -> Position:
        return Position(asset=asset, stage="place", x=int(marker["x"]), y=int(marker["y"]))

    for marker in markers:
        marker_id, marker_type = str(marker["id"]), str(marker["type"])
        if marker_id in seen:
            findings.append(
                Finding(
                    code="marker.duplicate_id",
                    message=f"the {marker_type} '{marker_id}' has the same ID as the {seen[marker_id]} '{marker_id}'",
                    position=position(marker),
                    owner_action=f"Keep one Marker with the ID {marker_id}: undo the other "
                                 f"(kiripix undo {asset} place) and place it under a new ID.",
                )
            )
        seen.setdefault(marker_id, marker_type)
    findings += _check_marker_looks(run, markers)
    path = run.output_dir / "walkable.png"
    if path.is_file():
        ground = _read_mask(path)
        for marker in markers:
            x, y = int(marker["x"]), int(marker["y"])
            inside = y < ground.shape[0] and x < ground.shape[1]
            if marker["type"] in _ON_WALKABLE and not (inside and ground[y, x]):
                findings.append(
                    Finding(
                        code="marker.not_walkable",
                        message=f"the {marker['type']} '{marker['id']}' at ({x}, {y}) is not on walkable ground: the "
                                "Body's footprint doesn't fit there",
                        position=position(marker),
                        owner_action=f"Move {marker['id']} onto walkable ground with a new marker Decision of the same "
                                     "ID, or edit the solid Mask under it.",
                    )
                )
    findings += _check_emitters(run, [m for m in markers if m["type"] == "emitter"])
    for link in links:
        if str(link["id"]) in seen:
            x, y = link["from"]
            findings.append(Finding(
                code="marker.duplicate_id",
                message=f"the link '{link['id']}' has the same ID as the {seen[str(link['id'])]} '{link['id']}'",
                position=Position(asset=asset, stage="place", x=int(x), y=int(y)),
                owner_action=f"Keep one Marker with the ID {link['id']}: undo the other "
                             f"(kiripix undo {asset} place) and place it under a new ID.",
            ))
    findings += _check_links(run, links)
    return findings + _check_areas(run, [m for m in markers if m["type"] == "area"])


LOOK_MARKER_TYPES = ("light", "emitter", "interactable")  # the Marker types that may name a `look` (ADR 0013)


def look_marker_problem(marker_type: str, look: str | None, built: set[str]) -> tuple[str, str] | None:
    """Why a Marker may not name this `look`, as (finding code, message), or None. `built` is the room's Look IDs."""
    if look is None:
        return None
    if marker_type not in LOOK_MARKER_TYPES:
        return ("marker.look_type", f"a {marker_type} can't name a Look: only a light, an emitter or an interactable can "
                                    f"(it names '{look}')")
    if look not in built:
        return ("marker.unknown_look", f"the Look '{look}' is not built: the room has "
                                       f"{', '.join(sorted(built)) or 'no Looks'}")
    return None


def _check_marker_looks(run: StageRun, markers: list[dict[str, Any]]) -> list[Finding]:
    """`marker.look_type` and `marker.unknown_look` (errors): a Marker's `look`, which `decide` refuses first, so these
    catch a Look whose pick was undone later."""
    named = [m for m in markers if m.get("look") is not None]
    if not named:
        return []
    built = {str(look["id"]) for look in read_looks(run.upstream[LOOKS_STAGE], run.asset_id)}
    findings = []
    for marker in named:
        problem = look_marker_problem(str(marker["type"]), str(marker["look"]), built)
        if problem is None:
            continue
        code, message = problem
        findings.append(Finding(
            code=code,
            message=f"the {marker['type']} '{marker['id']}': {message}",
            position=Position(asset=run.asset_id, stage="place", x=int(marker["x"]), y=int(marker["y"])),
            owner_action=f"Place {marker['id']} again with a `look` that is a built Look and a light, an emitter or an "
                         f"interactable (a marker Decision of the same ID, left without `look` for the room's own), or "
                         f"undo it (kiripix undo {run.asset_id} place)."))
    return findings


def _check_links(run: StageRun, links: list[dict[str, Any]]) -> list[Finding]:
    """`link.outside`, `link.not_walkable` (each end named) and `link.same_place` (ends under a tile apart)."""
    if not links:
        return []
    asset = run.asset_id
    size = _room_size(run)
    path = run.output_dir / "walkable.png"
    ground = _read_mask(path) if path.is_file() else None
    tile = float(run.settings["project.tile"])
    findings = []
    for link in links:
        name = str(link["id"])
        ends = {"from": (int(link["from"][0]), int(link["from"][1])), "to": (int(link["to"][0]), int(link["to"][1]))}
        for end, (x, y) in ends.items():
            at = Position(asset=asset, stage="place", x=x, y=y)
            if size is not None and (x >= size[0] or y >= size[1]):
                findings.append(Finding(
                    code="link.outside",
                    message=f"the `{end}` end of the link '{name}' at ({x}, {y}) is outside the {size[0]}x{size[1]} room",
                    position=at,
                    owner_action=f"Place {name} again with its `{end}` end within (0, 0) to ({size[0] - 1}, "
                                 f"{size[1] - 1}): a link Decision of the same ID.",
                ))
            elif ground is not None and (y >= ground.shape[0] or x >= ground.shape[1] or not ground[y, x]):
                findings.append(Finding(
                    code="link.not_walkable",
                    message=f"the `{end}` end of the link '{name}' at ({x}, {y}) is not on walkable ground: the Body's "
                            "footprint doesn't fit there",
                    position=at,
                    owner_action=f"Move the `{end}` end of {name} onto walkable ground with a link Decision of the same "
                                 "ID, or edit the solid Mask under it.",
                ))
        (fx, fy), (tx, ty) = ends["from"], ends["to"]
        if ((fx - tx) ** 2 + (fy - ty) ** 2) ** 0.5 < tile:
            findings.append(Finding(
                code="link.same_place",
                severity="warning",
                message=f"the ends of the link '{name}', ({fx}, {fy}) and ({tx}, {ty}), are closer than one tile "
                        f"({tile:g} px), so it crosses nothing",
                position=Position(asset=asset, stage="place", x=fx, y=fy),
                owner_action=f"Move an end of {name} at least a tile away with a link Decision of the same ID, or "
                             "leave it.",
            ))
    return findings


def _emitter_points(emitter: dict[str, Any]) -> list[tuple[int, int]]:
    """Every pixel an emitter's drawing reaches: its own, the shape's corners or points, and the direction's end. An
    emitter with neither a shape nor a direction is the game's to place, so it reaches none."""
    shape, direction = emitter.get("shape"), emitter.get("direction")
    if shape is None and direction is None:
        return []
    points = [(int(emitter["x"]), int(emitter["y"]))]
    if shape is not None and shape["type"] in ("line", "box"):
        points.append((int(shape["x2"]), int(shape["y2"])))
    if shape is not None and shape["type"] == "polygon":
        points += [(int(x), int(y)) for x, y in shape["points"]]
    if direction is not None:
        points.append((int(direction["x"]), int(direction["y"])))
    return points


def _hex(rgb: Any) -> str:
    return "#{:02X}{:02X}{:02X}".format(*(int(v) for v in rgb))


def _nearest_colour(palette: np.ndarray, colour: str) -> str:
    """The palette colour nearest `colour` in OKLab."""
    rgb = np.array([int(colour[i:i + 2], 16) for i in (1, 3, 5)], dtype=np.uint8)
    distance = ((srgb_to_oklab(palette) - srgb_to_oklab(rgb)) ** 2).sum(axis=1)
    return _hex(palette[int(np.argmin(distance))])


def _check_emitters(run: StageRun, emitters: list[dict[str, Any]]) -> list[Finding]:
    if not emitters:
        return []
    asset = run.asset_id
    size = _room_size(run)
    palette = palette_rgb(run) if any(e.get("colours") for e in emitters) else None
    findings = []
    for emitter in emitters:
        name = str(emitter["id"])
        x, y = int(emitter["x"]), int(emitter["y"])
        at = Position(asset=asset, stage="place", x=x, y=y)
        shape = emitter.get("shape")
        problem = None if shape is None else _shape_problem(name, x, y, shape)
        if problem is not None:
            findings.append(Finding(
                code="place.emitter_shape_invalid",
                message=problem,
                position=at,
                owner_action=f"Draw {name} again with a shape that has a size: a marker Decision of the same ID "
                             "(a polygon needs at least three points, a line two different ends).",
            ))
        if size is not None and any(px >= size[0] or py >= size[1] for px, py in _emitter_points(emitter)):
            findings.append(Finding(
                code="place.emitter_outside_room",
                severity="warning",
                message=f"the emitter '{name}' (its shape or its direction's end) leaves the {size[0]}x{size[1]} room",
                position=at,
                owner_action=f"Draw {name} again inside the room: a marker Decision of the same ID with every point "
                             f"within (0, 0) to ({size[0] - 1}, {size[1] - 1}), or leave it if the particles may "
                             "leave the room.",
            ))
        if palette is not None and emitter.get("colours"):
            on = {_hex(rgb) for rgb in palette}
            colours = [str(c) for c in emitter["colours"]]
            off = [c for c in colours if c.upper() not in on]
            if off:
                data = {k: v for k, v in emitter.items() if v is not None}
                data["colours"] = [_nearest_colour(palette, c) if c in off else c for c in colours]
                decision = json.dumps({"decision": "marker", "data": data})
                findings.append(Finding(
                    code="place.emitter_colour_off_palette",
                    message=f"the emitter '{name}' has {len(off)} colour(s) not on the palette: {', '.join(off)}",
                    position=at,
                    fix=f"kiripix decide {asset} place --decision '{decision}'",
                ))
    return findings


# An area's cell is ambiguous when the Masks cover a share of it between these (both included).
AMBIGUOUS_FROM = 0.25
AMBIGUOUS_TO = 0.75
_LISTED_CELLS = 8


def _room_size(run: StageRun) -> tuple[int, int] | None:
    """The room's width and height, from any painted Mask (all are the Plate's size)."""
    for path in sorted(run.upstream[MASKS_STAGE].glob("*.png")):
        with Image.open(path) as image:
            return image.width, image.height
    return None


def _box_of_area(area: dict[str, Any]) -> tuple[int, int, int, int]:
    return int(area["x"]), int(area["y"]), int(area["x2"]), int(area["y2"])


def _check_areas(run: StageRun, areas: list[dict[str, Any]]) -> list[Finding]:
    if not areas:
        return []
    asset = run.asset_id
    size = _room_size(run)
    path = run.output_dir / "walkable.png"
    ground = _read_mask(path) if path.is_file() else None
    blocked = _no_walking(run) if (run.upstream[MASKS_STAGE] / "solid.png").is_file() else None
    findings = []
    for area in areas:
        x0, y0, x1, y1 = _box_of_area(area)
        name, cell = str(area["id"]), area.get("cell")
        at = Position(asset=asset, stage="place", x=x0, y=y0, width=x1 - x0 + 1, height=y1 - y0 + 1)
        snapped = f" (snapped to its cell of {cell} px)" if cell is not None else ""
        if size is not None and (x1 >= size[0] or y1 >= size[1]):
            findings.append(Finding(
                code="area.outside_room",
                message=f"the area '{name}' from ({x0}, {y0}) to ({x1}, {y1}){snapped} leaves the {size[0]}x{size[1]} room",
                position=at,
                owner_action=f"Place {name} again inside the room: a marker Decision of the same ID with its corners "
                             f"within (0, 0) to ({size[0] - 1}, {size[1] - 1}).",
            ))
        if area.get("walkable") and ground is not None and not ground[y0:y1 + 1, x0:x1 + 1].any():
            findings.append(Finding(
                code="area.no_walkable",
                message=f"the area '{name}' from ({x0}, {y0}) to ({x1}, {y1}) is marked walkable but holds no walkable "
                        "pixel: the Body's footprint fits nowhere in it",
                position=at,
                owner_action=f"Either move {name} onto walkable ground with a marker Decision of the same ID, or leave "
                             "out `walkable` (place it again with walkable false) if the area isn't for standing in.",
            ))
        if cell is not None and blocked is not None:
            ambiguous = ambiguous_cells(blocked, (x0, y0, x1, y1), int(cell))
            if ambiguous:
                listed = ", ".join(f"({x}, {y})" for x, y in ambiguous[:_LISTED_CELLS])
                more = f" and {len(ambiguous) - _LISTED_CELLS} more" if len(ambiguous) > _LISTED_CELLS else ""
                findings.append(Finding(
                    code="area.ambiguous_cells",
                    severity="info",
                    message=f"{len(ambiguous)} cells of the area '{name}' are between a quarter and three quarters "
                            f"covered by solid or pit, with their top-left pixels at {listed}{more}",
                    position=at.model_copy(update={"field": f"area.{name}"}),  # the area's ID, for the place screen
                    points=ambiguous,
                    fix=f"kiripix area-settle {asset} {name}",  # the Owner's standing rule: majority (0134)
                ))
    return findings


def ambiguous_cells(blocked: np.ndarray, box: tuple[int, int, int, int], cell: int) -> list[tuple[int, int]]:
    """The top-left pixel of each cell of `box` (whole cells, clipped to the room) that `blocked` covers by a share of
    AMBIGUOUS_FROM to AMBIGUOUS_TO."""
    x0, y0, x1, y1 = box
    height, width = blocked.shape
    found = []
    for y in range(y0, min(y1 + 1, height), cell):
        for x in range(x0, min(x1 + 1, width), cell):
            share = float(blocked[y:y + cell, x:x + cell].mean())
            if AMBIGUOUS_FROM <= share <= AMBIGUOUS_TO:
                found.append((x, y))
    return found


def cell_areas(decisions: tuple[CurrentDecision, ...]) -> list[dict[str, Any]]:
    """The current `area` Markers that have a `cell`, their boxes snapped to it."""
    return [m for m in _current_markers(decisions) if m["type"] == "area" and m.get("cell")]


def current_area(decisions: tuple[CurrentDecision, ...], area_id: str) -> dict[str, Any] | None:
    """The current `area` Marker of that ID, its box snapped to its cell; `None` when there is none."""
    for marker in _current_markers(decisions):
        if marker["type"] == "area" and marker["id"] == area_id:
            return marker
    return None


# reach: the Body's flood over walkable from each Spawn and Exit (top view; the side view's platforms are not planned yet).
# A Marker is cut off when it isn't in the largest group of Markers that reach each other.

SIDE_VIEW_REACH = ("the {view} view's reachability is over platforms, which is not planned yet "
                   "(side view is under \"Later\" in the spec's milestones)")


def _with_areas(markers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What `reach` floods from (Exits and Spawns), then the walkable areas it reports on; none without a flood."""
    flood = [marker for marker in markers if marker["type"] in _ON_WALKABLE]
    areas = [marker for marker in markers if marker["type"] == "area" and marker.get("walkable")]
    return flood + areas if flood else []


def _with_links(targets: list[dict[str, Any]], links: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """`targets` and then the room's Links, each as an entry of type `link`; the flood crosses them, and none without one."""
    return targets + [{"type": "link", **link} for link in links] if targets else []


REACH_FILE = "report.json"
REACH_SCHEMA_VERSION = 1  # 1: `schema_version` and `looks`, the report per Look with its own `solid` (ticket 0315)


def _read_reach_report(reach_dir: Path, asset: str) -> dict[str, Any]:
    """A built `report.json`. An older file, one with no `schema_version`, is refused, naming the rebuild."""
    built: dict[str, Any] = json.loads((reach_dir / REACH_FILE).read_text(encoding="utf-8"))
    version = built.get("schema_version")
    if version != REACH_SCHEMA_VERSION:
        raise StageFailure(f"{REACH_FILE} has schema_version {version}; this Kiripix reads {REACH_SCHEMA_VERSION}. "
                           f"Rebuild it: kiripix run {asset} reach --force")
    return built


def _flood_targets(place_dir: Path, asset: str) -> list[dict[str, Any]]:
    built = _read_markers_file(place_dir, asset)
    return _with_links(_with_areas(built["markers"]), built.get("links", []))


def _flood_targets_of(decisions: tuple[CurrentDecision, ...]) -> list[dict[str, Any]]:
    return _with_links(_with_areas(_current_markers(decisions)), _current_links(decisions))


def _reach_needs_input(run: StageRun) -> NeedsInput | None:
    view = run.asset_params["view"]
    if view != "top":
        reason = SIDE_VIEW_REACH.format(view=view)
        return NeedsInput(reason, owner_action=f"Make {run.asset_id} a top-view room, or wait until side view is "
                                               f"planned: {reason}.")
    place_dir = run.upstream["place"]
    if not (place_dir / MARKERS_FILE).is_file():
        return None
    try:
        if _flood_targets(place_dir, run.asset_id):
            return None
    except StageFailure:
        return None  # an old `markers.json`: `place`'s own rebuild is what's wanted, and `reach` refuses it when run
    # Where the Body starts is the owner's choice, so the owner_action names no command an agent could run with a guessed
    # position (the M3 acceptance run, 2026-11-11).
    return NeedsInput("no Spawn or Exit is placed, so the Body has nowhere to start from",
                      owner_action="Place a Spawn or an Exit on walkable ground (a `marker` Decision on `place`): where "
                                   "the Body starts is your choice.")


def _spot_in(mask: np.ndarray, marker: dict[str, Any]) -> bool:
    x, y = int(marker["x"]), int(marker["y"])
    return y < mask.shape[0] and x < mask.shape[1] and bool(mask[y, x])


def _main_group(targets: list[dict[str, Any]], regions: list[np.ndarray]) -> set[int]:
    """The indexes of the largest group of Markers that reach each other; a tie goes to the group with a Spawn, then
    to the one with the earliest Marker. Empty when no Marker stands on walkable ground."""
    groups = {index: {index} for index, region in enumerate(regions) if region.any()}
    for index in list(groups):
        for other in list(groups):
            if groups[index] is not groups[other] and _spot_in(regions[index], targets[other]):
                merged = groups[index] | groups[other]
                for member in merged:
                    groups[member] = merged
    if not groups:
        return set()

    def rank(group: set[int]) -> tuple[int, bool, int]:
        return len(group), any(targets[i]["type"] == "spawn" for i in group), -min(group)

    return max(groups.values(), key=rank)


def _reach_report(run: StageRun, targets: list[dict[str, Any]], ground: np.ndarray,
                  solid_file: Path | None = None) -> tuple[np.ndarray, dict[str, Any]]:
    """The Reachable Mask and the report, over `ground` (walkable) from `targets`, the Masks being `run.upstream`'s. The
    `reach` Stage writes both; the `reach` Probe answers with the report. The walkable areas among `targets` are
    reported on, not flooded from. A Look's report is over its own walkable, with its own `solid` as `solid_file`."""
    areas = [marker for marker in targets if marker["type"] == "area"]
    placed = [marker for marker in targets if marker["type"] == "link"]
    links: list[Link] = [((int(link["from"][0]), int(link["from"][1])), (int(link["to"][0]), int(link["to"][1])),
                          bool(link["two_way"])) for link in placed]
    targets = [marker for marker in targets if marker["type"] not in ("area", "link")]
    width, height = run.settings["body"]["size"]
    footprint = (int(width), int(height))
    step, dash = int(run.params["step"]), int(run.settings["body"]["dash"])
    solid = _read_mask(solid_file or run.upstream[MASKS_STAGE] / "solid.png")
    regions: list[np.ndarray] = []
    crossed: list[tuple[int, ...]] = []
    # At step 1 every move can be made both ways, and so can a two-way Link, so a Marker another flood reached has that
    # flood's region. A one-way Link breaks that.
    symmetric = step == 1 and all(link[2] for link in links)
    for marker in targets:
        run.check_cancel()
        known = (next((index for index, region in enumerate(regions) if _spot_in(region, marker)), None)
                 if symmetric else None)
        if known is not None:
            regions.append(regions[known])
            crossed.append(crossed[known])
            continue
        region, via = reachable_via(ground, [(int(marker["x"]), int(marker["y"]))], footprint, step, dash, solid, links)
        regions.append(region)
        crossed.append(via)
    reached = np.logical_or.reduce(regions)
    run.check_cancel()
    main = _main_group(targets, regions)
    main_reached = np.logical_or.reduce([regions[index] for index in main]) if main else np.zeros_like(ground)
    main_crossed = {index for member in main for index in crossed[member]}
    report = {
        "markers": [{"id": marker["id"], "type": marker["type"], "x": marker["x"], "y": marker["y"],
                     "on_ground": _spot_in(ground, marker), "reached": index in main}
                    for index, marker in enumerate(targets)],
        "main": [targets[index]["id"] for index in sorted(main)],
        "islands": [vars(island) for island in walkable_islands(ground, reached)],
        "gaps": [vars(gap) for gap in narrowest_gaps(_no_walking(run, solid_file), footprint)],
        "areas": [],
        "links": [{"id": link["id"], "kind": link["kind"], "two_way": link["two_way"], "from": link["from"],
                   "to": link["to"], "joins": index in main_crossed,
                   "reached": _spot_in(main_reached, {"x": link["from"][0], "y": link["from"][1]})
                   or (bool(link["two_way"]) and _spot_in(main_reached, {"x": link["to"][0], "y": link["to"][1]}))}
                  for index, link in enumerate(placed)],
    }
    for area in areas:
        x0, y0, x1, y1 = _box_of_area(area)
        inside = ground[y0:y1 + 1, x0:x1 + 1]
        if inside.any():  # an area with no walkable pixel is `place`'s finding (`area.no_walkable`), not this one's
            report["areas"].append({"id": area["id"], "x": x0, "y": y0, "width": x1 - x0 + 1, "height": y1 - y0 + 1,
                                    "reached": bool((inside & reached[y0:y1 + 1, x0:x1 + 1]).any())})
    return reached, report


def _with_no_looks(report: dict[str, Any]) -> dict[str, Any]:
    """The report with `looks` (per Look, empty) and, on each island and area, the Looks that reach it (none yet)."""
    for island in report["islands"]:
        island["looks"] = []
    for area in report["areas"]:
        area["looks"] = []
    report["looks"] = {}
    return report


def _reach(run: StageRun) -> None:
    path = run.upstream["place"] / "walkable.png"
    if not path.is_file():
        raise StageFailure(f"reach floods over walkable, and the {run.asset_params['view']} view doesn't derive it; "
                           "add walkable = { derived = true } under [masks] in kiripix.toml")
    ground = _read_mask(path)
    place_dir = run.upstream["place"]
    targets = _flood_targets(place_dir, run.asset_id)
    reached, report = _reach_report(run, targets, ground)
    _write_mask(run.output_dir / "reachable.png", reached)
    islands, labels = walkable_island_labels(ground, reached)
    report = _with_no_looks(report)
    # Each Look with its own `solid`: the same flood from the room's Spawns and Exits over the Look's walkable (ADR 0013)
    looks_dir = run.upstream[LOOKS_STAGE]
    for look in read_looks(looks_dir, run.asset_id):
        if not look["solid"]:
            continue
        run.check_cancel()
        name = str(look["id"])
        own = place_dir / LOOKS_FOLDER / name / "walkable.png"
        if not own.is_file():
            raise StageFailure(f"the Look '{name}' has no walkable from `place`. Rebuild it: kiripix run {run.asset_id} place")
        look_ground = _read_mask(own)
        look_reached, own_report = _reach_report(run, targets, look_ground, looks_dir / str(look["solid"]))
        folder = run.output_dir / LOOKS_FOLDER / name
        folder.mkdir(parents=True, exist_ok=True)
        _write_mask(folder / "reachable.png", look_reached)
        _, own_labels = walkable_island_labels(look_ground, look_reached)
        for number, island in enumerate(own_report["islands"], start=1):
            island["added"] = int(((own_labels == number) & ~ground).sum())
        for number, island in enumerate(islands, start=1):
            if (look_reached & (labels == number)).any():
                report["islands"][number - 1]["looks"].append(name)
        for area in own_report["areas"]:
            if area["reached"]:
                for room_area in report["areas"]:
                    if room_area["id"] == area["id"]:
                        room_area["looks"].append(name)
        report["looks"][name] = {key: own_report[key] for key in ("markers", "main", "islands", "areas")}
    report = {"schema_version": REACH_SCHEMA_VERSION, **report}
    (run.output_dir / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


def _reach_unsupported(run: StageRun) -> str | None:
    view = run.asset_params["view"]
    if view != "top":
        return SIDE_VIEW_REACH.format(view=view)
    return None


def _reach_probe(run: StageRun, targets: list[dict[str, Any]]) -> dict[str, Any]:
    """The `reach` report from the Masks as built, with the walkable ground `place` would derive from them."""
    if not (run.upstream[MASKS_STAGE] / "solid.png").is_file():
        raise StageFailure(f"walkable is derived from the 'solid' Mask, and the {run.asset_params['view']} view "
                           "doesn't define one; add it under [masks] in kiripix.toml")
    width, height = run.settings["body"]["size"]
    # The room's own report: the Probe doesn't flood the Looks, so `looks` is empty
    report = _with_no_looks(_reach_report(run, targets, walkable(_no_walking(run), (int(width), int(height))))[1])
    return {"schema_version": REACH_SCHEMA_VERSION, **report}


def _check_reach(run: StageRun) -> list[Finding]:
    report = _read_reach_report(run.output_dir, run.asset_id)
    asset = run.asset_id
    erase = f"erase with a brush Decision (kiripix decide {asset} {MASKS_STAGE} --help)"
    findings = []
    for marker in report["markers"]:
        if marker["reached"]:
            continue
        x, y = int(marker["x"]), int(marker["y"])
        why = ("is not on walkable ground, so the Body can't get to it" if not marker["on_ground"]
               else f"can't be reached from {', '.join(report['main'])}")
        findings.append(
            Finding(
                code="reach.unreachable_marker",
                message=f"the {marker['type']} '{marker['id']}' at ({x}, {y}) {why}",
                position=Position(asset=asset, stage="reach", x=x, y=y),
                owner_action=f"Open a way to {marker['id']} in the solid Mask: {erase}. Or move it with a new marker "
                             "Decision of the same ID.",
            )
        )
    for link in report.get("links", []):
        (x, y), (to_x, to_y) = link["from"], link["to"]
        if not link["reached"]:
            findings.append(
                Finding(
                    code="reach.unreachable_link",
                    message=f"the link '{link['id']}' ({link['kind']}) from ({x}, {y}) to ({to_x}, {to_y}) can't be "
                            f"reached from {', '.join(report['main'])}",
                    position=Position(asset=asset, stage="reach", x=int(x), y=int(y)),
                    owner_action=f"Open a way to the link '{link['id']}' in the solid Mask: {erase}. Or move it with a "
                                 "new link Decision of the same ID.",
                )
            )
        elif link["joins"]:
            findings.append(
                Finding(
                    code="reach.link_joins",
                    severity="info",
                    message=f"the link '{link['id']}' ({link['kind']}) joins the ground at ({x}, {y}) and at "
                            f"({to_x}, {to_y}); the Body can't walk between them",
                    position=Position(asset=asset, stage="reach", x=int(x), y=int(y)),
                    owner_action="Nothing: the game moves the actor across a link by script.",
                )
            )
    for island in report["islands"]:
        x, y, width, height = int(island["x"]), int(island["y"]), int(island["width"]), int(island["height"])
        if island["looks"]:
            findings.append(Finding(
                code="reach.island_under_look",
                severity="info",
                message=f"walkable ground at ({x}, {y}), {width}x{height}, can't be reached from any Spawn or Exit, but "
                        f"can under the Look {', '.join(island['looks'])}",
                position=Position(asset=asset, stage="reach", x=x, y=y, width=width, height=height),
                owner_action="Nothing, if the Look is what opens the way there.",
            ))
            continue
        findings.append(
            Finding(
                code="reach.unreachable_island",
                severity="warning",
                message=f"walkable ground at ({x}, {y}), {width}x{height}, can't be reached from any Spawn or Exit",
                position=Position(asset=asset, stage="reach", x=x, y=y, width=width, height=height),
                owner_action=f"If the Body should get there, open a way in the solid Mask: {erase}. If not, paint the "
                             "ground solid or leave it.",
            )
        )
    for area in report.get("areas", []):
        if area["reached"]:
            continue
        x, y = int(area["x"]), int(area["y"])
        if area["looks"]:
            findings.append(Finding(
                code="area.not_reached",
                severity="info",
                message=f"no walkable part of the area '{area['id']}' can be reached from any Spawn or Exit, but can "
                        f"under the Look {', '.join(area['looks'])}",
                position=Position(asset=asset, stage="reach", x=x, y=y, width=int(area["width"]),
                                  height=int(area["height"])),
                owner_action="Nothing, if the Look is what opens the way there.",
            ))
            continue
        findings.append(
            Finding(
                code="area.not_reached",
                severity="warning",
                message=f"no walkable part of the area '{area['id']}' can be reached from any Spawn or Exit",
                position=Position(asset=asset, stage="reach", x=x, y=y, width=int(area["width"]),
                                  height=int(area["height"])),
                owner_action=f"If the Body should get there, open a way in the solid Mask: {erase}. If the area isn't "
                             f"for standing in, place {area['id']} again with walkable false.",
            )
        )
    room_reached = {marker["id"] for marker in report["markers"] if marker["reached"]}
    for name, own in report["looks"].items():
        for marker in own["markers"]:
            if marker["reached"] or marker["id"] not in room_reached:
                continue
            x, y = int(marker["x"]), int(marker["y"])
            findings.append(Finding(
                code="reach.look_cuts_off",
                severity="info",
                message=f"the {marker['type']} '{marker['id']}' at ({x}, {y}) can't be reached under the Look {name}",
                position=Position(asset=asset, stage="reach", x=x, y=y),
                owner_action=f"Nothing, if the Look is meant to close that way. To open it, edit the Look's solid "
                             f"(kiripix decide {asset} looks --help).",
            ))
        for island in own["islands"]:
            if not island["added"]:
                continue
            x, y, width, height = int(island["x"]), int(island["y"]), int(island["width"]), int(island["height"])
            findings.append(Finding(
                code="reach.look_island",
                severity="warning",
                message=f"the Look {name} makes ground walkable at ({x}, {y}), {width}x{height}, that it doesn't reach "
                        "from any Spawn or Exit",
                position=Position(asset=asset, stage="reach", x=x, y=y, width=width, height=height),
                owner_action=f"If the Body should get there, open a way in the Look's solid: kiripix decide {asset} "
                             "looks --help. If not, leave it.",
            ))
    for gap in report["gaps"]:
        fits ="the Body fits" if gap["width"] >= gap["needed"] else "the Body doesn't fit"
        findings.append(
            Finding(
                code="reach.narrow_gap",
                severity="info",
                message=f"a {gap['width']} px gap at ({gap['x']}, {gap['y']}): {fits}, needing {gap['needed']} px",
                position=Position(asset=asset, stage="reach", x=int(gap["x"]), y=int(gap["y"])),
                owner_action=f"Nothing, if that is what the room wants. To change it, edit the solid Mask: {erase}.",
            )
        )
    return findings


# export: what the game gets, with nothing of Godot in it: the mapped Plate, the collision Masks and `room.json` with the collision shapes, the
# navigation polygon and the Markers. The Exporter (`kiripix.export`) turns those into the engine's files.

ROOM_SCHEMA_VERSION = 15 # 2: `layers`, the foreground Layers with their files and sort positions (ticket 0047)
#                          3: `area` Markers, with `walkable` and a snapped box (ticket 0137)
#                          4: an emitter's `shape`, `direction` and `colours`, `null` when unset (ticket 0185)
#                          5: `masks`, the collision Masks' PNG files, by name (ticket 0140)
#                          6: `looks`, each Look's pieces, box and own `solid` (ticket 0131)
#                          7: `loops`, each Loop's strips, frame layout and sequence (ticket 0190)
#                          8: a Loop's `source` and `moves_layer` (ticket 0195)
#                          9: a Layer's `remainder`, its file with the frame Loops' regions cleared, or None (ticket 0211)
#                          10: a Loop's `rest`, true when frame 0 is the room's and `sequence` never plays it (ticket 0222)
#                          11: `links`, each Link's ID, kind, ends and `two_way`, ordered by ID (ticket 0267)
#                          12: a Look's `markers`, `navigation`, `added` and `cleared`, and `scene`, the bodies the scene's
#                              `solid` is split into; the room's `markers` hold only its own (ticket 0316)
#                          13: `masks` is a list of each painted Mask of the view: `name`, `file`, `meaning`, and `collision`
#                              (true) only on `solid` and `pit`; a Look's Mask files are listed under the Look (ticket 0345)
#                          14: each Exit Marker has `one_way`, true when no return is meant (ticket 0352)
#                          15: `normals`, `null` or the normal-map files by Plate, Layer, remainder, Look and Loop (ticket 0342)
STRIP_LIMIT = 4096  # px: a Loop's strip wraps into rows at this width, and none may be taller (a texture's safe size)
MASKS_DIR = "masks"  # in `out/export/`, and beside the scene in the game: the game builds its grid from `masks/solid.png`
_COLLISION_MASKS = ("pit", "solid")  # any other painted Mask is the game's to read, and blocks nothing here
_NO_TARGET = "Set project under [export.godot] in kiripix.toml to the Godot project's folder."


def _export_needs_input(run: StageRun) -> NeedsInput | None:
    if run.settings["export.godot"].get("project"):
        return None
    return NeedsInput("no Godot project to export into", owner_action=_NO_TARGET)


LOOKS_DIR_OUT = "looks"  # in `out/export/`, and beside the scene in the game: each Look's pieces, `looks/<look>/<piece>.png`


def _look_markers(markers: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """A Look's own Markers by Look ID, as the room's entries are (the Look is the key, so `look` is left out of them)."""
    found: dict[str, list[dict[str, Any]]] = {}
    for marker in markers:
        if marker.get("look") is not None:
            found.setdefault(str(marker["look"]), []).append({key: value for key, value in marker.items() if key != "look"})
    return found


def _shapes(mask: np.ndarray, tolerance: float) -> list[Any]:
    return collision_shapes(simplify(contours(mask), tolerance))


def _write_derived(run: StageRun, mask: np.ndarray, target: str) -> None:
    (run.output_dir / MASKS_DIR).mkdir(exist_ok=True)
    _write_mask(run.output_dir / target, mask)


def _scene_solid(run: StageRun, room_solid: np.ndarray, cleared: dict[str, np.ndarray], whole: list[Any],
                 tolerance: float) -> dict[str, Any]:
    """What the scene's `solid` bodies hold (ADR 0013): the room's `solid` minus every pixel some Look clears, each Look's
    own cleared pixels (those no other Look clears), and the pixels several Looks clear, one body per set of Looks. With no
    Look clearing anything, the room's body is the whole `solid`, as it was."""
    if not any(mask.any() for mask in cleared.values()):
        return {"solid": whole, "cleared": {name: [] for name in cleared}, "shared": []}
    names = sorted(cleared)
    stack = np.stack([cleared[name] for name in names])
    count = stack.sum(axis=0)
    run.check_cancel()
    alone = {name: _shapes(cleared[name] & (count == 1), tolerance) for name in names}
    shared: list[dict[str, Any]] = []
    several = count >= 2
    if several.any():
        patterns = np.unique(stack[:, several].T, axis=0)
        for pattern in sorted(patterns.tolist(), key=lambda row: [names[i] for i, on in enumerate(row) if on]):
            run.check_cancel()
            members = (stack == np.asarray(pattern, dtype=np.bool_)[:, None, None]).all(axis=0) & several
            shared.append({"looks": [names[i] for i, on in enumerate(pattern) if on], "collision": _shapes(members, tolerance)})
    return {"solid": _shapes(room_solid & ~stack.any(axis=0), tolerance), "cleared": alone, "shared": shared}


def _export_looks(run: StageRun, mask_files: dict[str, str], tolerance: float, markers: list[dict[str, Any]],
                  room_solid: np.ndarray, whole: list[Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The Looks as `room.json` lists them: their pieces copied to `looks/`, their `solid` Masks to `masks/<look>.solid.png`
    (and named in `mask_files`), and their shapes simplified as the room's are. Ordered by ID. A Look with its own `solid`
    also gets `masks/<look>.added.png` and `masks/<look>.cleared.png` (its `solid` against the room's), its navigation
    (its walkable and its reachable), and the second result is the room's `scene`. Its Markers are the Look's, not the room's."""
    built = sorted(read_looks(run.upstream[LOOKS_STAGE], run.asset_id), key=lambda look: str(look["id"]))
    own_markers = _look_markers(markers)
    listed: list[dict[str, Any]] = []
    cleared: dict[str, np.ndarray] = {}
    for look in built:
        run.check_cancel()
        name = str(look["id"])

        def copy(file: str) -> str:
            target = f"{LOOKS_DIR_OUT}/{file}"
            (run.output_dir / target).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(run.upstream[LOOKS_STAGE] / file, run.output_dir / target)
            return target

        record: dict[str, Any] = {
            "id": name, "condition": look["condition"], "file": copy(str(look["plate"])) if look["plate"] else None,
            "box": look["box"], "pieces": [{"layer": piece["id"], "file": copy(str(piece["file"]))}
                                            for piece in look["layers"]],
            "solid": None, "collision": {}, "added": None, "cleared": None, "navigation": None,
            "markers": own_markers.get(name, []),
        }
        if look["solid"]:
            source = run.upstream[LOOKS_STAGE] / str(look["solid"])
            (run.output_dir / MASKS_DIR).mkdir(exist_ok=True)
            shutil.copyfile(source, run.output_dir / MASKS_DIR / f"{name}.solid.png")
            record["solid"] = mask_files[f"{name}.solid"] = f"{MASKS_DIR}/{name}.solid.png"
            own = _read_mask(source)
            record["collision"] = {"solid": _shapes(own, tolerance)}
            for key, mask in (("added", own & ~room_solid), ("cleared", room_solid & ~own)):
                target = f"{MASKS_DIR}/{name}.{key}.png"
                _write_derived(run, mask, target)
                mask_files[f"{name}.{key}"] = target
                record[key] = {"file": target, "collision": _shapes(mask, tolerance)}
            cleared[name] = room_solid & ~own
            ground = (_read_mask(run.upstream["place"] / LOOKS_FOLDER / name / "walkable.png")
                      & _read_mask(run.upstream["reach"] / LOOKS_FOLDER / name / "reachable.png"))
            walk = navigation_polygon(simplify(contours(ground), tolerance))
            record["navigation"] = {"vertices": walk.vertices, "polygons": walk.polygons, "outlines": walk.outlines}
        listed.append(record)
    return listed, _scene_solid(run, room_solid, cleared, whole, tolerance)


LOOPS_DIR_OUT = "loops"  # in `out/export/`, and beside the scene in the game: each Loop's strips, `loops/<loop>/<piece>.png`


def _loop_source(loop: dict[str, Any]) -> str:
    """Where a Loop's frames come from: `cycle` (a colour cycle), `op` (an Op on the room's pixels), `kit` (frames the
    Owner imported) or `edits` (picked edits of the Source, 0219 and 0220)."""
    return "cycle" if loop["form"] == "cycle" else str(loop.get("source") or "op")


def _takes_layer(run: StageRun, loop: dict[str, Any]) -> bool:
    """A frame Loop on a Layer whose strip covers every opaque pixel of the Layer: the Layer's own Sprite2D can show the
    strip instead of its texture, so the Layer and its motion can't come apart. A strip cut to a part of the Layer can't:
    the rest of the Layer would be lost, and the strip stays a child of the Layer's node."""
    if loop["form"] != "frames" or loop["layer"] == "plate" or loop["box"] is None or not loop["layers"]:
        return False
    with Image.open(run.upstream["palette"] / layer_file(str(loop["layer"]))) as image:
        alpha = np.asarray(image.convert("RGBA"))[..., 3] > 0
    if not alpha.any():
        return False
    ys, xs = np.nonzero(alpha)
    x, y, width, height = loop["box"]
    if not (xs.min() >= x and xs.max() < x + width and ys.min() >= y and ys.max() < y + height):
        return False
    piece = next((entry for entry in loop["layers"] if entry["id"] == loop["layer"]), None)
    if piece is None:
        return False
    with Image.open(run.upstream[LOOPS_STAGE] / str(piece["file"])) as image:
        first = np.asarray(image.convert("RGBA"))[:height, :width, 3] > 0  # frame 0: the region's pixels of the Layer
    # the region, not only its box, must hold every opaque pixel, or the pixels left out would vanish in the game
    return bool(first.shape == (height, width) and not (alpha[y:y + height, x:x + width] & ~first).any())


def _moves_a_layer(loop: dict[str, Any]) -> bool:
    """A frame Loop on a Layer: its pieces move the Layer's pixels, so the Layer needs a remainder unless the Loop takes the
    Layer's own Sprite2D. A Plate Loop's pieces over a Layer and every colour cycle are left as they were (ticket 0211)."""
    return loop["form"] == "frames" and loop["layer"] != "plate" and loop["box"] is not None


REMAINDERS_DIR = "remainders"  # in `out/export/`, and beside the scene in the game: a Layer's remainder, `remainders/<layer>.png`


def _write_remainders(run: StageRun, loops: list[dict[str, Any]], taken: set[str]) -> dict[str, str]:
    """For each Layer under a frame Loop that doesn't take its Sprite2D, the Layer with each such Loop's region (its
    frame-0 alpha) cleared, in `remainders/`; the Layer's `Sprite2D` shows it, and the strips are children over it, so the
    pixels a Loop moves away from show the Plate's fill. Returns the files by Layer ID."""
    regions: dict[str, list[dict[str, Any]]] = {}
    for loop in loops:
        if _moves_a_layer(loop):
            for piece in loop["layers"]:
                if str(piece["id"]) not in taken:
                    regions.setdefault(str(piece["id"]), []).append({"loop": loop, "file": piece["file"]})
    files: dict[str, str] = {}
    for layer, entries in sorted(regions.items()):
        run.check_cancel()
        with Image.open(run.upstream["palette"] / layer_file(layer)) as image:
            pixels = np.array(image.convert("RGBA"))
        for entry in entries:
            x, y, width, height = entry["loop"]["box"]
            with Image.open(run.upstream[LOOPS_STAGE] / str(entry["file"])) as strip:
                first = np.asarray(strip.convert("RGBA"))[:height, :width, 3] > 0  # frame 0
            cut = pixels[y:y + first.shape[0], x:x + first.shape[1]]
            cut[first[:cut.shape[0], :cut.shape[1]]] = 0
        target = f"{REMAINDERS_DIR}/{layer}.png"
        (run.output_dir / target).parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(pixels, "RGBA").save(run.output_dir / target)
        files[layer] = target
    return files


def _export_loops(run: StageRun) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """The Loops as `room.json` lists them: their strips and index images copied to `loops/`, ordered by ID. `hframes` and
    `vframes` are the strips' layout, which every piece of a Loop shares; `sequence` is flat frame, ticks pairs.
    `moves_layer` is true for the one Loop whose strip stands in for a Layer's texture, which is a Layer no other frame
    Loop touches. Every other Layer under a frame Loop gets a remainder (ticket 0211); the second result names them."""
    listed: list[dict[str, Any]] = []
    taken: set[str] = set()
    built = [loop for loop in sorted(read_loops(run.upstream[LOOPS_STAGE], run.asset_id), key=lambda entry: str(entry["id"]))
             if not loop.get("held")]  # a held Loop isn't exported, and `export.loop_held` refuses the room while there is one
    touched: dict[str, int] = {}  # the frame Loops on a Layer with a piece on each Layer
    for loop in built:
        if _moves_a_layer(loop):
            for piece in loop["layers"]:
                touched[str(piece["id"])] = touched.get(str(piece["id"]), 0) + 1
    for loop in built:
        run.check_cancel()
        moves = touched.get(str(loop["layer"])) == 1 and _takes_layer(run, loop)
        if moves:
            taken.add(str(loop["layer"]))

        def copy(file: str) -> str:
            target = f"{LOOPS_DIR_OUT}/{file}"
            (run.output_dir / target).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(run.upstream[LOOPS_STAGE] / file, run.output_dir / target)
            return target

        listed.append({
            "id": loop["id"], "form": loop["form"], "source": _loop_source(loop), "layer": loop["layer"],
            "moves_layer": moves, "box": loop["box"],
            "file": copy(str(loop["plate"])) if loop["plate"] else None,
            "hframes": loop["columns"], "vframes": loop["rows"], "frames": loop["frames"],
            "sequence": [value for pair in loop["sequence"] for value in pair], "ticks": loop["ticks"],
            "rest": bool(loop["timing"].get("rest", False)),
            "phase": loop["phase"], "light": loop["light"],
            "pieces": [{"layer": piece["id"], "file": copy(str(piece["file"])), "box": loop["box"]}
                       for piece in loop["layers"]],
            "index": copy(str(loop["index"])) if loop["index"] else None,
            "colours": loop["colours"], "mode": loop["mode"],
        })
    return listed, _write_remainders(run, built, taken)


NORMALS_DIR = "normals"  # in `out/export/`, and beside the scene in the game: the normal map cut for each picture, same names
_FLAT_NORMAL = (128, 128, 255)


def _alpha_of(path: Path) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("RGBA"))[..., 3]


def _write_normal(run: StageRun, file: str, normal: np.ndarray, box: list[int] | None, alpha: np.ndarray,
                  cols: int = 1, rows: int = 1) -> str:
    """The room's normal map cut to the picture `file` (ticket 0342, ADR 0014): `box` is where the picture sits in the room
    (the whole room when None), `cols` and `rows` the strip layout of a Loop's frames, which share the one cut. Opaque where
    the picture is, nothing where it isn't. Written to `normals/<file>`; the name is returned."""
    height, width = alpha.shape[0] // rows, alpha.shape[1] // cols
    x, y = (int(box[0]), int(box[1])) if box is not None else (0, 0)
    cell = np.empty((height, width, 4), dtype=np.uint8)
    cell[...] = (*_FLAT_NORMAL, 255)
    part = normal[y:y + height, x:x + width]
    cell[:part.shape[0], :part.shape[1]] = part
    cut = np.tile(cell, (rows, cols, 1))
    cut[alpha == 0] = 0
    target = f"{NORMALS_DIR}/{file}"
    (run.output_dir / target).parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(cut, "RGBA").save(run.output_dir / target)
    return target


def _export_normals(run: StageRun, layers: list[dict[str, Any]], looks: list[dict[str, Any]],
                    loops: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The room's `normals` Stage's one `normal.png` cut into a map for the Plate, each Layer (and its remainder), and each
    piece of a Look and a Loop, by the alpha of the picture it goes with; `None` when the Stage is off and wrote none."""
    path = run.upstream[NORMALS_STAGE] / NORMAL_FILE
    if not path.is_file():
        return None
    with Image.open(path) as image:
        normal = np.asarray(image.convert("RGBA"), dtype=np.uint8)
    out = run.output_dir
    found: dict[str, Any] = {"plate": _write_normal(run, "plate.png", normal, None, _alpha_of(out / "plate.png")),
                             "layers": {}, "remainders": {}, "looks": {}, "loops": {}}
    for layer in layers:
        run.check_cancel()
        found["layers"][str(layer["id"])] = _write_normal(run, str(layer["file"]), normal, None,
                                                           _alpha_of(out / str(layer["file"])))
        if layer.get("remainder"):
            found["remainders"][str(layer["id"])] = _write_normal(run, str(layer["remainder"]), normal, None,
                                                                   _alpha_of(out / str(layer["remainder"])))
    for look in looks:
        run.check_cancel()
        if look["box"] is None:
            continue
        found["looks"][str(look["id"])] = {
            "file": _write_normal(run, str(look["file"]), normal, look["box"], _alpha_of(out / str(look["file"])))
            if look["file"] else None,
            "pieces": {str(piece["layer"]): _write_normal(run, str(piece["file"]), normal, look["box"],
                                                          _alpha_of(out / str(piece["file"])))
                       for piece in look["pieces"]}}
    for loop in loops:
        run.check_cancel()
        if loop["box"] is None:
            continue
        cols, rows = int(loop["hframes"]), int(loop["vframes"])
        found["loops"][str(loop["id"])] = {
            "file": _write_normal(run, str(loop["file"]), normal, loop["box"], _alpha_of(out / str(loop["file"])), cols, rows)
            if loop["file"] else None,
            "pieces": {str(piece["layer"]): _write_normal(run, str(piece["file"]), normal, loop["box"],
                                                          _alpha_of(out / str(piece["file"])), cols, rows)
                       for piece in loop["pieces"]}}
    return found


def _named_masks(run: StageRun) -> dict[str, str | None]:
    """The painted Masks of the room's view, by name, with their meaning (ticket 0345). Derived Masks aren't painted."""
    return _view_masks(run).meanings


def _export(run: StageRun) -> None:
    palette = run.upstream["palette"]
    shutil.copyfile(palette / "plate.png", run.output_dir / "plate.png")  # the mapped Plate, not the composite
    markers, links, sort = _read_placed(run.upstream["place"], run.asset_id)
    sorts = {position.layer: position for position in sort}
    layers = []
    for entry in read_layers(palette, run.asset_id):
        run.check_cancel()
        shutil.copyfile(palette / str(entry["file"]), run.output_dir / str(entry["file"]))
        position = sorts.get(str(entry["id"]))
        above = position is not None and position.above
        layers.append({"id": entry["id"], "file": entry["file"], "above": above,
                       "y": None if position is None or above else position.y})
    tolerance = float(run.params["tolerance"])
    collision = {}
    mask_files: dict[str, str] = {}  # a Look's own `solid` joins these as `<look>.solid`; the Looks list them, not `masks`
    named = _named_masks(run)
    for name in sorted(named):
        run.check_cancel()
        path = run.upstream[MASKS_STAGE] / f"{name}.png"
        if path.is_file():
            (run.output_dir / MASKS_DIR).mkdir(exist_ok=True)
            shutil.copyfile(path, run.output_dir / MASKS_DIR / path.name)  # byte for byte: 1-bit, the room's size
    for name in _COLLISION_MASKS:
        path = run.upstream[MASKS_STAGE] / f"{name}.png"
        collision[name] = collision_shapes(simplify(contours(_read_mask(path)), tolerance)) if path.is_file() else []
    masks = [{"name": name, "file": f"{MASKS_DIR}/{name}.png", "meaning": meaning,
              **({"collision": True} if name in _COLLISION_MASKS else {})}
             for name, meaning in sorted(named.items()) if (run.upstream[MASKS_STAGE] / f"{name}.png").is_file()]
    solid_path = run.upstream[MASKS_STAGE] / "solid.png"
    ground_size = _read_mask(run.upstream["place"] / "walkable.png").shape
    room_solid = _read_mask(solid_path) if solid_path.is_file() else np.zeros(ground_size, dtype=np.bool_)
    looks, scene = _export_looks(run, mask_files, tolerance, markers, room_solid, collision["solid"])
    loops, remainders = _export_loops(run)
    for layer in layers:  # the Layer's remainder file, or None when no frame Loop moves part of it (ticket 0211)
        layer["remainder"] = remainders.get(str(layer["id"]))
    run.check_cancel()
    ground = _read_mask(run.upstream["place"] / "walkable.png") & _read_mask(run.upstream["reach"] / "reachable.png")
    navigation = navigation_polygon(simplify(contours(ground), tolerance))
    room = {
        "schema_version": ROOM_SCHEMA_VERSION,
        "asset": run.asset_id,
        "size": [ground.shape[1], ground.shape[0]],
        "collision": collision,
        "navigation": {"vertices": navigation.vertices, "polygons": navigation.polygons,
                       "outlines": navigation.outlines},
        # the room's own Markers only; a Look's are under the Look
        "markers": [{key: value for key, value in marker.items() if key != "look"}
                    for marker in markers if marker.get("look") is None],
        "links": [{"id": link["id"], "kind": link["kind"], "from": link["from"], "to": link["to"],
                   "two_way": link["two_way"]} for link in sorted(links, key=lambda each: str(each["id"]))],
        "layers": layers,
        "masks": masks,
        "looks": looks,
        "scene": scene,
        "loops": loops,
        "normals": _export_normals(run, layers, looks, loops),
    }
    (run.output_dir / "room.json").write_text(json.dumps(room, indent=2) + "\n", encoding="utf-8")


def _check_loop_lights(run: StageRun) -> list[Finding]:
    """`loop.light_unknown`: a Loop's `light` names no light Marker. Here because `export` sees the Markers; `loops`
    comes before `place` and doesn't."""
    lights = {m["id"] for m in _current_markers(run.upstream_decisions["place"]) if m["type"] == "light"}
    return [Finding(
        code="loop.light_unknown",
        message=f"the Loop {loop['id']} names the light '{loop['light']}', and the room has no light Marker with that ID",
        position=Position(asset=run.asset_id, stage=LOOPS_STAGE),
        owner_action=f"Place a light Marker with the ID {loop['light']} (kiripix decide {run.asset_id} place --help), or "
                     f"declare the Loop again without `light` (kiripix decide {run.asset_id} {LOOPS_STAGE} --help).")
        for loop in read_loops(run.upstream[LOOPS_STAGE], run.asset_id)
        if not loop.get("held") and loop["light"] and loop["light"] not in lights]


def _check_loop_sizes(run: StageRun) -> list[Finding]:
    """`export.loop_too_large`: a Loop's strip, wrapped into rows, is taller than `STRIP_LIMIT`."""
    findings: list[Finding] = []
    for loop in read_loops(run.upstream[LOOPS_STAGE], run.asset_id):
        if loop["box"] is None or loop.get("held"):
            continue
        width, height = int(loop["box"][2]) * int(loop["columns"]), int(loop["box"][3]) * int(loop["rows"])
        if width > STRIP_LIMIT or height > STRIP_LIMIT:
            findings.append(Finding(
                code="export.loop_too_large",
                message=f"the strip of the Loop {loop['id']} is {width} x {height} px ({loop['frames']} frames of "
                        f"{loop['box'][2]} x {loop['box'][3]}), over {STRIP_LIMIT} x {STRIP_LIMIT}",
                position=Position(asset=run.asset_id, stage=LOOPS_STAGE),
                owner_action=f"Give the Loop {loop['id']} fewer frames or a smaller region "
                             f"(kiripix decide {run.asset_id} {LOOPS_STAGE} --help)."))
    return findings


def _check_loops_held(run: StageRun) -> list[Finding]:
    """`export.loop_held`: a Loop is held, so it would drop out of the scene. The room isn't exported until every Loop is
    built, because a Loop the game has must never vanish in silence."""
    return [Finding(
        code="export.loop_held",
        message=f"the Loop {loop['id']} is held ({loop['held']}), so the room can't be exported with it",
        position=Position(asset=run.asset_id, stage=LOOPS_STAGE, field=f"loop.{loop['id']}"),
        fix=loop.get("held_fix"), owner_action=None if loop.get("held_fix") else loop.get("held_owner_action"))
        for loop in read_loops(run.upstream[LOOPS_STAGE], run.asset_id) if loop.get("held")]


def _check_export(run: StageRun) -> list[Finding]:
    # An `export` built before the room had a `loops` Stage has no Loops to check; its status already says to rebuild.
    loops_built = (run.upstream[LOOPS_STAGE] / LOOPS_FILE).is_file()
    findings = [*_check_loops_held(run), *_check_loop_lights(run), *_check_loop_sizes(run)] if loops_built else []
    if run.settings["export.godot"].get("project"):
        return findings
    return [*findings, Finding(code="export.no_target", message="no Godot project to export into",
                               position=Position(asset=run.asset_id, stage="export"), owner_action=_NO_TARGET)]


ROOM = KindSpec(
    name="room",
    description="A background scene with Layers, Masks and Markers, in top or side view.",
    params=(
        ParamSpec(
            name="view",
            type="choice",
            description="Top-down or side-view room.",
            required=True,
            choices=["top", "side"],
        ),
    ),
    stages=chain(
        StageSpec(
            name="brief",
            description="Size, mood, Exits and notes; renders the generation prompt from the Project's room template.",
            inputs=StageInputs(settings=["project.tile"]),
            params=(
                ParamSpec(name="width", type="int", description="Width in px.", default=640, minimum=1),
                ParamSpec(name="height", type="int", description="Height in px.", default=368, minimum=1),
                ParamSpec(name="mood", type="str", description="Mood words for the prompt.", default=""),
                ParamSpec(name="notes", type="str", description="Notes for the prompt.", default=""),
                ParamSpec(name="exits", type="str", default="",
                          description="The room's Exits for the prompt, as `name:side` separated by commas, a side being "
                                      "top, right, bottom or left (`door:top, stairs:left`)."),
                ParamSpec(name="canvas_width", type="int", default=1376, minimum=1,
                          description="Width in px of the image the prompt asks for."),
                ParamSpec(name="canvas_height", type="int", default=768, minimum=1,
                          description="Height in px of the image the prompt asks for."),
            ),
            checks=(CheckSpec(code="brief.size_not_tiles", description="The size is a whole number of tiles."),),
            owner_input="Writes the brief.",
            available_from="M1",
            run=_brief,
            check=_check_brief,
            project_files=brief_project_files,
        ),
        StageSpec(
            name="source",
            description="Generated Variants or an imported image. The Owner chooses the Source between several; a lone "
                        "Variant is picked by the Command `next` names, which needs no judgement.",
            inputs=StageInputs(files=["src/*.png"]),
            decisions=(PICK,),
            checks=(CheckSpec(code="source.not_picked", description="A Source has been picked."),),
            owner_input="Picks one Variant.",
            available_from="M1",
            image="source.png",
            run=run_source,
            needs_input=source_needs_input,
        ),
        StageSpec(
            name="fit",
            description="Grid detection, or a downscale at one scale on both axes that crops the rest, to the target size; "
                        "a grid output smaller than the brief is padded right and bottom with transparent pixels "
                        "(`fit.padded`; `masks` makes the strip solid). Records the Grid transform. Palette-free.",
            inputs=StageInputs(upstream=["source", "brief"]),
            params=FIT_PARAMS,
            checks=(
                CheckSpec(code="fit.size_mismatch", description="The output has the brief's exact size."),
                CheckSpec(code="fit.padded", description="The grid output was padded up to the brief (info)."),
            ),
            owner_input="Tunes the grid.",
            available_from="M1",
            image="fit.png",
            run=_fit,
            check=check_fit,
        ),
        StageSpec(
            name="layers",
            description="Lifts foreground objects into named Layers and fills the Plate behind them: click an object "
                        "(a Runner segments it, a Runner inpaints the hole, both pinned), or draw its exact shape with a "
                        "polygon (no segmentation), widen with `grow`, trim a rim "
                        "or add pixels with a brush, drop specks with `min_piece`. With no Decisions it is done, and the Plate is the fit image. Judge a lift "
                        "without looking: `kiripix probe layer-stats <asset>` gives each Layer's pixels, pieces "
                        "(with the pixels of any speck), holes, sort and a ready y-sort line.",
            # `fit` first: the clicks and trims are made on its image. Not `gpu`: the Runner calls take the lock
            # themselves (D10), and a build only reads their pinned results.
            inputs=StageInputs(upstream=["fit", "source"]),
            params=(GROW, MIN_PIECE, DIFFERENCE),
            decisions=LAYER_DECISIONS,
            checks=(
                CheckSpec(code="layers.recompose_mismatch", description="Plate and Layers recompose to the fit image."),
                CheckSpec(code="layers.plate_hole", description="The Plate has no holes."),
                CheckSpec(code="layers.stale_size", description="The Plate is the fit image's size; when the fit changed "
                                                                "size, the rest of the Check is skipped until a rebuild."),
            ),
            owner_input="Clicks objects to lift out, or draws their polygons; trims a rim with a brush.",
            available_from="M1",
            image="plate.png",
            run=run_layers,
            needs_input=layers_needs_input,
            check=check_layers,
            runner_calls=layers_runner_calls,
            layer_stats=LayerStatsHooks(read=read_layer_files, sort_stage="place", sort=_sort_positions, ysort=_ysort_line,
                                        polygon=polygon_region),
        ),
        StageSpec(
            name="masks",
            description="Paints the Masks: click-to-segment, flood, polygon, brush or an imported painted image.",
            inputs=StageInputs(upstream=["layers", "source", "fit"], settings=["masks"]),
            params=(ParamSpec(name="snap_cell", type="int", description="Snap to an N px grid; 0 is off.", default=0,
                              minimum=0),),
            decisions=(
                point_decision("click", "A segmentation click on a Mask: a positive click adds the object under it, and "
                               "a negative one takes the object under it away from the Mask, whichever Decision put it there (a "
                               "later positive click, flood or brush can add it back). Needs `run --rerun`.",
                               on_image=True, mask={"type": "string"}, positive={"type": "boolean"}),
                box_decision("box", "Segment the object a rough box holds, from (x0, y0) to (x1, y1) in target pixels, "
                             "both pixels included: the Runner snaps the box to the object's edges. For an object a "
                             "single click returns only a part of, or leaks from. A positive box adds the object to the "
                             "Mask, a negative one takes it away, as a click does. One Runner call, pinned; needs "
                             "`run --rerun`. Try it first: `kiripix probe segment-preview <asset> x0,y0,x1,y1`.",
                             on_image=True, mask={"type": "string"}, positive={"type": "boolean"}),
                _flood_decision(),
                _border_decision(),
                DecisionSpec(
                    name="import",
                    description="Take Masks from a painted image of the Plate's size, stored under "
                                "decisions/imports/ by its hash; the nearest defined colour decides each pixel. It "
                                "replaces each Mask its colours name, discarding earlier floods and brushes on "
                                "those Masks; later Decisions then edit the result.",
                    entry_schema={
                        "type": "object",
                        "properties": {"png": {"type": "string", "pattern": "^[0-9a-f]{64}$"}},
                        "required": ["png"],
                        "additionalProperties": False,
                    },
                ),
                DecisionSpec(
                    name="brush",
                    description="A brush stroke on one Mask, in target pixels.",
                    entry_schema={
                        "type": "object",
                        "properties": {
                            "mask": {"type": "string"},
                            "erase": {"type": "boolean"},
                            "radius": {"type": "integer", "minimum": 0},
                            "points": {"type": "array", "items": {"type": "array", "items": {"type": "integer"},
                                                                  "minItems": 2, "maxItems": 2}},
                        },
                        "required": ["mask", "erase", "radius", "points"],
                        "additionalProperties": False,
                    },
                ),
                DecisionSpec(
                    name="polygon",
                    description="Fill a polygon on one Mask, or clear it with `erase`: `points` are at least three "
                                "corners in target pixels, and the polygon closes itself. The pixels on its outline "
                                "are included, so a rectangle through its corner pixels fills exactly that box; a "
                                "self-crossing polygon follows the even-odd rule (where it overlaps itself it is "
                                "clear); points outside the Mask are clipped. Like a brush stroke it depends on the "
                                "Mask, not on the Plate, so a changed Plate leaves it as it is. It replays in order.",
                    entry_schema={
                        "type": "object",
                        "properties": {
                            "mask": {"type": "string"},
                            "erase": {"type": "boolean"},
                            "points": {"type": "array", "minItems": 3,
                                       "items": {"type": "array", "items": {"type": "integer"},
                                                 "minItems": 2, "maxItems": 2}},
                        },
                        "required": ["mask", "erase", "points"],
                        "additionalProperties": False,
                    },
                ),
            ),
            checks=(
                CheckSpec(code="mask.not_binary", description="Every Mask is a 1-bit image."),
                CheckSpec(code="mask.none_painted", description="Some Mask has been painted (info)."),
                CheckSpec(code="masks.open_edge", description="No room edge is left without a wall (info)."),
            ),
            owner_input="Clicks and brushes.",
            available_from="M1",
            run=_masks,
            needs_input=_masks_needs_input,
            check=_check_masks,
            runner_calls=_masks_runner_calls,
            segment=SegmentHooks(call=_preview_call, to_target=_preview_to_target, box_call=_preview_box_call),
        ),
        StageSpec(
            name=NORMALS_STAGE,
            description="The room's normal map, for a light in the game (ADR 0014). `mode` `off` (the default) is done with "
                        "no output and no Runner call; `depth` runs the depth Runner on the Source (one pinned call, "
                        "its input `size` in the key), maps the depth through the Grid to target pixels, refills it per "
                        "Layer outside the Layer's alpha, and takes Sobel, `strength`, `deadzone` and `levels` to one "
                        "`normal.png`: the room's size, each pixel the normal of its front-most Layer, in Godot's "
                        "encoding, never palette-mapped. `depth.png` is the height as a picture, for the review. A "
                        "`flatten` Decision makes a brush or polygon face the camera; an Override paints normals by "
                        "hand. Only `export` reads it, and a palette change leaves it as it is. Judge it without Godot: "
                        "`kiripix preview <asset> --stage normals`, and `--overlay lit` for the room lit from a corner.",
            inputs=StageInputs(upstream=["layers", "source", "fit", MASKS_STAGE], settings=["body"]),
            params=NORMALS_PARAMS,
            decisions=(flatten_decision(),),
            checks=NORMALS_CHECKS,
            owner_input="Turns `mode` to `depth` on a room that is lit, accepts the depth result, and flattens what should face the camera.",
            available_from="M6",
            image=NORMAL_FILE,
            run=run_normals,
            needs_input=normals_needs_input,
            check=check_normals,
            runner_calls=normals_runner_calls,
        ),
        StageSpec(
            name="palette",
            description="Maps the composite to the palette in OKLab and removes orphan pixels.",
            inputs=StageInputs(upstream=["layers"], settings=["palette"]),  # ADR 0004: not `masks`
            params=PALETTE_PARAMS,
            checks=(
                CheckSpec(code="palette.off_palette", description="Every pixel is a palette colour."),
                CheckSpec(code="palette.mapping_error", description="The palette maps the image without a high error."),
                CheckSpec(code="layers.recompose_mismatch", description="Plate and Layers still recompose exactly."),
                CheckSpec(code="palette.stale_size", description="palette.png is the size of the Plate and Layers it "
                                                                 "was mapped with; when not, they aren't compared."),
            ),
            owner_input="Tunes the sliders.",
            available_from="M1",
            image="palette.png",
            run=run_room_palette,
            after_overrides=palette_after_overrides,
            check=check_room_palette,
        ),
        StageSpec(
            name="looks",
            description="A room's other appearances (a door shut, a lamp unlit). Each Look is an edit of the Source: "
                        "`kiripix import <asset> <png> --look <look>`, then `kiripix pick <asset> <variant> --look "
                        "<look>`. The Stage fits and registers the edit, maps it with the palette Stage's own "
                        "parameters, and cuts it to the Look's region: a `polygon`, a `brush`, or a `difference` over a "
                        "box that picks out what the edit really redrew (measured before the palette). The Look's "
                        "image is written cropped to the region, in one piece for the Plate and one per Layer the "
                        "region meets. A Look may have a `solid` Mask of its own. A new edit makes only this Stage "
                        "stale; a palette change rebuilds the Looks, a refit or a Layer change puts a `difference` in "
                        "needs-review. No Looks: done.",
            # `layers` first: a `difference` is made on the Plate, so a refit or a Layer change replays it, and a palette change doesn't
            inputs=StageInputs(files=[f"{LOOKS_DIR}/**/*.png"],
                               upstream=["layers", "palette", "source", "fit", MASKS_STAGE], settings=["palette"]),
            params=LOOK_PARAMS,
            decisions=LOOK_DECISIONS,
            checks=LOOK_CHECKS,
            owner_input="Imports an edit of the room, picks it, and marks where it changes the room.",
            available_from="M4",
            run=run_looks,
            needs_input=looks_needs_input,
            check=check_looks,
        ),
        StageSpec(
            name="loops",
            version=2,  # 2: a frame Loop on the Plate keeps in its strips only what differs from frame 0 (ticket 0403)
            description="A room's Loops: parts that play by themselves, over and over, cut to a region. " + LOOP_TEXT
                        + " Here a Loop is a colour cycle: chosen palette colours step through a list (`rotate`) or "
                        "along their ramps and back (`pulse`) inside the region, on the room's own mapped pixels, so "
                        "frame 0 is the room. The Stage writes each Loop's distinct frames as strips, one per piece "
                        "(Plate, and each foreground Layer the region meets), the cycle's index image and `loops.json` "
                        "with the `sequence` of (frame, ticks) that `timing` expands to. The region is a `polygon`, a "
                        "`brush` or a `flood`. A palette change rebuilds the Loops; a refit or a Layer change puts a "
                        "`flood` in needs-review. No Loops: done. `place` and `reach` don't read it.",
            # `layers` first: a `flood` is made on the fitted room, so a refit or a Layer change replays it, and a palette change doesn't
            inputs=StageInputs(files=[KIT_GLOB], upstream=["layers", "palette", "source", "fit", MASKS_STAGE, LOOKS_STAGE],
                               settings=["palette", "project.resolution"]),
            decisions=LOOP_DECISIONS,
            checks=LOOP_CHECKS,
            owner_input="Declares a Loop, marks its region, and picks its colours and timing.",
            available_from="M4",
            run=run_loops,
            needs_input=loops_needs_input,
            decisions_view=apply_loop_edits,
            check=check_loops,
            review=kits_moved,
            review_reason=KIT_REVIEW_REASON,
        ),
        StageSpec(
            name="place",
            version=5,  # 2: markers.json has `links` (ticket 0265); 3: schema 3, `look` on a Marker, and the Looks' walkable (0314);
            # 4: schema 4, `one_way` on an Exit (0352); 5: no y-sort line of a removed Layer in markers.json (0417)
            description="Places Markers: Exits, Spawns, lights, emitters, areas (boxes), Links (two ends, for a hop, a "
                        "climb or a jump) and y-sort lines, one for each foreground Layer unless it is always above. A "
                        "light, an emitter or an interactable may belong to a Look (`look`). A Look with its own `solid` "
                        "gets its own walkable and clear Masks.",
            inputs=StageInputs(upstream=["palette", "layers", MASKS_STAGE, LOOKS_STAGE],
                               settings=["body", "masks", "project.tile", "palette"]),
            decisions=(_marker_decision(), _link_decision(), _above_decision(), _marker_remove_decision()),
            checks=(
                CheckSpec(code="marker.duplicate_id", description="Marker IDs are unique."),
                CheckSpec(code="marker.not_walkable", description="Exits and Spawns stand on walkable ground."),
                CheckSpec(code="marker.look_type", description="Only a light, an emitter or an interactable names a "
                                                               "`look`."),
                CheckSpec(code="marker.unknown_look", description="A Marker's `look` names a built Look."),
                CheckSpec(code="layer.no_ysort", description="Every foreground Layer has a y-sort line or is above."),
                CheckSpec(code="ysort.unknown_layer", description="Every y-sort line or flag names a Layer of the room."),
                CheckSpec(code="ysort.no_layer", description="Every y-sort line names the Layer it sorts (warning)."),
                CheckSpec(code="marker.ysort_no_layer", description="No y-sort line names a removed Layer; one that does "
                                                                    "isn't exported (warning)."),
                CheckSpec(code="ysort.sloped", description="A y-sort line's ends are within half a tile in y (warning)."),
                CheckSpec(code="ysort.extra_line", description="A Layer has one y-sort line; a later one sorts nothing "
                                                               "(warning)."),
                CheckSpec(code="place.emitter_colour_off_palette", description="An emitter's colours are on the "
                                                                              "palette."),
                CheckSpec(code="place.emitter_outside_room", description="An emitter's shape and direction lie within "
                                                                         "the room (warning)."),
                CheckSpec(code="place.emitter_shape_invalid", description="An emitter's shape has a size: a polygon "
                                                                          "three points, a line a length."),
                CheckSpec(code="link.outside", description="Both ends of a Link lie within the room."),
                CheckSpec(code="link.not_walkable", description="Both ends of a Link stand on walkable ground."),
                CheckSpec(code="link.same_place", description="A Link's ends are at least a tile apart (warning)."),
                CheckSpec(code="area.outside_room", description="Every area lies within the room."),
                CheckSpec(code="area.no_walkable", description="An area marked walkable holds a walkable pixel."),
                CheckSpec(code="area.ambiguous_cells", description="No cell of an area with a `cell` is half covered by "
                                                                   "solid or pit (info)."),
            ),
            owner_input="Places Markers.",
            available_from="M1",
            run=_place,
            needs_input=_place_needs_input,
            check=_check_place,
            markers=_markers_and_links,
            sort=_sort_positions,
        ),
        StageSpec(
            name="reach",
            version=3,  # 2: the flood crosses Links, and the report lists them (ticket 0266); 3: a flood per Look with its
            # own `solid`, and `report.json` schema 1 (ticket 0315)
            description="Reachability of every Marker for the Body's footprint.",
            inputs=StageInputs(upstream=["place", MASKS_STAGE, LOOKS_STAGE], settings=["body"]),
            params=(ParamSpec(name="step", type="int", description="Flood step in px. 1 is exact; a longer one can "
                              "miss a gap the Body fits only at one exact offset.", default=1, minimum=1),),
            checks=(
                CheckSpec(code="reach.unreachable_marker", description="Every Spawn and Exit is reachable."),
                CheckSpec(code="reach.unreachable_link", description="Every Link can be reached (one end, or the "
                          "`from` end of a one-way Link)."),
                CheckSpec(code="reach.link_joins", description="The Links that join ground the Body can't walk "
                          "between (info)."),
                CheckSpec(code="reach.unreachable_island", description="All walkable ground is reachable (warning)."),
                CheckSpec(code="reach.island_under_look", description="A room island some Look reaches (info)."),
                CheckSpec(code="reach.look_island", description="Ground only a Look makes walkable is reachable under "
                                                                "it (warning)."),
                CheckSpec(code="reach.look_cuts_off", description="A Spawn or Exit the room reaches is reachable under "
                                                                  "each Look (info)."),
                CheckSpec(code="area.not_reached", description="A walkable area has walkable ground the Body can reach "
                                                               "(warning; info when a Look reaches it)."),
                CheckSpec(code="reach.narrow_gap", description="The narrowest gaps in solid (info)."),
            ),
            available_from="M1",
            run=_reach,
            needs_input=_reach_needs_input,
            check=_check_reach,
            reach=ReachHooks(marker_stage="place", masks_stage=MASKS_STAGE, unsupported=_reach_unsupported,
                             targets=_flood_targets_of, report=_reach_probe),
        ),
        StageSpec(
            name="export",
            version=6,  # 6: schema 15, `normals` and the cut normal maps (0342); 5: schema 14, `one_way` on an Exit (0352); 2: room.json schema 11, with `links` (ticket 0267); 3: schema 12, a Look's Markers, navigation and
            # added and cleared Masks, and the scene's split `solid` (ticket 0316); 4: schema 13, every painted Mask (0345)

            description="Builds what the game gets: the mapped Plate, collision shapes, navigation polygon and Markers, and "
                        "for each Look with its own `solid` what it adds, clears and navigates. "
                        "`kiripix export` then writes them into the Godot project.",
            inputs=StageInputs(upstream=["reach", "place", "palette", MASKS_STAGE, LOOKS_STAGE, LOOPS_STAGE, NORMALS_STAGE],
                               settings=["export.godot", "masks"]),
            params=(ParamSpec(name="tolerance", type="float", description="How far collision and navigation outlines "
                              "may stray from the Mask, in px. 0 keeps every corner.", default=1.0, minimum=0),),
            checks=(
                CheckSpec(code="export.no_target", description="The export target is set."),
                CheckSpec(code="exit.unpaired", description="Every Exit points to an Exit that points back."),
                CheckSpec(code="export.loop_held", description="No Loop is held: a held Loop isn't exported, so the room "
                                                               "isn't either."),
                CheckSpec(code="loop.light_unknown", description="A Loop's `light` names a light Marker of the room."),
                CheckSpec(code="export.loop_too_large", description="A Loop's strip, wrapped into rows, is no larger than "
                                                                      "4096 x 4096 px."),
            ),
            output_root="out",
            available_from="M1",
            run=_export,
            needs_input=_export_needs_input,
            check=_check_export,
        ),
    ),
)
