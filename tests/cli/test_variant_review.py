"""`verdict`, `attach` and the `variant` stop of `queue` (ticket 0420): the Owner's review of a new Variant."""

import json
import os
import time
from pathlib import Path
from typing import Any

from conftest import Kiripix, save_image
from test_serve import serving

COLOURS = [(255, 0, 77, 255), (0, 228, 54, 255), (41, 173, 255, 255), (255, 236, 39, 255)]


def room(project: Kiripix, count: int = 3) -> list[str]:
    """room.alley with `count` imported Source Variants, in the order they were imported."""
    project.json("new", "room", "alley", "--view", "top")
    names = []
    for number in range(count):
        save_image(project.cwd / f"v{number}.png", colour=COLOURS[number])
        names.append(str(project.json("import", "room.alley", f"v{number}.png")["data"]["variant"]))
    return names


def variant_stops(project: Kiripix) -> list[dict[str, Any]]:
    return [s for s in project.json("queue")["data"]["stops"] if s["type"] == "variant"]


def shown(project: Kiripix, name: str) -> dict[str, Any]:
    variants = project.json("show", "room.alley")["data"]["variants"]
    [found] = [v for v in variants if v["name"] == name]
    return dict(found)


def findings_file(project: Kiripix, severity: str = "error") -> Path:
    path = project.cwd / "findings.json"
    path.write_text(json.dumps({"findings": [{
        "code": "paint.seam", "severity": severity, "message": "a seam at the left edge",
        "position": {"x": 1, "y": 2, "width": 3, "height": 4}, "fix": "kiripix gen room.alley --prompt again"}]}), encoding="utf-8")
    return path


# verdict


def test_a_verdict_is_owner_only_and_never_an_mcp_tool(project: Kiripix) -> None:
    [first, *_] = room(project)

    schema = project.json("schema", "verdict")["data"]["commands"]["verdict"]
    refused = project("verdict", "room.alley", first, "note", "--note", "x", "--json")

    assert schema["kind"] == "owner-only" and schema["mcp"] == "owner-only"
    assert refused.code == 3 and refused.codes == ["owner.required"]


def test_a_reject_is_owner_only_and_shows_in_show_with_its_note(project: Kiripix) -> None:
    [first, second, _] = room(project)

    refused = project("verdict", "room.alley", first, "reject", "--note", "too dark", "--json")
    assert refused.code == 3 and refused.codes == ["owner.required"]
    assert shown(project, first)["verdicts"] == []

    done = project.json("verdict", "room.alley", first, "reject", "--note", "too dark", owner=True)
    assert done["data"]["verdict"] == "reject" and done["data"]["variant"] == first
    [verdict] = shown(project, first)["verdicts"]
    assert verdict["verdict"] == "reject" and verdict["note"] == "too dark" and verdict["id"] == done["data"]["id"]
    assert shown(project, second)["verdicts"] == []


def test_a_note_is_no_verdict(project: Kiripix) -> None:
    [first, *_] = room(project)

    project.json("verdict", "room.alley", first, "note", "--note", "the door is too small", owner=True)

    found = shown(project, first)
    assert found["verdicts"] == [] and [n["note"] for n in found["notes"]] == ["the door is too small"]


def test_verdict_lines_are_appended_one_object_per_line_with_a_schema_version(project: Kiripix) -> None:
    [first, second, _] = room(project)
    project.json("verdict", "room.alley", first, "reject", "--note", "a", owner=True)
    before = (project.cwd / "assets" / "room" / "alley" / "verdicts.jsonl").read_bytes()
    project.json("verdict", "room.alley", second, "reject", "--note", "b", owner=True)
    after = (project.cwd / "assets" / "room" / "alley" / "verdicts.jsonl").read_bytes()

    assert after.startswith(before) and after.endswith(b"\n") and b"\r" not in after
    lines = [json.loads(line) for line in after.decode().splitlines()]
    assert [(line["variant"], line["note"], line["schema_version"]) for line in lines] == [(first, "a", 1), (second, "b", 1)]


def test_a_verdict_survives_deleting_the_variant(project: Kiripix) -> None:
    [first, *_] = room(project)
    project.json("verdict", "room.alley", first, "reject", "--note", "wrong palette", owner=True)

    (project.cwd / "assets" / "room" / "alley" / "src" / f"{first}.png").unlink()

    data = project.json("show", "room.alley")["data"]
    assert first not in [v["name"] for v in data["variants"]]
    [gone] = data["removed_reviews"]
    assert gone["variant"] == first and gone["scope"]["look"] is None and [v["note"] for v in gone["verdicts"]] == ["wrong palette"]
    assert first not in [s.get("variant") for s in variant_stops(project)]


def test_a_verdict_needs_a_note_and_a_known_variant(project: Kiripix) -> None:
    [first, *_] = room(project)

    empty = project("verdict", "room.alley", first, "note", "--note", "  ", "--json", owner=True)
    unknown = project("verdict", "room.alley", "0123456789abcdef", "note", "--note", "x", "--json", owner=True)

    assert empty.code == 1 and empty.codes == ["verdict.note_empty"]
    assert "--note is empty" in empty.json["findings"][0]["message"]
    assert unknown.code == 1 and unknown.codes == ["variant.unknown"]
    assert unknown.json["findings"][0]["fix"] == "kiripix show room.alley"


def test_a_look_variant_is_addressed_as_pick_addresses_it(project: Kiripix) -> None:
    [source, *_] = room(project, 1)
    project.json("pick", "room.alley", source)
    save_image(project.cwd / "edit.png", colour=COLOURS[3])
    edit = str(project.json("import", "room.alley", "edit.png", "--look", "dusk")["data"]["variant"])

    project.json("verdict", "room.alley", edit, "note", "--note", "better", "--look", "dusk", owner=True)
    wrong_place = project("verdict", "room.alley", edit, "note", "--note", "x", "--json", owner=True)
    two_places = project("verdict", "room.alley", edit, "note", "--note", "x", "--look", "dusk", "--state", "open", "--json",
                         owner=True)
    empty_look = project("verdict", "room.alley", edit, "note", "--note", "", "--look", "dusk", "--json", owner=True)

    looks = project.json("show", "room.alley")["data"]["looks"]
    [look] = [item for item in looks if item["look"] == "dusk"]
    assert [n["note"] for n in look["variants"][0]["notes"]] == ["better"]
    assert wrong_place.codes == ["variant.unknown"] and two_places.codes == ["variant.scope_conflict"]
    assert empty_look.json["findings"][0]["fix"] == f'kiripix verdict room.alley {edit} note --look dusk --note "<why>"'


def test_the_same_image_in_the_source_and_in_a_look_is_two_variants(project: Kiripix) -> None:
    [first] = room(project, 1)
    project.json("pick", "room.alley", first)
    save_image(project.cwd / "twin.png", colour=COLOURS[2])
    twin = str(project.json("import", "room.alley", "twin.png")["data"]["variant"])
    assert project.json("import", "room.alley", "twin.png", "--look", "dusk")["data"]["variant"] == twin
    places = [(s["variant"], s["scope"]["look"]) for s in variant_stops(project)]
    assert places == [(twin, None), (twin, "dusk")]

    project.json("verdict", "room.alley", twin, "reject", "--note", "wrong", owner=True)
    project.json("attach", "room.alley", twin, findings_file(project), "--look", "dusk")

    assert [(s["variant"], s["scope"]["look"]) for s in variant_stops(project)] == [(twin, "dusk")]
    data = project.json("show", "room.alley")["data"]
    [source] = [v for v in data["variants"] if v["name"] == twin]
    [look] = [v for item in data["looks"] for v in item["variants"] if v["name"] == twin]
    assert [v["note"] for v in source["verdicts"]] == ["wrong"] and source["findings"] == []
    assert look["verdicts"] == [] and [f["finding"]["code"] for f in look["findings"]] == ["paint.seam"]


def test_a_loop_frame_verdict_is_not_listed_as_removed(project: Kiripix) -> None:
    from test_loop_edit_frames import edit_frame, edited, edits_loop
    from test_loops import LOOP
    from test_layers_stage import ROOM

    edits_loop(project)
    variant = str(edit_frame(project, "one.png", edited(), 1)["data"]["variant"])

    project.json("verdict", ROOM, variant, "note", "--note", "soft", "--loop", LOOP, "--frame", "1", owner=True)
    frame_zero = project("verdict", ROOM, variant, "note", "--note", "x", "--loop", LOOP, "--frame", "0", "--json", owner=True)

    assert project.json("show", ROOM)["data"]["removed_reviews"] == []
    assert frame_zero.codes == ["variant.frame_zero"]


# attach


def test_attach_stores_findings_and_images_and_show_lists_them(project: Kiripix) -> None:
    [first, second, _] = room(project)
    save_image(project.cwd / "sheet.png", (8, 8), COLOURS[2])

    done = project.json("attach", "room.alley", first, findings_file(project), "--image", "sheet.png")

    [image] = done["data"]["images"]
    assert done["data"]["findings"][0]["position"]["width"] == 3
    assert (project.cwd / image).is_file() and image.startswith("assets/room/alley/attachments/")
    found = shown(project, first)
    [finding] = found["findings"]
    assert finding["attachment"] == done["data"]["id"]
    assert finding["finding"]["code"] == "paint.seam" and finding["finding"]["position"] == {
        "asset": None, "stage": None, "file": None, "line": None, "x": 1, "y": 2, "width": 3, "height": 4, "field": None}
    assert found["images"] == [image]
    assert shown(project, second)["findings"] == [] and shown(project, second)["images"] == []
    assert b"\r" not in (project.cwd / "assets" / "room" / "alley" / "attachments.jsonl").read_bytes()


def test_attach_accepts_a_bare_list_and_refuses_bad_findings_and_an_unknown_variant(project: Kiripix) -> None:
    [first, *_] = room(project)
    plain = project.cwd / "list.json"
    plain.write_text(json.dumps([{"code": "paint.note", "severity": "warning", "message": "m", "owner_action": "look"}]),
                     encoding="utf-8")
    both = project.cwd / "both.json"
    both.write_text(json.dumps([{"code": "paint.note", "message": "m"}]), encoding="utf-8")

    project.json("attach", "room.alley", first, plain)
    bad = project("attach", "room.alley", first, both, "--json")
    unknown = project("attach", "room.alley", "0123456789abcdef", plain, "--json")
    missing = project("attach", "room.alley", first, "nope.json", "--json")

    assert bad.code == 1 and bad.codes == ["attach.findings_invalid"]
    assert unknown.code == 1 and unknown.codes == ["variant.unknown"]
    assert missing.code == 1 and missing.codes == ["attach.findings_not_found"]
    assert [f["finding"]["code"] for f in shown(project, first)["findings"]] == ["paint.note"]


def test_findings_and_images_of_every_attach_add_up(project: Kiripix) -> None:
    [first, *_] = room(project)
    save_image(project.cwd / "a.png", (8, 8), COLOURS[0])
    save_image(project.cwd / "b.png", (8, 8), COLOURS[1])
    one = project.json("attach", "room.alley", first, findings_file(project), "--image", "a.png")["data"]["id"]
    second = project.cwd / "second.json"
    second.write_text(json.dumps([{"code": "paint.note", "severity": "warning", "message": "m", "fix": "kiripix show room.alley"}]),
                      encoding="utf-8")

    two = project.json("attach", "room.alley", first, second, "--image", "b.png")["data"]["id"]

    found = shown(project, first)
    assert [(f["attachment"], f["finding"]["code"]) for f in found["findings"]] == [(one, "paint.seam"), (two, "paint.note")]
    assert len(found["images"]) == 2


def test_an_attached_image_is_served_by_the_file_route(project: Kiripix) -> None:
    [first, *_] = room(project)
    save_image(project.cwd / "sheet.png", (8, 8), COLOURS[2])
    [image] = project.json("attach", "room.alley", first, findings_file(project), "--image", "sheet.png")["data"]["images"]

    with serving(project.cwd, "--web", str(project.cwd / "no_web_app")) as running:
        reply = running.call("/files/" + image, method="GET")

    assert reply.status == 200 and reply.body.startswith(b"\x89PNG")


# queue


def test_a_new_variant_is_a_stop_that_pick_or_reject_ends_and_a_note_does_not(project: Kiripix) -> None:
    [first, second, third] = room(project)

    stops = variant_stops(project)
    assert [s["variant"] for s in stops] == [first, second, third]  # the order they were made
    assert {s["asset"] for s in stops} == {"room.alley"} and {s["stage"] for s in stops} == {"source"}
    assert stops[0]["file"] == f"assets/room/alley/src/{first}.png" and stops[0]["error_findings"] == 0
    assert stops[0]["input_hash"] and stops[0]["command"] == f"kiripix pick room.alley {first}"
    assert stops[0]["owner_action"] and "verdict room.alley" in stops[0]["owner_action"]
    assert project.json("queue")["data"]["counts"]["variant"] == 3

    project.json("verdict", "room.alley", first, "note", "--note", "hmm", owner=True)
    assert [s["variant"] for s in variant_stops(project)] == [first, second, third]  # a note alone doesn't end it

    project.json("verdict", "room.alley", first, "reject", "--note", "no", owner=True)
    assert [s["variant"] for s in variant_stops(project)] == [second, third]
    assert variant_stops(project)[0]["scope"] == {"look": None, "loop": None, "frame": None, "state": None, "emotion": None,
                                                  "piece": None}

    project.json("pick", "room.alley", second)
    assert variant_stops(project) == []  # the one picked, and the older one it was chosen over, are settled

    save_image(project.cwd / "newer.png", colour=COLOURS[3])
    newer = str(project.json("import", "room.alley", "newer.png")["data"]["variant"])
    assert [s["variant"] for s in variant_stops(project)] == [newer]


def test_a_stop_ignores_the_files_mtime_and_an_undone_pick_brings_the_variants_back(project: Kiripix) -> None:
    [first, second, third] = room(project)
    project.json("pick", "room.alley", second)
    assert variant_stops(project) == []

    for name in (first, second, third):  # a clone or a checkout makes every file new
        path = project.cwd / "assets" / "room" / "alley" / "src" / f"{name}.png"
        later = time.time() + 3600
        os.utime(path, (later, later))
    assert variant_stops(project) == []

    project.json("undo", "room.alley", "source")  # the pick is no pick now: it counts neither as picked nor as the cutoff
    assert [s["variant"] for s in variant_stops(project)] == [first, second, third]


def test_a_variant_with_no_recorded_time_is_no_stop(project: Kiripix) -> None:
    [first, *_] = room(project, 1)
    path = project.cwd / "assets" / "room" / "alley" / "imported.jsonl"
    path.write_text("".join(json.dumps({k: v for k, v in json.loads(line).items() if k != "at"}) + "\n"
                            for line in path.read_text(encoding="utf-8").splitlines()), encoding="utf-8")

    assert variant_stops(project) == []
    assert first in [v["name"] for v in project.json("show", "room.alley")["data"]["variants"]]


def test_a_variant_with_an_attached_error_finding_is_marked(project: Kiripix) -> None:
    [first, second, _] = room(project)
    project.json("attach", "room.alley", first, findings_file(project, "error"))
    project.json("attach", "room.alley", second, findings_file(project, "warning"))

    marked = {s["variant"]: s["error_findings"] for s in variant_stops(project)}

    assert marked[first] == 1 and marked[second] == 0


def test_the_stops_of_several_assets_come_in_asset_order_for_next_and_previous(project: Kiripix) -> None:
    room(project, 2)
    project.json("new", "room", "attic", "--view", "top")
    save_image(project.cwd / "z.png", colour=COLOURS[2])
    project.json("import", "room.attic", "z.png")

    stops = variant_stops(project)

    assert [s["asset"] for s in stops] == ["room.alley", "room.alley", "room.attic"]


# owner-only over REST


def test_pick_and_verdict_reject_over_rest_need_the_session_token(project: Kiripix) -> None:
    [first, second, _] = room(project)
    with serving(project.cwd, "--web", str(project.cwd / "no_web_app")) as running:
        pick = {"asset": "room.alley", "variant": second}
        reject = {"asset": "room.alley", "variant": first, "verdict": "reject", "note": "no"}

        for path, body in (("/api/pick", pick), ("/api/verdict", reject)):
            for token in (None, "not-the-token"):
                refused = running.call(path, body, token=token)
                assert refused.status == 403 and refused.headers["x-kiripix-exit-code"] == "3"
                [finding] = refused.json["findings"]
                assert finding["code"] == "owner.required" and finding["fix"] is None and finding["owner_action"]
        assert shown(project, first)["verdicts"] == [] and project.json("show", "room.alley")["data"]["picked"] is None

        assert running.call("/api/verdict", reject, token=running.token).status == 200
        picked = running.call("/api/pick", pick, token=running.token)

    assert picked.status == 200
    assert [v["note"] for v in shown(project, first)["verdicts"]] == ["no"]
    assert project.json("show", "room.alley")["data"]["picked"] == second


def test_pick_stays_open_to_an_agent_on_the_cli(project: Kiripix) -> None:
    [first, *_] = room(project)

    assert project.json("pick", "room.alley", first)["ok"] is True


# the call that made a Variant, and the extend pieces


def test_a_generated_variant_gives_its_call_with_the_reference_it_sent(project: Kiripix) -> None:
    from test_gen import sending

    project.json("new", "prop", "bench")
    sending(project)
    save_image(project.cwd / "layout.png", (8, 8), COLOURS[1])
    made = project.json("gen", "prop.bench", "--prompt", "a bench", "--reference", "layout.png")["data"]
    [name] = made["variants"]
    save_image(project.cwd / "plain.png", colour=COLOURS[0])
    imported = str(project.json("import", "prop.bench", "plain.png")["data"]["variant"])

    variants = {v["name"]: v for v in project.json("show", "prop.bench")["data"]["variants"]}

    call = variants[name]["call"]
    assert call["call"] == made["call"] and call["provider"] == "fake" and call["prompt"]
    assert [(i["role"], i["path"]) for i in call["inputs"]] == [("reference", "layout.png")]
    assert variants[imported]["call"] is None


def test_extend_candidates_are_variants_to_review_and_joining_one_ends_its_stop(project: Kiripix) -> None:
    from test_extend import room as extend_room
    from test_gen import sending

    extend_room(project)
    (project.cwd / "style" / "prompts" / "room.j2").write_text("A laneway.\n", encoding="utf-8")
    project.json("run", "room.alley", "brief")
    sending(project)
    data = project.json("gen", "room.alley", "--side", "east", "-n", "2")["data"]
    [one, two] = data["candidates"]

    stops = variant_stops(project)
    assert [(s["variant"], s["scope"]["piece"], s["stage"]) for s in stops] == [(one["piece"], True, "source"),
                                                                                (two["piece"], True, "source")]
    assert stops[0]["file"] == one["file"] and "--piece" in stops[0]["owner_action"]
    listed = project.json("show", "room.alley")["data"]["pieces"]
    assert [p["name"] for p in listed] == sorted([one["piece"], two["piece"]]) and listed[0]["call"]["call"] == data["call"]

    project.json("verdict", "room.alley", one["piece"], "note", "--note", "seam", "--piece", owner=True)
    project.json("attach", "room.alley", one["piece"], findings_file(project), "--piece")
    wrong = project("verdict", "room.alley", one["piece"], "note", "--note", "x", "--json", owner=True)  # no --piece: the Source
    assert wrong.codes == ["variant.unknown"]
    project.json("verdict", "room.alley", two["piece"], "reject", "--note", "no", "--piece", owner=True)
    assert [s["variant"] for s in variant_stops(project)] == [one["piece"]]
    assert variant_stops(project)[0]["error_findings"] == 1

    project.json("extend", "room.alley", "add", one["file"])

    assert variant_stops(project) == []
    shown_pieces = project.json("show", "room.alley")["data"]["pieces"]
    assert [v["notes"] and v["notes"][0]["note"] for v in shown_pieces if v["name"] == one["piece"]] == ["seam"]
