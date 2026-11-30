"""`kiripix delete <asset>` (ticket 0414, spec §9 "Deleting an asset"): owner-only; the Asset's folder and its pending calls
go, the cost ledger keeps its lines; refused while another Asset names it or it is a style reference; what it exported
stays in the game until `export --prune`."""

import jsonschema
from conftest import Kiripix
from test_contract import schemas  # noqa: F401  (the fixture)
from test_export import exportable_room
from test_export_ownership import STREET, STREET_MANIFEST, street
from test_gen import PROP, ledger, pending, providers, sending


def test_delete_removes_the_folder_and_its_pending_calls_and_keeps_the_ledger(project: Kiripix) -> None:
    project.json("new", "prop", "bench")
    project.json("new", "prop", "lamp")
    sending(project)
    project.json("gen", PROP, "--prompt", "a bench")  # sent: a Variant and a ledger line
    providers(project, approve="each")
    waiting = project.json("gen", PROP, "--prompt", "another bench", expect=3)["data"]["call"]
    other = project.json("gen", "prop.lamp", "--prompt", "a lamp", expect=3)["data"]["call"]
    spent = ledger(project)

    data = project.json("delete", PROP, owner=True)["data"]

    assert data["asset"] == PROP and data["folder"] == "assets/prop/bench" and data["files"] >= 2
    assert data["rejected_calls"] == [waiting] and data["exported"] is None
    assert not (project.cwd / "assets" / "prop" / "bench").exists()
    assert [p.stem for p in pending(project)] == [other]  # another Asset's call stays
    assert ledger(project) == spent and spent  # the spend keeps its record
    assert not [p for p in (project.cwd / ".kiripix").iterdir() if p.name.startswith(".old-")]  # nothing left over
    assert project.json("show", PROP, expect=1)["findings"][0]["code"] == "asset.not_found"
    assert [a["asset"] for a in project.json("assets")["data"]["assets"]] == ["prop.lamp"]


def test_delete_is_owner_only(project: Kiripix) -> None:
    project.json("new", "prop", "bench")

    refused = project.json("delete", PROP, expect=3)

    assert refused["findings"][0]["owner_action"]
    assert (project.cwd / "assets" / "prop" / "bench" / "asset.toml").is_file()


def test_an_unknown_or_malformed_asset_is_refused(project: Kiripix) -> None:
    missing = project.json("delete", "prop.nowhere", owner=True, expect=1)
    malformed = project.json("delete", "bench", owner=True, expect=1)

    assert missing["findings"][0]["code"] == "asset.not_found"
    assert malformed["findings"][0]["code"] == "asset.invalid_id"


def test_an_asset_another_names_is_refused_with_nothing_changed(project: Kiripix) -> None:
    project.json("new", "character", "hero")
    project.json("new", "wearable", "vest", "--body", "character.hero")
    project.json("new", "wearable", "cap", "--body", "character.hero")
    before = (project.cwd / "assets" / "character" / "hero").rglob("*")
    files = sorted(p.relative_to(project.cwd).as_posix() for p in before)

    refused = project.json("delete", "character.hero", owner=True, expect=1)

    [finding] = refused["findings"]
    assert finding["code"] == "asset.referenced"
    assert "wearable.cap, wearable.vest" in finding["message"] and "wearable.cap, wearable.vest" in finding["owner_action"]
    assert sorted(p.relative_to(project.cwd).as_posix()
                  for p in (project.cwd / "assets" / "character" / "hero").rglob("*")) == files
    project.json("delete", "wearable.vest", owner=True)
    project.json("delete", "wearable.cap", owner=True)
    project.json("delete", "character.hero", owner=True)  # nothing names it now
    assert not (project.cwd / "assets" / "character" / "hero").exists()


def test_a_style_reference_is_refused_until_it_is_taken_out(project: Kiripix) -> None:
    project.json("new", "prop", "bench")
    project.json("style-add", PROP, owner=True)

    refused = project.json("delete", PROP, owner=True, expect=1)

    assert refused["findings"][0]["code"] == "asset.style_reference"
    assert f"kiripix style-remove {PROP}" in refused["findings"][0]["owner_action"]
    project.json("style-remove", PROP, owner=True)
    project.json("delete", PROP, owner=True)
    assert not (project.cwd / "assets" / "prop" / "bench").exists()


def test_an_exported_asset_says_its_files_stay_in_the_game_until_pruned(project: Kiripix,
                                                                         schemas: dict[str, dict[str, object]]) -> None:
    exportable_room(project)
    street(project)
    project.json("run", STREET)
    project.json("export", "--all")

    result = project.json("delete", STREET, owner=True)

    jsonschema.validate(result, schemas["delete"]["output"])
    assert result["data"]["exported"] == "res://kiripix/manifest/room.street.json"
    [finding] = result["findings"]
    assert finding["code"] == "asset.deleted_exported" and finding["severity"] == "warning"
    assert finding["fix"] == f"kiripix export {STREET} --prune"
    assert (project.cwd / STREET_MANIFEST).is_file()  # the game's files stay
    project.json("export", STREET, "--prune")
    assert not (project.cwd / STREET_MANIFEST).exists()
