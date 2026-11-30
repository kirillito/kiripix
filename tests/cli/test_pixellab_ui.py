"""PixelLab's `generate-ui-v2` through `gen --model`, the target palette, and PixelLab's plan counted in generations (ticket
0411), over the fake transport of the test recipes (`pixellab-requests/`): no test reaches the network."""

from datetime import UTC, datetime, timedelta
from typing import Any

from conftest import Kiripix, save_image
from test_gen import PROP, ledger, pending, providers
from test_pixellab import pixellab, requests

UI = ("--provider", "pixellab", "--model", "generate-ui-v2")
NOTEBOOK = ("#f8e0c4", "#e8d8c8", "#303058", "#404070")


def plan(project: Kiripix, generations: int, since: str | None = None) -> None:
    """PixelLab's plan in kiripix.toml's [providers]: `generations` a month, from `since` (today by default)."""
    path = project.cwd / "kiripix.toml"
    since = since or datetime.now(UTC).strftime("%Y-%m-%d")
    text = path.read_text(encoding="utf-8").replace(
        "[providers]\n", f'[providers]\npixellab_generations_month = {generations}\npixellab_plan_since = "{since}"\n', 1)
    path.write_text(text, encoding="utf-8")


def posts(project: Kiripix) -> list[dict[str, Any]]:
    return [r for r in requests(project) if r["method"] == "POST"]


def nothing_sent(project: Kiripix) -> bool:
    return not (project.cwd / "pixellab-requests").exists() and ledger(project) == [] and pending(project) == []


def test_generate_ui_v2_sends_the_prompt_size_seed_concept_image_and_target_palette(project: Kiripix) -> None:
    pixellab(project)
    save_image(project.cwd / "concept.png", (300, 200))

    data = project.json("gen", PROP, *UI, "--size", "256x256", "--seed", "7", "--reference", "concept.png",
                        "--target-palette", "#F8E0C4, #e8d8c8,#303058 #404070", "--max-colours", "4",
                        "--prompt", "a notebook-paper panel")["data"]

    [post] = posts(project)
    body = post["body"]
    assert post["path"] == "/generate-ui-v2"
    assert set(body) == {"description", "image_size", "no_background", "seed", "concept_image", "target_palette"}
    assert body["description"] == "a notebook-paper panel" and body["image_size"] == {"width": 256, "height": 256}
    assert body["no_background"] is True and body["seed"] == 7
    assert body["concept_image"]["size"] == {"width": 300, "height": 200}  # past 256 px: the concept image isn't a style image
    assert body["concept_image"]["image"]["type"] == "base64"
    assert body["target_palette"] == {"colors": list(NOTEBOOK), "max_colors": 4}
    assert data["sent"] is True and data["model"] == "generate-ui-v2" and data["size"] == "256x256"
    assert len(data["variants"]) == 1 and data["generations"] == 10.0
    [line] = ledger(project)
    assert line["model"] == "generate-ui-v2" and line["generations"] == 10.0 and line["estimated"] is False
    assert line["usd"] == round(10 * 0.0173, 6)


def test_the_again_command_quotes_the_palette_so_a_shell_keeps_it(project: Kiripix) -> None:
    pixellab(project)
    providers(project, approve="each")

    result = project("gen", PROP, *UI, "--target-palette", ",".join(NOTEBOOK), "--prompt", "a panel", "--json")

    again = result.json["data"]["pending"]["again"]
    assert f'--target-palette "{",".join(NOTEBOOK)}"' in again and "--model generate-ui-v2" in again
    assert result.json["data"]["pending"]["palette"] == list(NOTEBOOK)


def test_the_target_palette_comes_from_a_hex_or_gpl_file_with_its_name(project: Kiripix) -> None:
    pixellab(project)
    (project.cwd / "notebook.hex").write_text("F8E0C4\ne8d8c8\n#303058\n404070\n", encoding="utf-8")
    (project.cwd / "notebook.gpl").write_text(
        "GIMP Palette\nName: Notebook\nColumns: 4\n#\n248 224 196 cream\n232 216 200 paper\n48 48 88 navy\n64 64 112 ink\n",
        encoding="utf-8")

    project.json("gen", PROP, *UI, "--target-palette", "notebook.hex", "--prompt", "a panel")
    project.json("gen", PROP, "--provider", "pixellab", "--target-palette", "notebook.gpl", "--prompt", "a bench")

    hexed, gpl = posts(project)
    assert hexed["body"]["target_palette"] == {"colors": list(NOTEBOOK), "name": "notebook"}
    assert gpl["path"] == "/generate-image-v2"  # the image model takes the palette too
    assert gpl["body"]["target_palette"] == {"colors": list(NOTEBOOK), "name": "Notebook"}


def test_a_bad_palette_is_refused_before_anything_is_sent(project: Kiripix) -> None:
    pixellab(project)

    not_hex = project("gen", PROP, *UI, "--target-palette", "#f8e0c4,navy", "--prompt", "a panel", "--json")
    one = project("gen", PROP, *UI, "--target-palette", "#f8e0c4", "--prompt", "a panel", "--json")
    too_many = project("gen", PROP, *UI, "--max-colours", "65", "--prompt", "a panel", "--json")

    assert not_hex.codes == ["gen.palette_invalid"] and "'navy'" in not_hex.json["findings"][0]["message"]
    assert one.codes == ["gen.palette_invalid"] and "2 to 256" in one.json["findings"][0]["message"]
    assert too_many.codes == ["gen.palette_invalid"] and "2 to 64" in too_many.json["findings"][0]["message"]
    assert "--max-colours" not in too_many.json["findings"][0]["fix"]
    assert nothing_sent(project)


def test_a_size_over_the_aspect_max_is_refused_naming_the_allowed_pairs(project: Kiripix) -> None:
    pixellab(project)

    square = project("gen", PROP, *UI, "--size", "513x513", "--prompt", "a panel", "--json")
    wide = project("gen", PROP, *UI, "--size", "689x384", "--prompt", "a bar", "--json")
    tiny = project("gen", PROP, *UI, "--size", "15x64", "--prompt", "a bar", "--json")

    assert square.code == 1 and square.codes == ["provider.size_unsupported"]
    message = square.json["findings"][0]["message"]
    assert "512x512 (1:1)" in message and "688x384 or 384x688 (16:9)" in message
    assert "600x448 or 448x600 (4:3)" in message and "632x424 or 424x632 (3:2)" in message
    assert "--size 256x256" in square.json["findings"][0]["fix"]  # the aspect's cheapest tier
    assert wide.codes == ["provider.size_unsupported"] and "(688x384)" in wide.json["findings"][0]["message"]
    assert tiny.codes == ["provider.size_unsupported"] and "at least 16x16" in tiny.json["findings"][0]["message"]
    assert nothing_sent(project)


def test_generate_ui_v2_is_estimated_in_generations_by_canvas_and_aspect(project: Kiripix) -> None:
    pixellab(project)
    providers(project, approve="each")

    def estimate(size: str | None) -> tuple[float, float, str]:
        sized = ("--size", size) if size else ()
        call = project("gen", PROP, *UI, *sized, "--prompt", "a panel", "--json").json["data"]["pending"]
        return call["estimated_generations"], call["estimated_usd"], call["size"]

    tiers = {size: estimate(size)[0] for size in ("16x16", "256x256", "257x257", "341x341", "342x342", "512x512",
                                                  "344x192", "345x192", "458x256", "688x384", "384x688", "600x448",
                                                  "424x632")}

    assert tiers == {"16x16": 10, "256x256": 10, "257x257": 15, "341x341": 15, "342x342": 25, "512x512": 25,
                     "344x192": 10, "345x192": 15, "458x256": 15, "688x384": 25, "384x688": 25, "600x448": 25,
                     "424x632": 25}
    assert estimate("341x341")[1] == round(15 * 0.0173, 6)  # its USD, at the dated rate per generation
    assert estimate(None) == (10, round(10 * 0.0173, 6), "256x256")  # a Prop's 1024 square: the cheapest tier
    image = project("gen", PROP, "--provider", "pixellab", "--prompt", "a bench", "--json").json["data"]["pending"]
    assert image["estimated_usd"] == round(10 * 0.0173, 6) and image["estimated_generations"] == 10  # the image model: 10 a call


def test_options_a_provider_or_model_cant_take_are_refused(project: Kiripix) -> None:
    pixellab(project)
    providers(project, default="fake")
    project.json("new", "sprite", "pigeon")

    model = project("gen", PROP, "--provider", "pixellab", "--model", "generate-ui-v9", "--prompt", "a", "--json")
    seed = project("gen", PROP, "--seed", "3", "--prompt", "a bench", "--json")
    palette = project("gen", PROP, "--target-palette", ",".join(NOTEBOOK), "--prompt", "a bench", "--json")
    sprite = project("gen", "sprite.pigeon", *UI, "--size", "64x64", "--prompt", "a pigeon", "--json")

    assert model.codes == ["provider.model_unknown"] and "generate-ui-v2" in model.json["findings"][0]["message"]
    assert seed.codes == ["gen.seed_unsupported"] and "--seed" not in seed.json["findings"][0]["fix"]
    assert palette.codes == ["gen.palette_unsupported"]
    assert sprite.codes == ["gen.not_for_sprite"] and "--size" in sprite.json["findings"][0]["message"]
    assert ledger(project) == [] and pending(project) == []


def test_on_the_plan_pixellab_is_capped_in_generations_and_leaves_the_usd_budget(project: Kiripix) -> None:
    pixellab(project)
    providers(project, budget_usd_month=0.05)  # less than one UI call's USD value: the plan, not this, caps PixelLab
    plan(project, 15)

    first = project.json("gen", PROP, *UI, "--prompt", "a panel")["data"]
    second = project("gen", PROP, *UI, "--prompt", "a frame", "--json")
    other = project.json("gen", PROP, "--provider", "fake", "--prompt", "a bench")["data"]  # $0.04, under the USD cap
    cost = project.json("cost")["data"]

    assert first["sent"] is True and first["generations_month"] == 15 and first["remaining_generations"] == 15
    assert first["estimated_generations"] == 10 and first["month_generations"] == 10
    assert second.code == 3 and second.codes == ["cost.generations_exceeded"]
    assert "10 generations" in second.json["findings"][0]["message"] and "5 of PixelLab's 15" in second.json["findings"][0]["message"]
    assert other["sent"] is True
    assert cost["generations_month"] == 15 and cost["generations_used"] == 10 and cost["generations_remaining"] == 5
    assert cost["spent_usd"] == 0.04  # PixelLab's plan line is left out of the USD spend
    text = project("cost").stdout
    assert "PixelLab's plan: 10 of 15 generations used, 5 left" in text
    assert len(posts(project)) == 1  # the refused call was never sent


def test_a_pending_plan_call_states_its_estimate_in_generations(project: Kiripix) -> None:
    pixellab(project)
    providers(project, approve="each")
    plan(project, 2000)

    result = project("gen", PROP, *UI, "--prompt", "a panel", "--json")

    assert result.code == 3 and result.codes == ["provider.approval_needed"]
    assert "est. 10 generations" in result.json["findings"][0]["message"]
    call = result.json["data"]["pending"]
    assert call["schema_version"] == 6 and call["remaining_generations"] == 2000 and call["generations_month"] == 2000
    listed = project("approve", "--list", owner=True).stdout
    assert "est. 10 generations" in listed


def test_pixellab_lines_before_the_plan_count_in_usd_and_use_no_generations(project: Kiripix) -> None:
    pixellab(project)
    tomorrow = (datetime.now(UTC) + timedelta(days=1)).strftime("%Y-%m-%d")
    plan(project, 2000, since=tomorrow)

    data = project.json("gen", PROP, "--provider", "pixellab", "--prompt", "a GENERATIONS bench")["data"]
    cost = project.json("cost")["data"]

    assert data["generations_month"] is None  # before the plan: paid from credits, capped in USD
    assert cost["generations_used"] == 0 and cost["spent_usd"] == round(1.0 * 0.0173, 6)


def test_without_a_plan_pixellab_counts_in_usd_as_before(project: Kiripix) -> None:
    pixellab(project)

    project.json("gen", PROP, *UI, "--prompt", "a panel")
    cost = project.json("cost")["data"]

    assert cost["generations_month"] is None and cost["generations_used"] is None
    assert cost["spent_usd"] == round(10 * 0.0173, 6)
    assert "schema_version = 17" in (project.cwd / "kiripix.toml").read_text(encoding="utf-8")
