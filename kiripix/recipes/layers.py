"""The room's `layers` Stage (spec §6.1, §7, ticket 0043): lift foreground objects into Layers and fill the Plate behind.

A positive `click` on a Layer ID segments the object under it (one SEGMENTER call per click), in the same way as in
`masks`, and the segments of one Layer ID are added together. A negative click is its own call too, and takes its segment
away from that Layer at its place in the replay (ticket 0070). A `box` is the same for a rough box: one call, snapped to the
object's edges by the Runner, positive or negative (ticket 0079).
The segmentation's alpha is widened by `grow` target pixels, only where it was partial (D2). The hole in the Plate is the
union of those alphas; each connected hole gets one INPAINTER call on the Source, cropped around it, so a new object keeps
the earlier objects' pinned results. The fill maps to the target the way `fit` maps the Source.

A `trim` Decision is a brush stroke, in target pixels, on one Layer's alpha: it takes those pixels out of the Layer and
gives them back to the Plate (D1). It replays in order with the clicks. It changes no Runner call: the fill was made for
the hole before trimming, and a trimmed pixel takes the fit image's colour in the Plate.

A `polygon` Decision (ticket 0416) is an exact shape, in target pixels, edges included: a positive one adds every opaque
pixel inside it, from the fit image, to the Layer (and may start one, as a positive click does), so its hole gets a fill
of its own as an `add`'s does; a negative one sends those pixels back to the Plate, as a trim does. With a
`colour_tolerance`, only the pixels farther than it (OKLab) from the colour at its `background` point count. It needs no
segmentation.

An `add` Decision is the opposite brush stroke: those pixels, taken from the fit image, join the Layer and leave the Plate
(ticket 0087). It widens the hole, so the fill for it is a Runner call of its own. `min_piece` then sends every 8-connected
piece of a Layer under that many pixels back to the Plate, after the replay and before the hole is filled; it moves no hole
the fills were made for, so it makes no Runner call.

Layer pixels are the fit image cut by alpha, the hole equals the union of the alphas, and the Plate outside the hole is the
fit image, so Plate and Layers recompose exactly (ADR 0004). With no Decisions the Plate is a byte copy of the fit image.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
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

import kiripix.runners as runners
from kiripix.checks import Finding, Position
from kiripix.ops import (
    Grid,
    connected_regions,
    cut_by_alpha,
    grow_where_partial,
    mask_from_difference,
    mask_to_source,
    mask_to_target,
    paint_stroke,
    partial_cells,
    polygon_pick,
    recompose,
    remove_small_pieces,
)
from kiripix.recipes.base import (
    PLATE,
    CurrentDecision,
    DecisionSpec,
    NeedsInput,
    ParamSpec,
    RunnerCall,
    StageFailure,
    StageRun,
    box_decision,
    point_decision,
)
from kiripix.recipes.common import (
    IMPORT_DIR,
    box_of,
    box_problem,
    padded_click,
    check_unchanged,
    click_groups,
    lift_call,
    mapped_as_fit,
    read_grid,
    read_rgba,
    runner_mask_on_source,
    stored_image,
    write_rgba,
)
from kiripix.recipes.hole import hole_mask, hole_params

LAYERS_STAGE = "layers"
DEFAULT_DIFFERENCE = 0.05
LAYER_ID ="^(?!plate$)[a-z0-9_]+$"  # `plate` is reserved for the Plate
LAYERS_FILE = "layers.json"
LAYERS_SCHEMA_VERSION = 1
FOREGROUND_FILE = "foreground.png"
FILL_MARGIN = 32  # Source px of context around a hole in a fill call
DEFAULT_GROW = 1

GROW = ParamSpec(
    name="grow",
    type="int",
    description="Widen each lifted Layer's alpha, and so its hole in the Plate, by this many target pixels, only where "
                "the Runner's alpha was partial. 0 widens nothing.",
    default=DEFAULT_GROW,
    minimum=0,
)

MIN_PIECE = ParamSpec(
    name="min_piece",
    type="int",
    description="After the Decisions replay, an 8-connected piece of a Layer under this many target pixels goes back to "
                "the Plate (the pieces `probe layer-stats` counts as small). 0 removes nothing.",
    default=0,
    minimum=0,
)

DIFFERENCE = ParamSpec(
    name="difference",
    type="float",
    description="With a `plate` Decision: the OKLab distance above which a Source pixel differs between the full image "
                "and the Plate image. A connected region of the difference becomes a Layer when the Owner clicks it.",
    default=DEFAULT_DIFFERENCE,
    minimum=0,
    maximum=1,
)


def layer_file(layer: str) -> str:
    return f"layer.{layer}.png"


def read_layers(folder: Path, asset: str) -> list[dict[str, Any]]:
    """The Layers a built `layers.json` in `folder` lists: `id`, `file` and `pixels`, in order of first click. An older
    file is refused, naming the rebuild."""
    built = json.loads((folder / LAYERS_FILE).read_text(encoding="utf-8"))
    if built.get("schema_version") != LAYERS_SCHEMA_VERSION:
        raise StageFailure(f"{LAYERS_FILE} has schema_version {built.get('schema_version')}; this Kiripix reads "
                           f"{LAYERS_SCHEMA_VERSION}. Rebuild it: kiripix run {asset} {LAYERS_STAGE} --force")
    listed: list[dict[str, Any]] = built["layers"]
    return listed


def read_removed(folder: Path) -> list[str]:
    """The Layers a built `layers.json` in `folder` says were removed; none for a file made before `remove`."""
    built = json.loads((folder / LAYERS_FILE).read_text(encoding="utf-8"))
    return [str(layer) for layer in built.get("removed", [])]


def read_layer_files(folder: Path, asset: str) -> tuple[list[tuple[str, Path]], list[str]]:
    """The built Layers in `folder` as (ID, PNG file), in order, and the removed IDs. None for a folder with no build."""
    if not (folder / LAYERS_FILE).is_file():
        return [], []
    return [(str(entry["id"]), folder / str(entry["file"])) for entry in read_layers(folder, asset)], read_removed(folder)


def hole_of(alphas: list[np.ndarray], shape: tuple[int, ...]) -> np.ndarray:
    """The hole behind the Layers: the union of their alphas (each a bool Mask, or an RGBA image's alpha above 0)."""
    hole = np.zeros(shape[:2], dtype=np.bool_)
    for alpha in alphas:
        hole |= alpha[..., 3] > 0 if alpha.ndim == 3 else alpha
    return hole


def click_decision() -> DecisionSpec:
    return point_decision(
        "click",
        "Lift an object into a foreground Layer: a positive click on a Layer ID segments the object under it, and a "
        "negative one takes the object under it away from the Layer, wherever it came from; a later positive click can "
        "add it back. The Layer ID is lower-case letters, digits and "
        "underscores, and `plate` is reserved. The Plate is filled behind the lifted object. Needs `run --rerun`.",
        on_image=True, layer={"type": "string", "pattern": LAYER_ID}, positive={"type": "boolean"},
    )


def layer_box_decision() -> DecisionSpec:
    return box_decision(
        "box",
        "Lift the object a rough box holds into a foreground Layer, from (x0, y0) to (x1, y1) in target pixels, both "
        "pixels included: the Runner snaps the box to the object's edges. For an object a single click returns only a "
        "part of, or leaks from. A positive box adds the object to the Layer and a negative one takes it away, as a "
        "click does. One Runner call, pinned; needs `run --rerun`. Try it first: `kiripix probe segment-preview <asset> "
        "x0,y0,x1,y1`. Not with a `plate` Decision.",
        on_image=True, layer={"type": "string", "pattern": LAYER_ID}, positive={"type": "boolean"},
    )


def trim_decision() -> DecisionSpec:
    return DecisionSpec(
        name="trim",
        description="A brush stroke, in target pixels, on one Layer's alpha: those pixels leave the Layer and go back "
                    "to the Plate, for a rim the segmentation left. It replays in order with the clicks, and needs no "
                    "Runner call.",
        entry_schema={
            "type": "object",
            "properties": {
                "layer": {"type": "string", "pattern": LAYER_ID},
                "radius": {"type": "integer", "minimum": 0},
                "points": {"type": "array", "items": {"type": "array", "items": {"type": "integer"}, "minItems": 2,
                                                       "maxItems": 2}, "minItems": 1},
            },
            "required": ["layer", "radius", "points"],
            "additionalProperties": False,
        },
        on_image=True,
    )


def add_decision() -> DecisionSpec:
    return DecisionSpec(
        name="add",
        description="A brush stroke, in target pixels, on one Layer's alpha, the opposite of `trim`: those pixels, taken "
                    "from the fit image with full alpha, join the Layer and leave the Plate. It replays in order with "
                    "the clicks and trims. It changes the hole, so the Plate's fill can need a new Runner call: an "
                    "unpinned fill needs `run --rerun` and lands in needs-review.",
        entry_schema={
            "type": "object",
            "properties": {
                "layer": {"type": "string", "pattern": LAYER_ID},
                "radius": {"type": "integer", "minimum": 0},
                "points": {"type": "array", "items": {"type": "array", "items": {"type": "integer"}, "minItems": 2,
                                                       "maxItems": 2}, "minItems": 1},
            },
            "required": ["layer", "radius", "points"],
            "additionalProperties": False,
        },
        on_image=True,
    )


_POINT = {"type": "array", "items": {"type": "integer", "minimum": 0}, "minItems": 2, "maxItems": 2}


def _polygon_problem(data: dict[str, Any]) -> str | None:
    if ("colour_tolerance" in data) != ("background" in data):
        return "`colour_tolerance` and `background` go together: the tolerance is measured from the background's colour"
    return None


def polygon_decision() -> DecisionSpec:
    return DecisionSpec(
        name="polygon",
        description="Lift an exact shape: `points` are at least three corners in target pixels, the polygon closes "
                    "itself and its outline is included (as in `masks`). A positive polygon adds every opaque pixel "
                    "inside it, taken from the fit image with full alpha, to the Layer, and may start a new Layer as a "
                    "positive click does; a negative one sends those pixels back to the Plate. With `colour_tolerance` "
                    "(an OKLab distance) and `background` ([x, y]), only the pixels farther than it from the colour at "
                    "`background` count, so a rough polygon round a table leaves its floor behind. It replays in order "
                    "with the clicks, boxes and brushes and needs no segmentation; a positive one changes the hole, so "
                    "the Plate's fill can need a new Runner call: an unpinned fill needs `run --rerun` and lands in "
                    "needs-review. A positive one can't be used with a `plate` Decision (nothing fills its hole there); "
                    "a negative one can. Try it first: `kiripix probe polygon-preview <asset> <layer> x,y x,y x,y`.",
        entry_schema={
            "type": "object",
            "properties": {
                "layer": {"type": "string", "pattern": LAYER_ID},
                "points": {"type": "array", "items": {"type": "array", "items": {"type": "integer"}, "minItems": 2,
                                                       "maxItems": 2}, "minItems": 3},
                "positive": {"type": "boolean"},
                "colour_tolerance": {"type": "number", "minimum": 0, "maximum": 1},
                "background": _POINT,
            },
            "required": ["layer", "points", "positive"],
            "additionalProperties": False,
        },
        on_image=True,
        problem=_polygon_problem,
    )


def polygon_region(fit: np.ndarray, data: dict[str, Any]) -> np.ndarray:
    """The opaque pixels of the fit image a `polygon` Decision's `data` picks (the `polygon-preview` Probe's answer too)."""
    background = data.get("background")
    picked: np.ndarray = polygon_pick(fit, [(int(x), int(y)) for x, y in data["points"]],
                                      None if background is None else (int(background[0]), int(background[1])),
                                      float(data.get("colour_tolerance", 0.0)))
    return picked & (fit[..., 3] == 255)


def remove_decision() -> DecisionSpec:
    return DecisionSpec(
        name="remove",
        description="Remove a lifted Layer: its pixels go back to the Plate as if it had never been lifted, and its "
                    "earlier clicks and trims stop counting. A later positive click on the same Layer ID starts a new "
                    "Layer. Its y-sort line and always-above flag in `place` stop counting too, and the line isn't "
                    "exported (`marker.ysort_no_layer` warns). They name the Layer's ID, not one lift of it: lifted again "
                    "under the same ID, the Layer is sorted by them again. Refused for a Layer "
                    "already exported to the game (its ID is frozen). Undo brings the Layer back.",
        entry_schema={
            "type": "object",
            "properties": {"layer": {"type": "string", "pattern": LAYER_ID}},
            "required": ["layer"],
            "additionalProperties": False,
        },
    )


DECISIONS = (PLATE, click_decision(), layer_box_decision(), trim_decision(), add_decision(), polygon_decision(),
             remove_decision())


def plate_hash(run: StageRun) -> str | None:
    """The stored Plate image the latest `plate` Decision names: the Layers come from a difference, not a Runner."""
    found = [d for d in run.decisions if d.name == PLATE.name]
    return str(found[-1].data["png"]) if found else None


def _plate_needs_input(run: StageRun, png_hash: str) -> NeedsInput | None:
    undo = f"Undo it: kiripix undo {run.asset_id} {LAYERS_STAGE}"
    path = stored_image(run, png_hash)
    if not path.is_file():
        return NeedsInput(f"the plate Decision names {'/'.join(IMPORT_DIR)}/{path.name}, which is missing",
                          owner_action=f"{undo}.")
    source = run.upstream["source"] / "source.png"
    if not source.is_file():
        return None
    with Image.open(path) as image, Image.open(source) as full:
        if image.size != full.size:
            return NeedsInput(f"the Plate image is {image.width}x{image.height} but the Source is "
                              f"{full.width}x{full.height}",
                              owner_action=f"{undo}, then import a Plate image of the Source's size.")
    return None


def _lifting(run: StageRun) -> tuple[CurrentDecision, ...]:
    return tuple(d for d in run.decisions if d.name in ("click", "box", "polygon", "trim", "add", "remove"))


def _relevant(run: StageRun) -> tuple[CurrentDecision, ...]:
    """The lifting Decisions; the `plate` Decision only changes where a click gets its Layer (ticket 0044). A `remove`
    drops the Layer's earlier clicks and trims, and itself, so a removed Layer makes no segmentation or fill call and a
    later click on its ID starts afresh (ticket 0091)."""
    kept: list[CurrentDecision] = []
    for decision in _lifting(run):
        if decision.name == "remove":
            kept = [d for d in kept if d.data["layer"] != decision.data["layer"]]
        else:
            kept.append(decision)
    return tuple(kept)


def _lifts(decision: CurrentDecision) -> bool:
    """Whether the Decision can start a Layer: a positive click, box or polygon."""
    return decision.name in ("click", "box", "polygon") and bool(decision.data["positive"])


def removed_layers(run: StageRun) -> list[str]:
    """The Layers a `remove` took out and no later positive click, box or polygon lifted again, in order of removal."""
    gone: dict[str, None] = {}
    for decision in _lifting(run):
        layer = str(decision.data["layer"])
        if decision.name == "remove":
            gone[layer] = None
        elif _lifts(decision):
            gone.pop(layer, None)
    return list(gone)


def needs_input(run: StageRun) -> NeedsInput | None:
    read = read_grid(run)
    undo = f"Undo it: kiripix undo {run.asset_id} {LAYERS_STAGE}"
    png_hash = plate_hash(run)
    if png_hash is not None and (wrong := _plate_needs_input(run, png_hash)) is not None:
        return wrong
    lifted: set[str] = set()
    for decision in _lifting(run):
        layer = str(decision.data["layer"])
        if decision.name == "remove":
            if layer not in lifted:
                return NeedsInput(f"the remove of {layer} comes before any click lifted {layer}", owner_action=f"{undo}.")
            lifted.discard(layer)
        elif _lifts(decision):
            lifted.add(layer)
    seen: set[str] = set()
    for group in click_groups(_relevant(run)):
        first = group[0]
        layer = str(first.data["layer"])
        if first.name in ("trim", "add"):
            if layer not in seen:
                return NeedsInput(f"the {first.name} on {layer} comes before any click lifted {layer}",
                                  owner_action=f"{undo}.")
            continue
        if first.name == "polygon":
            if not first.data["positive"] and layer not in seen:
                return NeedsInput(f"the negative polygon on {layer} comes before anything lifted {layer}",
                                  owner_action=f"{undo}.")
            if first.data["positive"] and png_hash is not None:
                # nothing fills its hole: the Plate image is the full image wherever the difference doesn't reach
                return NeedsInput(f"the positive polygon on {layer} can't be used with a plate Decision, whose Plate "
                                  f"image fills only the regions the full image and it differ in; click a region, or "
                                  f"trim with a negative polygon", owner_action=f"{undo}.")
            seen.add(layer)
            background = first.data.get("background")
            if background is not None and read is not None and not (
                    int(background[0]) < read[0].width and int(background[1]) < read[0].height):
                return NeedsInput(f"the polygon's background point ({background[0]}, {background[1]}) is outside the "
                                  f"{read[0].width}x{read[0].height} fit image", owner_action=f"{undo}.")
            continue
        if not first.data["positive"] and layer not in seen:
            # A Layer has no source but its positive clicks, so there is nothing yet to take away from.
            where = (f"box ({first.data['x0']}, {first.data['y0']}) to ({first.data['x1']}, {first.data['y1']})"
                     if first.name == "box" else f"click at ({first.data['x']}, {first.data['y']})")
            return NeedsInput(f"the negative {where} comes before any positive click lifted {layer}",
                              owner_action=f"{undo}.")
        seen.add(layer)
        if first.name == "box":
            if png_hash is not None:
                return NeedsInput(f"the box on {layer} can't be used with a plate Decision, which lifts by the "
                                  f"difference between two images", owner_action=f"{undo}.")
            corners = box_of(first)
            problem = (box_problem(corners, read[0].width, read[0].height, read[0].pad_right, read[0].pad_bottom)
                       if read is not None else None)
            if problem is not None:
                return NeedsInput(f"the box ({corners[0]}, {corners[1]}) to ({corners[2]}, {corners[3]}) {problem}",
                                  owner_action=f"{undo}.")
            continue
        for decision in group:
            x, y = int(decision.data["x"]), int(decision.data["y"])
            if read is not None and not (x < read[0].width and y < read[0].height):
                return NeedsInput(f"the click at ({x}, {y}) is outside the {read[0].width}x{read[0].height} fit image",
                                  owner_action=f"{undo}.")
            if read is not None and padded_click(read[0], x, y):
                return NeedsInput(f"the click at ({x}, {y}) is in the padded strip of the fit image, which has no "
                                  "Source pixels", owner_action=f"{undo}.")
    if png_hash is not None and read is not None:
        return _missed_click(run, read, png_hash, undo)
    return None


def _missed_click(run: StageRun, read: tuple[Grid, dict[str, Any]], png_hash: str, undo: str) -> NeedsInput | None:
    """A click on the difference path that isn't on any region the full image and the Plate image differ in."""
    fit_path = run.upstream["fit"] / "fit.png"
    if not fit_path.is_file() or not (run.upstream["source"] / "source.png").is_file():
        return None
    try:
        difference = _difference(run, read, png_hash, read_rgba(fit_path)[..., 3] == 255)
    except StageFailure:
        return None  # a Plate image changed after import: the run fails and says so
    for decision in (d for d in _relevant(run) if d.name == "click"):
        x, y = int(decision.data["x"]), int(decision.data["y"])
        if difference.label[y, x] < 0:
            return NeedsInput(f"the click at ({x}, {y}) is not on a region the full image and the Plate image differ "
                              f"in", owner_action=f"{undo}, or lower `difference`: kiripix set {run.asset_id} "
                                                  f"{LAYERS_STAGE} difference=<lower>.")
    return None


@dataclass
class _Lift:
    """What the Decisions lift, from the pinned segmentations, in target pixels."""

    layers: dict[str, np.ndarray] = field(default_factory=dict)  # each Layer's final alpha, in order of first click
    fills: list[tuple[RunnerCall, np.ndarray]] = field(default_factory=list)  # each fill call, and its hole's target Mask
    mapped_plate: np.ndarray | None = None  # on the difference path: the Plate image mapped to the target, no fills


def _clicks_of(group: list[CurrentDecision]) -> list[dict[str, Any]]:
    """What decided a lift, for the fill's key: a click's point, a box's corners. A click's entry is what it always was."""
    return [{"box": list(box_of(d)), "positive": d.data["positive"]} if d.name == "box"
            else {"x": d.data["x"], "y": d.data["y"], "positive": d.data["positive"]} for d in group]


@dataclass
class _Difference:
    """Where the full image and the Plate image differ, mapped to the target through the Grid transform."""

    label: np.ndarray  # each target pixel's connected region of the difference, or -1
    partial: np.ndarray
    mapped_plate: np.ndarray


def _difference(run: StageRun, read: tuple[Grid, dict[str, Any]], png_hash: str, opaque: np.ndarray) -> _Difference:
    grid, record = read
    path = stored_image(run, png_hash)
    check_unchanged(path, png_hash)
    full, plate = read_rgba(run.upstream["source"] / "source.png"), read_rgba(path)
    difference = mask_from_difference(full, plate, float(run.params["difference"]))
    label = np.full(opaque.shape, -1, dtype=np.int64)
    for number, region in enumerate(connected_regions(mask_to_target(difference, grid) & opaque)):
        label[region[:, 0], region[:, 1]] = number
    mapped = mapped_as_fit(record, grid, plate)
    return _Difference(label, partial_cells(difference, grid), mapped)


def _region_at(run: StageRun, difference: _Difference, x: int, y: int) -> np.ndarray:
    number = difference.label[y, x]
    if number < 0:  # `needs_input` stops this first; kept so a run never lifts nothing in silence
        raise StageFailure(f"the click at ({x}, {y}) is not on a region the full image and the Plate image differ in; "
                           f"undo it (kiripix undo {run.asset_id} {LAYERS_STAGE}), or lower `difference`")
    result: np.ndarray = difference.label == number
    return result


def _lift(run: StageRun, read: tuple[Grid, dict[str, Any]]) -> _Lift | None:
    """The Layers' alphas and the fill calls, or None while a segmentation isn't pinned yet."""
    grid, record = read
    source = run.upstream["source"] / "source.png"
    fit = read_rgba(run.upstream["fit"] / "fit.png")
    opaque = fit[..., 3] == 255
    grow = int(run.params["grow"])
    lift = _Lift()
    png_hash = plate_hash(run)
    difference = _difference(run, read, png_hash, opaque) if png_hash is not None else None
    if difference is not None:
        lift.mapped_plate = difference.mapped_plate
    # what each lifting Decision group decided, and its alpha before any trim: a click's grown alpha, or an add's stroke
    lifted: list[tuple[list[dict[str, Any]], np.ndarray]] = []
    for group in click_groups(_relevant(run)):
        run.check_cancel()
        layer = str(group[0].data["layer"])
        if group[0].name == "trim":
            data = group[0].data
            stroke = paint_stroke(np.zeros_like(opaque), [(int(x), int(y)) for x, y in data["points"]],
                                  int(data["radius"]))
            lift.layers[layer] = lift.layers[layer] & ~stroke
            continue
        if group[0].name == "add":
            data = group[0].data
            stroke = paint_stroke(np.zeros_like(opaque), [(int(x), int(y)) for x, y in data["points"]],
                                  int(data["radius"])) & opaque
            lift.layers[layer] = lift.layers[layer] | stroke
            if difference is None:
                lifted.append(([{"add": layer, "radius": int(data["radius"]), "points": data["points"]}], stroke))
            continue
        if group[0].name == "polygon":
            data = group[0].data
            region = polygon_region(fit, data)
            if not data["positive"]:
                lift.layers[layer] = lift.layers[layer] & ~region
                continue
            lift.layers[layer] = lift.layers.get(layer, np.zeros_like(opaque)) | region
            if difference is None:
                lifted.append(([{"polygon": layer, **{key: data[key] for key in ("points", "colour_tolerance",
                                                                                 "background") if key in data}}],
                               region))
            continue
        positive = bool(group[0].data["positive"])
        if difference is not None:  # one click names a connected region
            alpha = grow_where_partial(_region_at(run, difference, int(group[0].data["x"]), int(group[0].data["y"])),
                                       difference.partial, grow) & opaque
        else:
            path = run.pinned(lift_call(group, grid, source))
            if not path.is_file():
                return None
            with Image.open(path) as image:
                on_source = runner_mask_on_source(image, read)
            alpha = grow_where_partial(mask_to_target(on_source, grid), partial_cells(on_source, grid), grow) & opaque
        if not positive:  # takes its segment away from the Layer, whatever put it there
            lift.layers[layer] = lift.layers[layer] & ~alpha
            continue
        if difference is None:
            lifted.append((_clicks_of(group), alpha))
        lift.layers[layer] = lift.layers.get(layer, np.zeros_like(opaque)) | alpha
    min_piece = int(run.params["min_piece"])
    if min_piece > 0:  # after the replay, before the hole is filled: the fills' holes are the ones the Decisions made
        for layer, alpha in lift.layers.items():
            lift.layers[layer] = remove_small_pieces(alpha, min_piece)
    if difference is not None:
        return lift
    union = np.zeros_like(opaque)
    for _, alpha in lifted:
        union |= alpha
    source_width, source_height = record["source"]
    for region in connected_regions(union):
        run.check_cancel()
        hole = np.zeros_like(opaque)
        hole[region[:, 0], region[:, 1]] = True
        # What the Owner decided that made this hole: the clicks whose alpha lies in it. A new `grow` moves the hole but
        # not these, so a changed hole is "Runner input changed" rather than a call never made.
        clicks = [decided for decided, alpha in lifted if (alpha & hole).any()]
        params = hole_params(mask_to_source(hole, grid, int(source_width), int(source_height)), FILL_MARGIN)
        call = RunnerCall(runner=runners.INPAINTER, image=source, params=params, decisions=[{"fill": clicks}])
        lift.fills.append((call, hole))
    return lift


def runner_calls(run: StageRun) -> list[RunnerCall]:
    """The segmentations, and once they are all pinned, a fill for each hole they leave."""
    read = read_grid(run)
    source = run.upstream["source"] / "source.png"
    if read is None or not source.is_file() or not (run.upstream["fit"] / "fit.png").is_file() \
            or plate_hash(run) is not None or needs_input(run) is not None:  # a Plate image: no Runner call
        return []
    if not _relevant(run):
        return []
    segmentations = [lift_call(group, read[0], source) for group in click_groups(_relevant(run))
                     if group[0].name in ("click", "box")]
    lift = _lift(run, read)
    if lift is None:
        return segmentations
    return segmentations + [call for call, _ in lift.fills]


def _filled_plate(run: StageRun, read: tuple[Grid, dict[str, Any]], fit: np.ndarray, lift: _Lift,
                  hole: np.ndarray) -> np.ndarray:
    """The fit image with each hole filled: the fills pasted onto the Source, which `fit` maps again, the same way."""
    grid, record = read
    filled = read_rgba(run.upstream["source"] / "source.png")
    for call, _ in lift.fills:
        run.check_cancel()
        path = run.pinned(call)
        if not path.is_file():
            raise StageFailure("a fill has no pinned result; run it with --rerun")
        top, left, bottom, right = call.params["crop"]
        patch = read_rgba(path)
        if patch.shape[:2] != (bottom - top, right - left):
            raise StageFailure(f"the inpainting Runner returned {patch.shape[1]}x{patch.shape[0]}, not its "
                               f"{right - left}x{bottom - top} crop")
        inside = hole_mask(call.params, filled.shape[:2])[top:bottom, left:right]
        region = filled[top:bottom, left:right]
        region[inside] = patch[inside]
    mapped = mapped_as_fit(record, grid, filled)
    plate = fit.copy()
    plate[hole] = mapped[hole]
    return plate


def run_layers(run: StageRun) -> None:
    fit_path = run.upstream["fit"] / "fit.png"
    read = read_grid(run)
    fit = read_rgba(fit_path)
    height, width = fit.shape[:2]
    out = run.output_dir
    layers: dict[str, np.ndarray] = {}
    if read is not None and _relevant(run):
        lift = _lift(run, read)
        if lift is None:
            raise StageFailure("a segmentation isn't pinned yet; run it with --rerun")
        layers = lift.layers
        hole = hole_of(list(layers.values()), fit.shape)
        if lift.mapped_plate is not None:  # inside a hole the Plate image, everywhere else the fit image
            plate = fit.copy()
            plate[hole] = lift.mapped_plate[hole]
        else:
            plate = _filled_plate(run, read, fit, lift, hole)
        write_rgba(out / "plate.png", plate)
    else:
        shutil.copyfile(fit_path, out / "plate.png")
        hole = np.zeros((height, width), dtype=np.bool_)
    listed = []
    for layer, alpha in layers.items():
        run.check_cancel()
        write_rgba(out / layer_file(layer), cut_by_alpha(fit, alpha))
        listed.append({"id": layer, "file": layer_file(layer), "pixels": int(alpha.sum())})
    Image.fromarray(hole).save(out / FOREGROUND_FILE, format="PNG")
    # `removed` is for `place`, which ignores a y-sort line or flag of a removed Layer; an older file has none
    built = {"schema_version": LAYERS_SCHEMA_VERSION, "layers": listed, "removed": removed_layers(run)}
    (out / LAYERS_FILE).write_text(json.dumps(built, indent=2) + "\n", encoding="utf-8")


def _box(mask: np.ndarray, asset: str) -> Position:
    ys, xs = np.nonzero(mask)
    return Position(asset=asset, stage=LAYERS_STAGE, x=int(xs.min()), y=int(ys.min()),
                    width=int(xs.max() - xs.min() + 1), height=int(ys.max() - ys.min() + 1))


def check_layers(run: StageRun) -> list[Finding]:
    out = run.output_dir
    fit = read_rgba(run.upstream["fit"] / "fit.png")
    plate = read_rgba(out / "plate.png")  # as the Overrides painted it
    layers = [read_rgba(out / str(entry["file"])) for entry in read_layers(out, run.asset_id)]
    asset = run.asset_id
    if plate.shape != fit.shape:  # the fit changed (by hand, or not yet rebuilt): nothing here can be compared with it
        return [
            Finding(
                code="layers.stale_size",
                message=f"the Plate is {plate.shape[1]}x{plate.shape[0]} but the fit image is "
                        f"{fit.shape[1]}x{fit.shape[0]}, so the Layers were cut from another fit",
                fix=f"kiripix run {asset} {LAYERS_STAGE} --force",
            )
        ]
    hole = hole_of(layers, fit.shape)
    findings: list[Finding] = []
    unfilled = hole & (plate[..., 3] == 0)
    if unfilled.any():
        findings.append(
            Finding(
                code="layers.plate_hole",
                message=f"the Plate is transparent in {int(unfilled.sum())} px of the hole behind the Layers",
                position=_box(unfilled, asset),
                owner_action=f"Paint those pixels with an Override on {LAYERS_STAGE} (inside the hole, so the Layers "
                             f"still recompose), or lift again: undo the click and `kiripix run {asset} {LAYERS_STAGE} "
                             f"--rerun`.",
            )
        )
    differs = (recompose(plate, layers) != fit).any(axis=2)
    outside = differs & ~hole
    inside = differs & hole
    if outside.any():
        findings.append(
            Finding(
                code="layers.recompose_mismatch",
                message=f"the Plate differs from the fit image in {int(outside.sum())} px outside the Layers' hole, so "
                        f"Plate and Layers no longer recompose to it",
                position=_box(outside, asset),
                owner_action=f"Paint on the fit stage instead: an Override on {LAYERS_STAGE} may only paint inside the "
                             f"hole behind a Layer. Undo it: kiripix undo {asset} {LAYERS_STAGE}.",
            )
        )
    if inside.any():
        findings.append(
            Finding(
                code="layers.recompose_mismatch",
                message=f"a Layer differs from the fit image in {int(inside.sum())} px, so Plate and Layers no longer "
                        f"recompose to it",
                position=_box(inside, asset),
                fix=f"kiripix run {asset} {LAYERS_STAGE} --force",
            )
        )
    return findings
