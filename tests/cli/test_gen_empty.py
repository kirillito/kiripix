"""`gen` flags an empty or nearly empty result, and `--keep-background` turns off PixelLab's background removal (ticket
0412), over the fake transport of the test recipes (`pixellab-requests/`; EMPTY and SPECK in the prompt answer transparent
images): no test reaches the network."""

import json
from typing import Any

from conftest import Kiripix
from test_gen import PROP, pending, providers
from test_pixellab import pixellab, requests

UI = ("--provider", "pixellab", "--model", "generate-ui-v2")
STROKE = ("--size", "128x16")


def imported(project: Kiripix) -> dict[str, dict[str, Any]]:
    """The newest `imported.jsonl` line of each of the bench's files, by Variant name."""
    path = project.cwd / "assets" / "prop" / "bench" / "imported.jsonl"
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return {line["file"].rsplit("/", 1)[-1].removesuffix(".png"): line for line in lines}


def posts(project: Kiripix) -> list[dict[str, Any]]:
    return [r for r in requests(project) if r["method"] == "POST"]


def test_an_all_transparent_result_is_stored_marked_empty_and_warned_about(project: Kiripix) -> None:
    pixellab(project)

    result = project("gen", PROP, *UI, *STROKE, "--prompt", "a flat yellow highlighter stroke EMPTY", "--json")

    assert result.code == 0
    data = result.json["data"]
    [variant] = data["variants"]
    assert (project.cwd / data["files"][0]).is_file()  # stored all the same: the spend has its record
    assert data["empty"] == [{"name": variant, "file": data["files"][0], "opaque": 0.0}]
    [warning] = result.json["findings"]
    assert warning["code"] == "gen.variant_empty" and warning["severity"] == "warning"
    assert variant in warning["message"] and "0.0%" in warning["message"]
    assert "background removal may have taken the subject; try again with --keep-background" in warning["message"]
    assert warning["fix"].endswith(" --keep-background") and "--model generate-ui-v2" in warning["fix"]
    assert f"warning: prop.bench: Variant {variant} came back empty" in result.stderr
    line = imported(project)[variant]
    assert line["empty"] is True and line["opaque"] == 0.0 and line["provider"] == "pixellab"
    assert line["call"] == data["call"] and line["schema_version"] >= 4


def test_a_nearly_empty_result_under_the_threshold_is_marked_and_a_normal_one_is_not(project: Kiripix) -> None:
    pixellab(project)

    speck = project("gen", PROP, *UI, *STROKE, "--prompt", "a marker stroke SPECK", "--json").json
    normal = project("gen", PROP, *UI, *STROKE, "--prompt", "a marker stroke", "--json").json

    [variant] = speck["data"]["variants"]
    share = 5 / (128 * 16)  # 0.24 %, under the default 1 %
    assert speck["data"]["empty"] == [{"name": variant, "file": speck["data"]["files"][0], "opaque": round(share, 6)}]
    assert [f["code"] for f in speck["findings"]] == ["gen.variant_empty"] and "0.2%" in speck["findings"][0]["message"]
    assert imported(project)[variant]["empty"] is True
    [kept] = normal["data"]["variants"]
    assert normal["data"]["empty"] == [] and normal["findings"] == []
    assert imported(project)[kept]["empty"] is False and imported(project)[kept]["opaque"] == 1.0


def test_the_threshold_is_a_setting(project: Kiripix) -> None:
    pixellab(project)
    providers(project, empty_below=0.001)  # under 5 pixels in 2048: the speck is enough

    speck = project("gen", PROP, *UI, *STROKE, "--prompt", "a marker stroke SPECK", "--json").json

    assert speck["data"]["empty"] == [] and speck["findings"] == []


def test_keep_background_sends_no_background_false_and_is_kept_in_the_pending_call(project: Kiripix) -> None:
    pixellab(project)

    project.json("gen", PROP, *UI, *STROKE, "--keep-background", "--prompt", "a highlighter stroke")
    project.json("gen", PROP, "--provider", "pixellab", "--keep-background", "--prompt", "a bench")
    project.json("gen", PROP, *UI, *STROKE, "--prompt", "a highlighter stroke")
    kept_ui, kept_image, default = posts(project)
    assert kept_ui["body"]["no_background"] is False and kept_image["body"]["no_background"] is False
    assert kept_image["path"] == "/generate-image-v2" and default["body"]["no_background"] is True

    providers(project, approve="each")
    result = project("gen", PROP, *UI, *STROKE, "--keep-background", "--prompt", "a stroke", "--json")
    call = result.json["data"]["pending"]
    assert result.code == 3 and call["keep_background"] is True and call["schema_version"] >= 4
    assert "--keep-background" in call["again"]
    [path] = pending(project)
    assert json.loads(path.read_text(encoding="utf-8"))["keep_background"] is True
    project.json("approve", call["id"], owner=True)
    assert posts(project)[-1]["body"]["no_background"] is False  # the approved call is the planned one


def test_keep_background_is_refused_by_a_provider_that_removes_none(project: Kiripix) -> None:
    pixellab(project)

    result = project("gen", PROP, "--provider", "fake", "--keep-background", "--prompt", "a bench", "--json")

    assert result.code == 1 and result.codes == ["gen.keep_background_unsupported"]
    assert "--keep-background" not in result.json["findings"][0]["fix"]


def test_pick_refuses_an_empty_variant_unless_allowed(project: Kiripix) -> None:
    pixellab(project)
    [empty] = project.json("gen", PROP, *UI, *STROKE, "--prompt", "a stroke EMPTY")["data"]["variants"]
    [normal] = project.json("gen", PROP, *UI, *STROKE, "--prompt", "a stroke")["data"]["variants"]

    refused = project("pick", PROP, empty, "--json")

    assert refused.code == 3 and refused.codes == ["pick.variant_empty"]
    assert f"kiripix pick {PROP} {empty} --allow-empty" in refused.json["findings"][0]["owner_action"]
    assert project.json("pick", PROP, normal)["data"]["variant"] == normal
    assert project.json("pick", PROP, empty, "--allow-empty")["data"]["variant"] == empty


def test_show_and_queue_mark_the_empty_variants(project: Kiripix) -> None:
    pixellab(project)
    [empty] = project.json("gen", PROP, *UI, *STROKE, "--prompt", "a stroke EMPTY")["data"]["variants"]
    [normal] = project.json("gen", PROP, *UI, *STROKE, "--prompt", "a stroke")["data"]["variants"]

    shown = {v["name"]: v for v in project.json("show", PROP)["data"]["variants"]}
    assert shown[empty]["empty"] is True and shown[empty]["opaque"] == 0.0
    assert shown[normal]["empty"] is False and shown[normal]["opaque"] == 1.0
    assert f"variant {empty} (empty: 0.0% opaque)" in project("show", PROP).stdout
    [stop] = [s for s in project.json("queue")["data"]["stops"] if s["asset"] == PROP and s["type"] == "finding"]  # the Variants are `variant` stops too (0420)
    assert stop["code"] == "gen.variant_empty" and stop["stage"] == "source" and stop["type"] == "finding"
    assert stop["empty_variants"] == [{"variant": empty, "opaque": 0.0}] and empty in stop["reason"]
    assert normal not in stop["reason"]
    assert f"empty: Variant {empty} (0.0% opaque); pick refuses it" in project("queue").stdout

    project.json("pick", PROP, normal)  # picked: nothing to warn the Owner of any more
    assert not [s for s in project.json("queue")["data"]["stops"] if s.get("code") == "gen.variant_empty"]
