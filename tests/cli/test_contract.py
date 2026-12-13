"""The JSON contract, for every Command in the registry: `--help`, one JSON object, and output that validates against
`schema`. A new Command without a sample here fails `test_every_command_has_a_sample`."""

import json
import shutil
from collections.abc import Callable
from pathlib import Path

import jsonschema
import pytest
from PIL import Image

from conftest import MARK, Kiripix, in_review, make_demo, sketched
from test_export import exportable_room, godot_project, set_target
from test_manifest_merge import git, manifest_text, sides


def _image(project: Kiripix) -> None:
    Image.new("RGBA", (4, 4), (255, 0, 77, 255)).save(project.cwd / "in.png")  # "red" in the default palette


def _join_images(project: Kiripix) -> None:
    """A base and a piece that continues it east: two 200 px crops of one blocky random scene, 100 px apart."""
    import numpy as np

    rng = np.random.default_rng(3)
    scene = np.kron(rng.integers(0, 256, (20, 75, 3), dtype=np.uint8), np.ones((4, 4, 1), dtype=np.uint8))
    for name, crop in (("base.png", scene[:, :200]), ("piece.png", scene[:, 100:])):
        Image.fromarray(crop, "RGB").save(project.cwd / name)


def _proposal(project: Kiripix) -> None:
    """A palette proposal for a colour the default palette lacks, copied to a path the sample can name."""
    Image.new("RGBA", (4, 4), (10, 200, 210, 255)).save(project.cwd / "in.png")
    made = project.json("op", "palette-suggest", "in.png", "--add", "2", "--scale", "1")["data"]["proposal"]
    shutil.copy(project.cwd / made, project.cwd / ".kiripix" / "palette-proposals" / "in-proposal.json")


def _settle_ready(project: Kiripix) -> None:
    """A room with an area of cells, one of them half covered by `solid`."""
    from test_area_settle import _three_cells
    _three_cells(project)
    project("run", "room.alley", "--json")


def _built_hero(project: Kiripix) -> None:
    from test_ramp_table import hero  # imported here: test_ramp_table reaches test_serve, which imports SAMPLES

    hero(project)


def _loop_kit_ready(project: Kiripix) -> None:
    """A room with a frame Loop that has a region, and the room built: the start of `loop kit`."""
    from test_loop_kit import a_frame_loop  # imported here: test_loop_kit reaches test_serve, which imports SAMPLES

    a_frame_loop(project)


def _decided(project: Kiripix) -> None:
    make_demo(project)
    project.json("decide", "demo.a", "choose", "--decision", MARK)


def _undone(project: Kiripix) -> None:
    _decided(project)
    project.json("undo", "demo.a", "choose")


def _room_image(project: Kiripix) -> None:
    project.json("new", "room", "alley", "--view", "top")
    _image(project)


def _room_with_prompt(project: Kiripix) -> None:
    """A room with no Source and a built brief that has a prompt, for `to-paint`."""
    (project.cwd / "style" / "prompts" / "room.j2").write_text("{{ width }}x{{ height }}\n", encoding="utf-8", newline="\n")
    project.json("new", "room", "alley", "--view", "top")
    project.json("run", "room.alley", "brief")


def _room_inbox(project: Kiripix) -> None:
    """A room, and its image waiting in the inbox folder under the name `to-paint` gives it."""
    _room_image(project)
    (project.cwd / "inbox").mkdir()
    shutil.copy(project.cwd / "in.png", project.cwd / "inbox" / "alley.png")


def _imported(project: Kiripix) -> str:
    """Import in.png into room.alley (once; importing again is a no-op) and return the Variant's name."""
    if not (project.cwd / "in.png").exists():
        _room_image(project)
    return str(project.json("import", "room.alley", "in.png")["data"]["variant"])


def _extend_ready(project: Kiripix) -> None:
    """A room with a picked Source, the start of `extend`."""
    project.json("pick", "room.alley", _imported(project))


def _findings_file(project: Kiripix) -> str:
    (project.cwd / "findings.json").write_text(json.dumps({"findings": [{
        "code": "paint.seam", "severity": "error", "message": "a seam",
        "position": {"x": 0, "y": 0, "width": 2, "height": 2}, "fix": "kiripix show room.alley"}]}), encoding="utf-8")
    return "findings.json"


def _character_files(project: Kiripix) -> None:
    """A character with a Model, a clip source and the rigged file imported."""
    fixtures = Path(__file__).parent.parent / "fixtures" / "characters"
    shutil.copy(fixtures / "rigged.fbx", project.cwd / "rigged.fbx")
    project.json("new", "character", "hero")
    project.json("import", "character.hero", "rigged.fbx")
    project.json("import", "character.hero", "rigged.fbx", "--role", "clip-source")
    project.json("import", "character.hero", "rigged.fbx", "--role", "rigged")


def _cast_ready(project: Kiripix) -> None:
    """sprite.npc, built to its `sheet`."""
    from test_cast_sheet import built_sprite  # here, not at the top: its imports lead back to this module

    built_sprite(project)


def _a_thing(project: Kiripix) -> None:
    """character.hero with a held thing, phone, imported."""
    _character_files(project)
    (project.cwd / "phone.glb").write_bytes(b"glb")
    project.json("import", "character.hero", "phone.glb", "--role", "thing", "--thing", "phone")


def _clips_to_copy(project: Kiripix) -> None:
    """character.hero with a clip, and character.twin without."""
    _character_files(project)
    project.json("new", "character", "twin")
    project.json("decide", "character.hero", "clips", "--decision", json.dumps({"decision": "clip", "data": {
        "name": "wave", "source": "rigged", "start": 0, "end": 10, "fps": 10, "loop": False}}))


def _sliced_sound(project: Kiripix) -> None:
    """sound.clicks, a recording of five clicks, sliced into Takes."""
    from test_sound import sliced  # here, not at the top: it needs no other test module

    sliced(project)


def _game_repo(project: Kiripix) -> None:
    """A Godot project that is a git repository, as the target."""
    if shutil.which("git") is None:
        pytest.skip("git isn't installed")
    game = godot_project(project)
    set_target(project)
    git(game, "init", "-b", "main")


def _providers(project: Kiripix, approve: str) -> None:
    """The fake Provider (the test recipes'), approving each call or sending at once, and a Prop to paint."""
    path = project.cwd / "kiripix.toml"
    text = path.read_text(encoding="utf-8").replace('default = "import"', 'default = "fake"', 1)
    path.write_text(text.replace('approve = "each"', f'approve = "{approve}"', 1), encoding="utf-8")
    project.json("new", "prop", "bench")


def _pending_call(project: Kiripix) -> str:
    """A pending call for prop.bench; returns its ID."""
    _providers(project, "each")
    return str(project.json("gen", "prop.bench", "--prompt", "a bench", expect=3)["data"]["call"])


def _spent(project: Kiripix) -> None:
    _providers(project, "none")
    project.json("gen", "prop.bench", "--prompt", "a bench")


# Each sample prepares the Project, then gives the arguments of one successful call.
SAMPLES: dict[str, Callable[[Kiripix], list[str]]] = {
    "init": lambda p: ["init", "sub"],
    "new": lambda p: ["new", "prop", "bench"],
    "describe": lambda p: ["describe", "room"],
    "schema": lambda p: ["schema", "run"],
    "status": lambda p: (make_demo(p), ["status", "--match", "demo.*", "--asset", "demo.a", "--refresh", "r1", "--forget", "demo.a"])[1],
    "assets": lambda p: (make_demo(p), ["assets", "--match", "demo.*", "--kind", "demo"])[1],
    "next": lambda p: (make_demo(p), ["next", "demo.a"])[1],
    "run": lambda p: (make_demo(p), ["run", "demo.a", "--force", "--from", "copy"])[1],
    "set": lambda p: (make_demo(p), ["set", "demo.a", "concat", "sep=-"])[1],
    "decide": lambda p: (make_demo(p), ["decide", "demo.a", "choose", "--decision", MARK])[1],
    "undo": lambda p: (_decided(p), ["undo", "demo.a", "choose"])[1],
    "redo": lambda p: (_undone(p), ["redo", "demo.a", "choose"])[1],
    "override": lambda p: (sketched(p), ["override", "sketch.a", "draw", "fix.png"])[1],
    "accept": lambda p: (in_review(p), ["accept", "sketch.a", "draw"])[1],
    "note": lambda p: (make_demo(p), ["note", "demo.a", "choose", "the bench may be 16 px"])[1],
    "queue": lambda p: (make_demo(p), ["queue", "--match", "demo.*", "--kind", "demo", "--asset", "demo.a"])[1],
    "district": lambda p: (_room_image(p), ["district", "room.*"])[1],
    "to-paint": lambda p: (_room_with_prompt(p), ["to-paint", "--match", "room.*", "--out", "paint"])[1],
    "inbox": lambda p: (_room_inbox(p), ["inbox", "--folder", "inbox"])[1],
    "gen": lambda p: (_providers(p, "none"), ["gen", "prop.bench", "-n", "2", "--prompt", "a bench"])[1],
    "approve": lambda p: ["approve", _pending_call(p)],
    "reject": lambda p: ["reject", _pending_call(p)],
    "delete": lambda p: (_pending_call(p), ["delete", "prop.bench"])[1],
    "cost": lambda p: (_spent(p), ["cost", "--month"])[1],
    "import": lambda p: (_character_files(p), ["import", "character.hero", "rigged.fbx", "--role", "clip-source"])[1],
    "thing-remove": lambda p: (_a_thing(p), ["thing-remove", "character.hero", "phone"])[1],
    "sound-takes": lambda p: (_sliced_sound(p), ["sound-takes", "sound.clicks"])[1],
    "sound-sheet": lambda p: (_sliced_sound(p), ["sound-sheet", "sound.clicks", "sheet.png", "--takes", "1-3"])[1],
    "clips copy": lambda p: (_clips_to_copy(p), ["clips", "copy", "character.twin", "--from", "character.hero"])[1],
    "mask-import": lambda p: (_room_image(p), ["mask-import", "room.alley", "in.png"])[1],
    "plate-import": lambda p: (_room_image(p), ["plate-import", "room.alley", "in.png"])[1],
    "pick": lambda p: (_imported(p), ["pick", "room.alley", _imported(p)])[1],
    "verdict": lambda p: ["verdict", "room.alley", _imported(p), "note", "--note", "too dark"],
    "attach": lambda p: ["attach", "room.alley", _imported(p), _findings_file(p), "--image", "in.png"],
    "check": lambda p: (make_demo(p), ["check", "--match", "demo.a"])[1],
    "show": lambda p: (_character_files(p), ["show", "character.hero"])[1],
    "preview": lambda p: (sketched(p), ["preview", "sketch.a", "--stage", "draw", "--region", "0,0,4,4", "--grid", "2"])[1],
    "export": lambda p: (exportable_room(p), ["export", "--match", "room.*"])[1],
    "probe": lambda p: (make_demo(p), ["probe", "echo", "demo.a", "x"])[1],
    "cast-sheet": lambda p: (_cast_ready(p), ["cast-sheet", "sprite.npc", "--stack", "depth", "--scale", "2"])[1],
    "snapshot": lambda p: (_cast_ready(p), ["snapshot", "sprite.npc", "--label", "first"])[1],
    "op quantize": lambda p: (_image(p), ["op", "quantize", "in.png", "out.png"])[1],
    "op conformance": lambda p: (_image(p), ["op", "conformance", "in.png"])[1],
    "op dither-alpha": lambda p: (_image(p), ["op", "dither-alpha", "in.png", "out.png"])[1],
    "op palette-suggest": lambda p: (_image(p), ["op", "palette-suggest", "in.png", "--add", "2", "--scale", "1"])[1],
    "op register-piece": lambda p: (_join_images(p), ["op", "register-piece", "base.png", "piece.png", "--overlap", "east:100", "--output", "reg.png"])[1],
    "op match-tone": lambda p: (_join_images(p), ["op", "match-tone", "base.png", "piece.png", "toned.png", "--overlap", "east:100"])[1],
    "op seam-join": lambda p: (_join_images(p), ["op", "seam-join", "base.png", "piece.png", "joined.png", "--overlap", "east:100"])[1],
    "extend": lambda p: (_extend_ready(p), ["extend", "room.alley", "canvas", "--side", "east"])[1],
    "loop kit": lambda p: (_loop_kit_ready(p), ["loop", "kit", "room.alley", "lamp_glow", "kit_a", "--frames", "3"])[1],
    "track": lambda p: (_room_image(p), ["track", "room.alley", "source", "--seconds", "30"])[1],
    "stats": lambda p: (_room_image(p), ["stats", "--match", "room.*"])[1],
    "palette": lambda p: ["palette"],
    "palette-add": lambda p: (_proposal(p), ["palette-add", ".kiripix/palette-proposals/in-proposal.json"])[1],
    "ramps-add": lambda p: (_built_hero(p), ["ramps-add", "character.hero", "--parts", "skin"])[1],
    "clips-add": lambda p: (_built_hero(p), ["clips-add", "character.hero", "--clips", "idle"])[1],
    "masks-add": lambda p: ["masks-add", "cover", "--colour", "#00AA00", "--meaning", "half cover"],
    "style-add": lambda p: (p.json("new", "prop", "bench"), ["style-add", "prop.bench"])[1],
    "style-remove": lambda p: (p.json("new", "prop", "bench"), p.json("style-add", "prop.bench", owner=True), ["style-remove", "prop.bench"])[2],
    "area-settle": lambda p: (_settle_ready(p), ["area-settle", "room.alley", "battle.yard"])[1],
    "runners list": lambda p: ["runners", "list"],
    "runners pull": lambda p: ["runners", "pull", "sam2.1-small"],
    "runners rm": lambda p: ["runners", "rm", "sam2.1-small"],
    "manifest merge": lambda p: sides(p.cwd, manifest_text(1), manifest_text(2)),
    "manifest install": lambda p: (_game_repo(p), ["manifest", "install"])[1],
    "manifest repair": lambda p: (godot_project(p), set_target(p), ["manifest", "repair"])[2],
}


@pytest.fixture(scope="module")
def schemas(tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict[str, object]]:
    runner = Kiripix(tmp_path_factory.mktemp("schema"))
    data = runner.json("schema")["data"]
    assert data["api_version"] == 1
    commands: dict[str, dict[str, object]] = data["commands"]
    return commands


def test_every_command_has_a_sample(schemas: dict[str, object]) -> None:
    assert set(schemas) == set(SAMPLES)


@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_help_exists(kpx: Kiripix, name: str) -> None:
    result = kpx(*name.split(), "--help")

    assert result.code == 0
    assert "--json" in result.stdout


@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_json_output_validates_against_the_schema(project: Kiripix, schemas: dict[str, dict[str, object]],
                                                  name: str) -> None:
    arguments = SAMPLES[name](project)

    result = project.json(*arguments, owner=schemas[name]["kind"] == "owner-only")

    assert result["api_version"] == 1 and result["ok"] is True and result["findings"] == []
    jsonschema.validate(result, schemas[name]["output"])


@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_input_schema_lists_the_options(schemas: dict[str, dict[str, object]], name: str) -> None:
    schema = schemas[name]["input"]
    assert isinstance(schema, dict) and schema["type"] == "object"


def test_probe_style_validates(project: Kiripix, schemas: dict[str, dict[str, object]]) -> None:
    """The shape `probe style` answers with (ticket 0334; the UI's style scores read it)."""
    project.json("new", "prop", "bench")
    project.json("style-add", "prop.bench", owner=True)

    result = project.json("probe", "style", "prop.bench")

    jsonschema.validate(result, schemas["probe"]["output"])
    assert result["data"]["result"]["asset"] == "prop.bench" and result["data"]["result"]["built"] is False


def test_import_and_show_of_a_sprite_sheet_validate(project: Kiripix, schemas: dict[str, dict[str, object]]) -> None:
    """The sheet shapes of `import` and `show` (the samples above are for a character)."""
    project.json("new", "sheeted", "npc")
    Image.new("RGBA", (4, 4), (255, 0, 77, 255)).save(project.cwd / "walk.png")

    imported = project.json("import", "sheeted.npc", "walk.png", "--role", "sheet")
    shown = project.json("show", "sheeted.npc")

    jsonschema.validate(imported, schemas["import"]["output"])
    jsonschema.validate(shown, schemas["show"]["output"])
    assert imported["data"]["sheet"] and shown["data"]["sheets"][0]["name"] == imported["data"]["sheet"]


def test_a_sounds_recording_import_keep_and_takes_validate(project: Kiripix, schemas: dict[str, dict[str, object]]) -> None:
    """The shapes of `import` of a recording (with its Provenance), `decide --takes` and `show` of a sound (ticket 0395)."""
    from test_sound import ASSET, make_sound, run_slice

    make_sound(project)
    imported = project.json("import", ASSET, "clicks.wav", "--author", "Me", "--licence", "CC0", "--url", "https://example.org/x")
    run_slice(project)
    decided = project.json("decide", ASSET, "keep", "--takes", "2,1")
    shown = project.json("show", ASSET)

    for result, command in ((imported, "import"), (decided, "decide"), (shown, "show")):
        jsonschema.validate(result, schemas[command]["output"])
    assert imported["data"]["sound"]["author"] == "Me"
    for field in ("url", "author", "licence"):
        assert field in schemas["import"]["input"]["properties"]  # type: ignore[index]
    assert "takes" in schemas["decide"]["input"]["properties"]  # type: ignore[index]


def test_import_and_show_of_a_held_thing_validate(project: Kiripix, schemas: dict[str, dict[str, object]]) -> None:
    """The shapes of `import --role thing` and `show`'s `things` (ticket 0301)."""
    _a_thing(project)
    (project.cwd / "phone.glb").write_bytes(b"glb2")

    imported = project.json("import", "character.hero", "phone.glb", "--role", "thing", "--thing", "phone")
    shown = project.json("show", "character.hero")

    jsonschema.validate(imported, schemas["import"]["output"])
    jsonschema.validate(shown, schemas["show"]["output"])
    assert imported["data"]["thing"] == "phone" and len(imported["data"]["thing_variants"]) == 2
    assert [t["thing"] for t in shown["data"]["things"]] == ["phone"]
    assert "thing" in schemas["import"]["input"]["properties"]  # type: ignore[index]


def test_import_and_pick_of_a_look_validate(project: Kiripix, schemas: dict[str, dict[str, object]]) -> None:
    """The Look shapes of `import --look` and `pick --look` (ticket 0129)."""
    variant = _imported(project)
    project.json("pick", "room.alley", variant)

    imported = project.json("import", "room.alley", "in.png", "--look", "door")
    picked = project.json("pick", "room.alley", variant, "--look", "door")

    jsonschema.validate(imported, schemas["import"]["output"])
    jsonschema.validate(picked, schemas["pick"]["output"])
    assert imported["data"]["look"] == "door" and picked["data"]["look"] == "door" and picked["data"]["stage"] == "looks"
    for name in ("import", "pick"):
        assert "look" in schemas[name]["input"]["properties"]  # type: ignore[index]


def test_a_props_states_validate(project: Kiripix, schemas: dict[str, dict[str, object]]) -> None:
    """The state shapes of the `state` Decision, `import --state`, `pick --state` and `show` (ticket 0258)."""
    from test_prop_states import PROP, an_image, declare
    from test_prop import built_prop

    built_prop(project)
    declared = declare(project, "toppled")
    imported = project.json("import", PROP, an_image(project, "t.png", (255, 0, 77, 255)), "--state", "toppled")
    picked = project.json("pick", PROP, imported["data"]["variant"], "--state", "toppled")
    shown = project.json("show", PROP)

    jsonschema.validate(declared, schemas["decide"]["output"])
    jsonschema.validate(imported, schemas["import"]["output"])
    jsonschema.validate(picked, schemas["pick"]["output"])
    jsonschema.validate(shown, schemas["show"]["output"])
    assert "images" in shown["data"]["states"][0]
    assert "state" in schemas["show"]["output"]["$defs"]["Position"]["properties"]  # type: ignore[index]
    for name in ("import", "pick"):
        assert "state" in schemas[name]["input"]["properties"]  # type: ignore[index]
    kind = next(k for k in project.json("describe", "prop")["data"]["kinds"] if k["name"] == "prop")
    source = next(s for s in kind["stages"] if s["name"] == "source")
    assert {"state", "state_remove", "state_rename", "state_pick"} <= {d["name"] for d in source["decisions"]}
    brief = next(s for s in kind["stages"] if s["name"] == "brief")
    assert "state" in [p["name"] for p in brief["params"]]
    assert {"prop.state_unknown", "prop.state_unpicked", "prop.state_duplicate"} <= {c["code"] for c in source["checks"]}


def test_a_portraits_emotions_validate(project: Kiripix, schemas: dict[str, dict[str, object]]) -> None:
    """The emotion shapes of the `emotion` Decision, `import --emotion`, `pick --emotion` and `show` (ticket 0242)."""
    from test_portrait import PORTRAIT, declare, image, with_neutral

    with_neutral(project)
    declared = declare(project, "happy")
    imported = project.json("import", PORTRAIT, image(project, "h.png", (10, 200, 10)), "--emotion", "happy")
    picked = project.json("pick", PORTRAIT, imported["data"]["variant"], "--emotion", "happy")
    shown = project.json("show", PORTRAIT)

    jsonschema.validate(declared, schemas["decide"]["output"])
    jsonschema.validate(imported, schemas["import"]["output"])
    jsonschema.validate(picked, schemas["pick"]["output"])
    jsonschema.validate(shown, schemas["show"]["output"])
    assert imported["data"]["emotion"] == "happy" and picked["data"]["emotion"] == "happy" and picked["data"]["stage"] == "source"
    assert shown["data"]["emotions"][0]["current"] is True
    assert shown["data"]["emotions"][0]["images"] == []  # nothing built yet; `images` is the per-Stage list (ticket 0298)
    for name in ("import", "pick"):
        assert "emotion" in schemas[name]["input"]["properties"]  # type: ignore[index]
    kind = next(k for k in project.json("describe", "portrait")["data"]["kinds"] if k["name"] == "portrait")
    source = next(s for s in kind["stages"] if s["name"] == "source")
    assert {"emotion", "emotion_remove", "emotion_rename", "emotion_pick"} <= {d["name"] for d in source["decisions"]}
    stages = {s["name"]: s for s in kind["stages"]}
    assert "portrait.out_of_canvas" in {c["code"] for c in stages["finish"]["checks"]}  # ticket 0321
    assert {"mode"} <= {p["name"] for p in stages["register"]["params"]} and "head_top" in {p["name"] for p in stages["fit"]["params"]}


def test_import_of_loop_frames_validates(project: Kiripix, schemas: dict[str, dict[str, object]]) -> None:
    """The Loop shape of `import --loop` (ticket 0193)."""
    from test_loop_kit import a_frame_loop, painted, write_kit

    a_frame_loop(project)
    write_kit(project, 3)

    imported = project.json("import", "room.alley", painted(project, 1), painted(project, 2), "--loop", "lamp_glow")

    jsonschema.validate(imported, schemas["import"]["output"])
    assert imported["data"]["loop"] == "lamp_glow"
    properties = schemas["import"]["input"]["properties"]  # type: ignore[index]
    assert "loop" in properties and "frames" in properties


def test_import_and_pick_of_an_edit_frame_validate(project: Kiripix, schemas: dict[str, dict[str, object]]) -> None:
    """The edit-frame shapes of `import --loop --frame` and `pick --loop --frame` (ticket 0219)."""
    from test_loop_edit_frames import edit_frame, edits_loop, pick_frame
    from test_looks_build import edited

    edits_loop(project)

    imported = edit_frame(project, "one.png", edited(), 1)
    picked = pick_frame(project, imported["data"]["variant"], 1)

    jsonschema.validate(imported, schemas["import"]["output"])
    jsonschema.validate(picked, schemas["pick"]["output"])
    assert imported["data"]["frame"] == 1 and picked["data"]["loop"] == "lamp_glow" and picked["data"]["frame"] == 1
    for name in ("import", "pick"):
        properties = schemas[name]["input"]["properties"]  # type: ignore[index]
        assert "loop" in properties and "frame" in properties


LOOK_DECISIONS = {
    "look": {"look": "door", "condition": "door:shut"},
    "polygon": {"look": "door", "points": [[0, 0], [4, 0], [4, 4]]},
    "brush": {"look": "door", "radius": 1, "points": [[1, 1], [2, 2]]},
    "difference": {"look": "door", "x0": 0, "y0": 0, "x1": 5, "y1": 5, "tolerance": 4, "specks": 16},
    "solid": {"look": "door", "points": [[0, 0], [4, 0], [4, 4]]},
}


@pytest.mark.parametrize("decision", sorted(LOOK_DECISIONS))
def test_the_decisions_of_a_look_validate(project: Kiripix, schemas: dict[str, dict[str, object]],
                                          decision: str) -> None:
    """The `looks` Stage's Decisions (ticket 0130): each is recorded, and `describe room` lists it."""
    variant = _imported(project)
    if decision == "difference":  # made on the Plate, which has to exist
        project.json("pick", "room.alley", variant)
        project("run", "room.alley", "--json")
    entry = json.dumps({"decision": decision, "data": LOOK_DECISIONS[decision]})

    result = project.json("decide", "room.alley", "looks", "--decision", entry)

    jsonschema.validate(result, schemas["decide"]["output"])
    kind = next(k for k in project.json("describe", "room")["data"]["kinds"] if k["name"] == "room")
    stage = next(s for s in kind["stages"] if s["name"] == "looks")
    assert decision in [d["name"] for d in stage["decisions"]]


LOOP_EDITS = {"rename": {"loop": "glow", "to": "lantern"}, "remove": {"loop": "glow"},
              "hold": {"loop": "glow", "frame": 1, "points": [[0, 0], [4, 0], [4, 4]]}}  # `hold`: ticket 0220


@pytest.mark.parametrize("decision", sorted(LOOP_EDITS))
def test_the_decisions_that_rename_and_remove_a_loop_validate(project: Kiripix, schemas: dict[str, dict[str, object]],
                                                              decision: str) -> None:
    """The `loops` Stage's `rename` and `remove` (ticket 0207) and `hold` (ticket 0220): each is recorded, and `describe room` lists it."""
    _imported(project)
    declare = json.dumps({"decision": "loop", "data": {"loop": "glow"}})
    project.json("decide", "room.alley", "loops", "--decision", declare)
    entry = json.dumps({"decision": decision, "data": LOOP_EDITS[decision]})

    result = project.json("decide", "room.alley", "loops", "--decision", entry)

    jsonschema.validate(result, schemas["decide"]["output"])
    kind = next(k for k in project.json("describe", "room")["data"]["kinds"] if k["name"] == "room")
    stage = next(s for s in kind["stages"] if s["name"] == "loops")
    assert decision in [d["name"] for d in stage["decisions"]]


def test_the_link_decision_validates(project: Kiripix, schemas: dict[str, dict[str, object]]) -> None:
    """The `place` Stage's `link` Decision (ticket 0265): recorded, and `describe room` lists it."""
    _imported(project)
    data = {"id": "hop.down", "from": [1, 2], "to": [30, 40], "kind": "hop", "two_way": False}

    result = project.json("decide", "room.alley", "place", "--decision", json.dumps({"decision": "link", "data": data}))

    jsonschema.validate(result, schemas["decide"]["output"])
    kind = next(k for k in project.json("describe", "room")["data"]["kinds"] if k["name"] == "room")
    stage = next(s for s in kind["stages"] if s["name"] == "place")
    assert "link" in [d["name"] for d in stage["decisions"]]


def test_an_icon_validates(project: Kiripix, schemas: dict[str, dict[str, object]]) -> None:
    """The `icon` Kind (ticket 0262): `new`, `describe` and `show` answer in their shapes."""
    made = project.json("new", "icon", "key")
    described = project.json("describe", "icon")
    shown = project.json("show", "icon.key")

    jsonschema.validate(made, schemas["new"]["output"])
    jsonschema.validate(described, schemas["describe"]["output"])
    jsonschema.validate(shown, schemas["show"]["output"])
    kind = next(k for k in described["data"]["kinds"] if k["name"] == "icon")
    assert [s["name"] for s in kind["stages"]][:6] == ["brief", "source", "cutout", "fit", "palette", "finish"]
    assert "icon.size" in {c["code"] for s in kind["stages"] for c in s["checks"]}


def test_a_wearable_validates(project: Kiripix, schemas: dict[str, dict[str, object]]) -> None:
    """The `wearable` Kind (ticket 0290): `new --body`, `describe`, and the `wearable.body_unknown` refusal."""
    project.json("new", "character", "zed")

    made = project.json("new", "wearable", "hair", "--body", "character.zed")
    described = project.json("describe", "wearable")
    refused = project.json("new", "wearable", "cap", "--body", "character.nobody", expect=1)
    shown = project.json("show", "character.zed")  # the tile and the body's Wearables (ticket 0296)

    for result, name in ((made, "new"), (described, "describe"), (refused, "new"), (shown, "show")):
        jsonschema.validate(result, schemas[name]["output"])
    assert shown["data"]["tile"] == 16 and shown["data"]["wearables"] == [{"asset": "wearable.hair", "order": 10}]
    assert "body" in schemas["new"]["input"]["properties"]  # type: ignore[index]
    assert refused["findings"][0]["code"] == "wearable.body_unknown"


def test_an_npc_validates(project: Kiripix, schemas: dict[str, dict[str, object]]) -> None:
    """The `npc` Kind (ticket 0356): `new --base`, `describe`, and the `npc.base_unknown` refusal."""
    project.json("new", "character", "zed")

    made = project.json("new", "npc", "guard", "--base", "character.zed")
    described = project.json("describe", "npc")
    refused = project.json("new", "npc", "thief", "--base", "character.nobody", expect=1)
    described_project = project.json("describe", "project")

    for result, name in ((made, "new"), (described, "describe"), (refused, "new"), (described_project, "describe")):
        jsonschema.validate(result, schemas[name]["output"])
    assert [s["name"] for s in described["data"]["kinds"][0]["stages"]] == ["choose", "export"]
    assert refused["findings"][0]["code"] == "npc.base_unknown"


def test_an_npc_crowd_validates(project: Kiripix, schemas: dict[str, dict[str, object]]) -> None:
    """`new npc --count/--seed/--wearables/--choices` and `--reroll` (ticket 0359), and `cast-sheet --match`'s refusal."""
    path = project.cwd / "kiripix.toml"
    path.write_text(path.read_text("utf-8") + '\n[[character.ramps]]\nname = "hair"\nlength = 2\n'
                    'choices = { auburn = [[0, 0, 0], [29, 43, 83]], blond = [[0, 0, 0], [95, 87, 79]] }\n', encoding="utf-8")
    project.json("new", "character", "zed")
    project.json("new", "wearable", "hair", "--body", "character.zed")

    made = project.json("new", "npc", "guards", "--base", "character.zed", "--count", "2", "--seed", "1",
                        "--wearables", "wearable.h*", "--choices", "hair=auburn,blond")
    again = project.json("new", "npc", "npc.guards_01", "--reroll", "--seed", "2")
    refused = project.json("new", "npc", "guards", "--base", "character.zed", "--count", "2", expect=1)
    none = project.json("cast-sheet", "--match", "npc.nobody_*", expect=1)

    for result in (made, again, refused, none):
        jsonschema.validate(result, schemas["new" if result is not none else "cast-sheet"]["output"])
    assert [n["asset"] for n in made["data"]["crowd"]] == ["npc.guards_01", "npc.guards_02"]
    assert again["data"]["crowd"][0]["asset"] == "npc.guards_01"
    assert refused["findings"][0]["code"] == "new.crowd_incomplete"
    for name in ("count", "seed", "wearables", "choices", "reroll"):
        assert name in schemas["new"]["input"]["properties"]  # type: ignore[index]
    assert "match" in schemas["cast-sheet"]["input"]["properties"]  # type: ignore[index]


def test_a_bad_decision_of_a_look_is_refused(project: Kiripix) -> None:
    _imported(project)

    for decision, data in (("polygon", {"look": "door", "points": [[0, 0], [1, 1]]}),
                           ("solid", {"look": "door", "points": [[0, 0], [1, 1]]}),
                           ("difference", {"look": "door", "x0": 0, "y0": 0, "x1": 5}),
                           ("brush", {"look": "Door", "radius": 1, "points": [[1, 1]]}),
                           ("look", {"look": "door", "condition": ""})):
        entry = json.dumps({"decision": decision, "data": data})
        assert project("decide", "room.alley", "looks", "--decision", entry, "--json").code == 1, decision


def test_an_error_result_validates_too(project: Kiripix, schemas: dict[str, dict[str, object]]) -> None:
    result = project.json("new", "dragon", "x", expect=1)

    jsonschema.validate(result, schemas["new"]["output"])
    finding = result["findings"][0]
    assert set(finding) == {"code", "severity", "message", "position", "fix", "owner_action"}


def test_schema_for_an_unknown_command(kpx: Kiripix) -> None:
    finding = kpx.json("schema", "paint", expect=1)["findings"][0]

    assert finding["code"] == "command.unknown"
    assert "op quantize" in finding["message"]


def test_a_usage_error_is_exit_1_with_one_json_object(kpx: Kiripix) -> None:
    result = kpx("new", "--json")

    assert result.code == 1
    assert result.json["ok"] is False
    assert result.json["findings"][0]["code"] == "input.invalid"


def test_text_mode_prints_findings_on_stderr(kpx: Kiripix) -> None:
    result = kpx("status")

    assert result.code == 1
    assert result.stdout == ""
    assert "project.not_found" in result.stderr and "fix: kiripix init" in result.stderr


def test_kpx_is_an_alias(tmp_path: Path) -> None:
    scripts = Path(__import__("sys").executable).parent
    assert any((scripts / name).exists() for name in ("kpx", "kpx.exe"))


def test_a_sprites_gen_approve_and_cost_validate(project: Kiripix, schemas: dict[str, dict[str, object]]) -> None:
    """The shapes of `gen` for a sprite (ticket 0388): waiting for the Owner, then approved, and `cost` with generations."""
    from test_gen import providers
    from test_gen_sprite import SPRITE, sprite

    sprite(project, approve="each")

    waiting = project.json("gen", SPRITE, "--prompt", "a raccoon", expect=3)
    approved = project.json("approve", waiting["data"]["call"], owner=True)
    providers(project, approve="none")
    sent = project.json("gen", SPRITE, "--state", "hop", "--prompt", "a hop")
    spent = project.json("cost", "--month")

    jsonschema.validate(waiting, schemas["gen"]["output"])
    jsonschema.validate(approved, schemas["approve"]["output"])
    jsonschema.validate(sent, schemas["gen"]["output"])
    jsonschema.validate(spent, schemas["cost"]["output"])
    assert waiting["data"]["operation"] == "character" and approved["data"]["sent"]["sheet"]
    assert sent["data"]["clips"] == ["hop"] and spent["data"]["terms"]["pixellab"]


def test_a_sprites_image_pick_and_show_validate(project: Kiripix, schemas: dict[str, dict[str, object]]) -> None:
    """The shapes of `gen --image`, `pick` on a sprite and `show` with its character (ticket 0390)."""
    from test_gen_sprite import SPRITE, sprite

    sprite(project)

    made = project.json("gen", SPRITE, "--image", "--prompt", "a raccoon", "-n", "2")
    picked = project.json("pick", SPRITE, made["data"]["variants"][0])
    project.json("gen", SPRITE, "--prompt", "a raccoon", "--view", "side")
    shown = project.json("show", SPRITE)

    jsonschema.validate(made, schemas["gen"]["output"])
    jsonschema.validate(picked, schemas["pick"]["output"])
    jsonschema.validate(shown, schemas["show"]["output"])
    assert picked["data"]["clip"] == "idle" and shown["data"]["pixellab"]["view"] == "side"


def test_a_keyframes_clip_and_the_pixellab_mark_validate(project: Kiripix, schemas: dict[str, dict[str, object]]) -> None:
    """The shapes of `gen --motion keyframes`, `set <sprite> pixellab` and `show` of a sprite marked faceless (ticket 0391)."""
    from test_gen_sprite import SPRITE, TOPPLE, a_bin

    a_bin(project)

    refused = project("gen", SPRITE, "--clip", "topple", "--motion", "keyframes", "--from", "standing", "--prompt", "x", "--json")
    marked = project.json("set", SPRITE, "pixellab", "faces=false")
    sent = project.json("gen", SPRITE, *TOPPLE)
    shown = project.json("show", SPRITE)

    jsonschema.validate(sent, schemas["gen"]["output"])
    jsonschema.validate(marked, schemas["set"]["output"])
    jsonschema.validate(shown, schemas["show"]["output"])
    assert refused.codes == ["gen.keyframes_need_end"] and sent["data"]["clips"] == ["topple"]
    assert shown["data"]["pixellab"]["faces"] is False and shown["data"]["pixellab"]["character_id"] is None
