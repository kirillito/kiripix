"""A `polygon` Decision on `layers` (ticket 0416, spec §6.1): the pixels inside an exact shape join a Layer (positive) or go
back to the Plate (negative), with no segmentation; `colour_tolerance` leaves a sampled background colour in the Plate;
`probe polygon-preview` shows what one would pick."""

import json
from typing import Any

import jsonschema
import numpy as np
from conftest import Kiripix, stage_status
from test_contract import schemas  # noqa: F401 - the `schemas` fixture
from test_layers_stage import (ROOM, accept, alpha_of, built_room, calls, click, findings_of, lift, out, recomposed,
                               rgba, trim)
from test_serve import Server, server  # noqa: F401 - the `server` fixture

CRATE_BOX = [[36, 20], [43, 20], [43, 28], [36, 28]]  # round the crate (37..42, 21..27) with a floor rim of 1 px


def polygon(project: Kiripix, layer: str, points: list[list[int]], positive: bool = True, expect: int = 0,
            **extra: Any) -> dict[str, Any]:
    data = {"layer": layer, "points": points, "positive": positive, **extra}
    return project.json("decide", ROOM, "layers", "--decision", json.dumps({"decision": "polygon", "data": data}),
                        expect=expect)


def box_mask(x0: int, y0: int, x1: int, y1: int) -> np.ndarray:
    mask = np.zeros((32, 48), dtype=np.bool_)
    mask[y0:y1 + 1, x0:x1 + 1] = True
    return mask


def test_a_positive_polygon_starts_a_layer_of_exactly_its_pixels_with_a_fill_and_no_segmentation(
        project: Kiripix) -> None:
    folder = built_room(project)
    polygon(project, "crate", CRATE_BOX)
    assert project.json("next", ROOM)["data"]["reason"] == "Runner not run yet", "the Plate's fill is a call"

    lift(project)

    assert (alpha_of(folder, "crate") == box_mask(36, 20, 43, 28)).all(), "every pixel inside, edges included"
    assert calls(project) == (0, 1)
    assert stage_status(project, ROOM)["layers"] == "needs-review"
    fit = rgba(folder / "work" / "fit" / "fit.png")
    assert (rgba(out(folder) / "layer.crate.png")[..., 3][box_mask(36, 20, 43, 28)] == 255).all()
    assert (recomposed(folder) == fit).all()
    assert findings_of(project) == []


def test_a_negative_polygon_returns_exactly_its_pixels_to_the_plate_with_no_runner_call(project: Kiripix) -> None:
    folder = built_room(project)
    click(project, "lamp", 8, 8)
    lift(project)
    accept(project)
    before, made = alpha_of(folder, "lamp"), calls(project)
    fit = rgba(folder / "work" / "fit" / "fit.png")

    polygon(project, "lamp", [[0, 0], [8, 0], [8, 31], [0, 31]], positive=False)  # the left part, through the lamp
    project.json("run", ROOM, "layers")

    after = alpha_of(folder, "lamp")
    assert (after == before & ~box_mask(0, 0, 8, 31)).all() and after[8, 9]
    assert calls(project) == made, "a negative polygon makes no Runner call"
    gone = before & ~after
    assert (rgba(out(folder) / "plate.png")[gone] == fit[gone]).all(), "back in the Plate as the fit image has it"
    assert (recomposed(folder) == fit).all()
    assert findings_of(project) == []


def test_with_a_colour_tolerance_the_sampled_background_stays_in_the_plate(project: Kiripix) -> None:
    folder = built_room(project)

    polygon(project, "crate", CRATE_BOX, colour_tolerance=0.02, background=[36, 20])
    lift(project)

    assert (alpha_of(folder, "crate") == box_mask(37, 21, 42, 27)).all(), "the crate, and none of its floor rim"
    assert (recomposed(folder) == rgba(folder / "work" / "fit" / "fit.png")).all()


def test_a_colour_tolerance_needs_its_background_point(project: Kiripix) -> None:
    built_room(project)

    result = polygon(project, "crate", CRATE_BOX, colour_tolerance=0.02, expect=1)

    assert result["findings"][0]["code"] == "decision.invalid" and "background" in result["findings"][0]["message"]


def test_a_background_point_outside_the_fit_image_needs_the_owner(project: Kiripix) -> None:
    built_room(project)
    polygon(project, "crate", CRATE_BOX, colour_tolerance=0.02, background=[60, 2])

    advice = project.json("next", ROOM)["data"]

    assert "(60, 2)" in advice["reason"] and advice["owner_action"].startswith("Undo it")


def test_a_negative_polygon_on_a_layer_nothing_lifted_needs_the_owner(project: Kiripix) -> None:
    built_room(project)
    polygon(project, "ghost", CRATE_BOX, positive=False)

    advice = project.json("next", ROOM)["data"]

    assert "negative polygon on ghost" in advice["reason"] and advice["owner_action"].startswith("Undo it")


def test_polygons_replay_in_order_with_clicks_and_brushes_and_undo_and_redo(project: Kiripix) -> None:
    folder = built_room(project)
    click(project, "lamp", 8, 8)
    polygon(project, "lamp", [[30, 2], [34, 2], [34, 6], [30, 6]])  # a second piece of the lamp's Layer
    trim(project, "lamp", [[32, 4]])  # a brush after it takes a pixel out of it
    lift(project)
    lamp = alpha_of(folder, "lamp")
    assert lamp[5:12, 6:11].all() and lamp[2:7, 30:35].sum() == 24 and not lamp[4, 32]
    accept(project)

    project.json("undo", ROOM, "layers")  # the trim
    project.json("run", ROOM, "layers")
    assert alpha_of(folder, "lamp")[2:7, 30:35].all()

    project.json("undo", ROOM, "layers")  # the polygon
    project.json("run", ROOM, "layers")
    assert not alpha_of(folder, "lamp")[2:7, 30:35].any()

    project.json("redo", ROOM, "layers")
    project.json("redo", ROOM, "layers")
    project.json("run", ROOM, "layers")
    assert (alpha_of(folder, "lamp") == lamp).all(), "the same pinned fills: no new review"
    polygon(project, "lamp", [[30, 2], [34, 2], [34, 6], [30, 6]], positive=False)
    click(project, "lamp", 32, 4)  # a positive click later in the replay brings the polygon's place back
    lift(project)
    assert alpha_of(folder, "lamp")[4, 32]
    assert (recomposed(folder) == rgba(folder / "work" / "fit" / "fit.png")).all()


def test_a_polygon_lifts_a_removed_layer_again(project: Kiripix) -> None:
    folder = built_room(project)
    click(project, "crate", 40, 24)
    project.json("decide", ROOM, "layers", "--decision", json.dumps({"decision": "remove", "data": {"layer": "crate"}}))
    polygon(project, "crate", CRATE_BOX)
    lift(project)

    built = json.loads((out(folder) / "layers.json").read_text("utf-8"))
    assert [entry["id"] for entry in built["layers"]] == ["crate"] and built["removed"] == []
    assert (alpha_of(folder, "crate") == box_mask(36, 20, 43, 28)).all(), "the removed click's pixels don't come back"


def test_a_frozen_layer_can_still_be_refined_by_a_polygon(project: Kiripix) -> None:
    from test_export_layers import layered_room

    folder = layered_room(project)
    project.json("export", ROOM)

    polygon(project, "lamp", [[30, 2], [34, 2], [34, 6], [30, 6]])  # not refused: only a remove of it is
    project.json("run", ROOM, "layers", "--rerun", expect=3)

    assert alpha_of(folder, "lamp")[2:7, 30:35].all()


# the Probe


def test_polygon_preview_answers_what_a_polygon_would_pick_and_the_layer_after_it_and_records_nothing(
        project: Kiripix) -> None:
    folder = built_room(project)
    click(project, "lamp", 8, 8)
    lift(project)
    accept(project)
    lamp = alpha_of(folder, "lamp")
    journals = {p: p.read_bytes() for p in folder.rglob("*.jsonl")}

    plain = project.json("probe", "polygon-preview", ROOM, "crate", "36,20", "43,20", "43,28", "36,28")["data"]["result"]
    picky = project.json("probe", "polygon-preview", ROOM, "crate", "36,20", "43,20", "43,28", "36,28",
                         "tolerance=0.02", "background=36,20")["data"]["result"]
    cut = project.json("probe", "polygon-preview", ROOM, "lamp", "0,0", "8,0", "8,31", "0,31", "neg")["data"]["result"]

    assert plain["picked"]["pixels"] == 72 and plain["after"]["pixels"] == 72 and plain["positive"] is True
    assert picky["picked"]["box"] == {"x": 37, "y": 21, "width": 6, "height": 7} and picky["picked"]["pixels"] == 42
    assert cut["positive"] is False and cut["after"]["pixels"] == int((lamp & ~box_mask(0, 0, 8, 31)).sum())
    assert cut["picked"]["pixels"] == 9 * 32
    assert {p: p.read_bytes() for p in folder.rglob("*.jsonl")} == journals, "nothing recorded"


def test_polygon_preview_refuses_two_corners_and_a_tolerance_without_its_background(project: Kiripix) -> None:
    built_room(project)

    two = project.json("probe", "polygon-preview", ROOM, "crate", "1,1", "5,5", expect=1)
    alone = project.json("probe", "polygon-preview", ROOM, "crate", "1,1", "5,5", "1,5", "tolerance=0.1", expect=1)

    assert two["findings"][0]["code"] == "input.invalid" and "three corners" in two["findings"][0]["message"]
    assert alone["findings"][0]["code"] == "input.invalid" and alone["findings"][0]["fix"]


# the contract and REST


def test_a_polygon_and_its_preview_over_rest_and_the_probes_contract(project: Kiripix, server: Server,  # noqa: F811
                                                                     schemas: dict[str, dict[str, object]]) -> None:
    folder = built_room(project)
    decision = json.dumps({"decision": "polygon", "data": {"layer": "crate", "points": CRATE_BOX, "positive": True,
                                                           "colour_tolerance": 0.02, "background": [36, 20]}})
    args = ["crate", "36,20", "43,20", "43,28", "36,28", "tolerance=0.02", "background=36,20"]

    preview = server.call("/api/probe", {"name": "polygon-preview", "asset": ROOM, "args": args})
    decided = server.call("/api/decide", {"asset": ROOM, "stage": "layers", "decision": decision})

    assert preview.status == 200 and decided.status == 200, (preview.json, decided.json)
    cli = project.json("probe", "polygon-preview", ROOM, *args)
    assert preview.json["data"] == cli["data"]
    jsonschema.validate(cli, schemas["probe"]["output"])
    lift(project)
    picked = preview.json["data"]["result"]["picked"]
    assert int(alpha_of(folder, "crate").sum()) == picked["pixels"] == 42


# with a Plate image (the difference path)


def test_a_positive_polygon_with_a_plate_image_needs_the_owner_and_a_negative_one_trims(project: Kiripix) -> None:
    from test_layers_difference import import_plate

    folder = built_room(project)
    import_plate(project)
    click(project, "lamp", 8, 8)
    polygon(project, "lamp", [[0, 0], [8, 0], [8, 31], [0, 31]], positive=False)
    project.json("run", ROOM, "layers")
    lamp = alpha_of(folder, "lamp")
    assert lamp[8, 9] and not lamp[:, :9].any(), "a negative polygon trims a difference Layer as it does any"
    assert (recomposed(folder) == rgba(folder / "work" / "fit" / "fit.png")).all()

    polygon(project, "crate", CRATE_BOX)

    advice = project.json("next", ROOM)["data"]
    assert "polygon on crate" in advice["reason"] and "plate" in advice["reason"]
    assert advice["owner_action"].startswith("Undo it")
