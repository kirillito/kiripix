"""A sprite clip with fewer directions than the sprite (ticket 0415): a `clip` Decision's `directions`, or `gen --clip
--directions`, names them; `frames` down to `export` expect only those, and nothing is mirrored."""

import json
import re
from pathlib import Path
from typing import Any

from conftest import Kiripix
from test_export_sprite import FOLDER
from test_gen_sprite import a_character, frames_json, posts, sprite
from test_sprite import SPRITE, WORDS, decide, errors, figure, import_sheet, load, make_zip, new_sprite, png_sheet, sheet_of

EIGHT = ["s", "sw", "w", "nw", "n", "ne", "e", "se"]
GRID = ["e", "s", "w", "n"]  # the game's four grid facings, as the Owner lists them


def climb_zip(project: Kiripix, frames: int = 3) -> str:
    """PixelLab's layout: a `climb` animation in the four grid directions only."""
    entries = {f"animations/climb/{word}/frame_{f:03d}.png": figure((90, 160, 60), hop=f % 2)
               for word in WORDS for f in range(frames)}
    return import_sheet(project, make_zip(project, "climb.zip", entries))


def clip_decisions(folder: Path) -> list[dict[str, Any]]:
    lines = (folder / "decisions" / "frames.jsonl").read_text(encoding="utf-8").splitlines()
    entries = [json.loads(line) for line in lines if line.strip()]
    return [e["data"] for e in entries if e.get("decision") == "clip"]


def eight_direction_sprite(project: Kiripix) -> None:
    new_sprite(project)
    project.json("set", SPRITE, "frames", "directions=8")
    png_sheet(project, sheet_of(EIGHT, 2), 2, directions=EIGHT)


def test_a_clip_in_four_directions_of_an_eight_direction_sprite_fails_until_its_decision_names_them(project: Kiripix) -> None:
    eight_direction_sprite(project)
    climb_zip(project)

    failed = project.json("run", SPRITE, expect=2)
    missing = sorted(f["position"]["field"] for f in failed["findings"] if f["code"] == "frames.direction_missing")
    assert missing == [f"climb/{d}" for d in ("ne", "nw", "se", "sw")]
    assert '"directions"' in failed["findings"][0]["owner_action"]  # the Decision that clears it

    decide(project, "frames", "clip", {"name": "climb", "directions": GRID})
    project.json("run", SPRITE)

    assert errors(project) == []
    climb = next(c for c in frames_json(project.cwd / "assets" / "sprite" / "npc")["clips"] if c["name"] == "climb")
    assert climb["wanted"] == ["s", "w", "n", "e"] and sorted(climb["directions"]) == ["e", "n", "s", "w"]  # compass order
    idle = next(c for c in frames_json(project.cwd / "assets" / "sprite" / "npc")["clips"] if c["name"] == "idle")
    assert "wanted" not in idle and len(idle["directions"]) == 8  # a clip with no Decision's directions: the sprite's
    project.json("export", SPRITE)
    frames = (project.cwd / FOLDER / "frames.tres").read_text("utf-8")
    names = re.findall(r'"name": &"([a-z_]+)"', frames)
    assert sorted(n for n in names if n.startswith("climb_")) == sorted(f"climb_{d}" for d in GRID)  # none for a diagonal
    assert sorted(n for n in names if n.startswith("idle_")) == sorted(f"idle_{d}" for d in EIGHT)


def test_a_clip_decision_leaves_out_its_frames_in_other_directions_and_wants_every_one_it_names(project: Kiripix) -> None:
    folder = new_sprite(project)
    png_sheet(project, sheet_of(["s", "w", "n", "e"], 2), 2)
    climb_zip(project)
    decide(project, "frames", "clip", {"name": "climb", "directions": ["s", "n"], "fps": 12})

    project.json("run", SPRITE)

    climb = next(c for c in frames_json(folder)["clips"] if c["name"] == "climb")
    assert sorted(climb["directions"]) == ["n", "s"] and climb["fps"] == 12
    assert not (folder / "work" / "frames" / "color" / "climb" / "e").exists()
    sheet = load(folder / "work" / "sheet" / "sheet.json")
    assert sorted(next(c for c in sheet["clips"] if c["name"] == "climb")["directions"]) == ["n", "s"]
    assert not [f for f in project.json("check", SPRITE)["findings"] if f["code"] == "sheet.frame_count"]

    decide(project, "frames", "clip", {"name": "climb", "directions": ["s", "n", "ne"]})  # ne: not the sprite's
    result = project.json("run", SPRITE, "frames")
    assert "name ne, which the sprite doesn't ask for" in json.dumps(result["data"])
    assert errors(project) == []


def test_a_direction_the_clip_names_and_lacks_is_still_missing_and_never_mirrored(project: Kiripix) -> None:
    folder = new_sprite(project)
    png_sheet(project, sheet_of(["s", "w", "n", "e"], 2), 2)
    entries = {f"animations/climb/{word}/frame_000.png": figure() for word in ("south", "east")}
    import_sheet(project, make_zip(project, "climb.zip", entries))
    decide(project, "frames", "clip", {"name": "climb", "directions": ["s", "e", "w"]})

    result = project.json("run", SPRITE, "frames", expect=2)

    [finding] = [f for f in result["findings"] if f["code"] == "frames.direction_missing"]
    assert finding["position"]["field"] == "climb/w" and "clip` Decision asks for s, w, e" in finding["message"]
    assert not (folder / "work" / "frames" / "color" / "climb" / "w").exists()


def test_a_clip_decision_with_an_unknown_direction_is_refused(project: Kiripix) -> None:
    new_sprite(project)

    bad = decide(project, "frames", "clip", {"name": "climb", "directions": ["up"]}, expect=1)
    empty = decide(project, "frames", "clip", {"name": "climb", "directions": []}, expect=1)

    assert bad["findings"][0]["code"] == "decision.invalid" and empty["findings"][0]["code"] == "decision.invalid"


def test_describe_names_a_clips_directions(project: Kiripix) -> None:
    [kind] = project.json("describe", "sprite")["data"]["kinds"]

    [frames] = [s for s in kind["stages"] if s["name"] == "frames"]
    [clip] = [d for d in frames["decisions"] if d["name"] == "clip"]
    assert "`directions`" in clip["description"]


def test_gen_clip_with_fewer_directions_records_them_on_the_clip_it_makes(project: Kiripix) -> None:
    folder = sprite(project)
    a_character(project, folder)
    decide(project, "frames", "clip", {"name": "walk", "fps": 10})  # an earlier Decision for the name: kept whole
    project.json("run", SPRITE, "frames")

    sent = project.json("gen", SPRITE, "--clip", "walk", "--motion", "rig", "--directions", "e,s", "--prompt", "walks",
                        "--frames", "4")["data"]

    assert sent["clips"] == ["walk"] and len([p for p in posts(project) if "skeleton" in p["path"]]) == 4
    journal = clip_decisions(folder)
    assert journal[-1] == {"name": "walk", "fps": 10, "directions": ["s", "e"]}
    project.json("run", SPRITE, "frames")  # w and n: not asked for, so not missing
    walk = next(c for c in frames_json(folder)["clips"] if c["name"] == "walk")
    assert walk["wanted"] == ["s", "e"] and walk["fps"] == 10

    project.json("gen", SPRITE, "--clip", "jump", "--motion", "rig", "--prompt", "jumps", "--frames", "4")
    assert [d["name"] for d in clip_decisions(folder)] == ["walk", "walk"]  # jump in every direction: nothing recorded
