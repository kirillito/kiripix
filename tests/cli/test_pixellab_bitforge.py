"""PixelLab's bitforge through `gen --model bitforge`, and the estimates of the image models (ticket 0413), over the fake
transport of the test recipes (`pixellab-requests/`): no test reaches the network. bitforge answers at once, one image a
request, charged 1 generation."""

import base64
import io
import json

from PIL import Image

from conftest import Kiripix, save_image
from test_gen import PROP, ledger, pending, providers
from test_gen_sprite import a_style_sprite, sprite
from test_pixellab import pixellab, requests
from test_pixellab_ui import nothing_sent, posts
from test_sprite import SPRITE

BITFORGE = ("--provider", "pixellab", "--model", "bitforge")
USD = 0.0173  # a generation, the dated rate


def decoded(image: dict[str, str]) -> Image.Image:
    return Image.open(io.BytesIO(base64.b64decode(image["base64"])))


def test_bitforge_sends_the_prompt_size_and_background_and_records_its_generation(project: Kiripix) -> None:
    pixellab(project)

    data = project.json("gen", PROP, *BITFORGE, "--size", "16x16", "--prompt", "a small brass key")["data"]

    [post] = posts(project)
    assert post["path"] == "/create-image-bitforge"
    assert post["body"] == {"description": "a small brass key", "image_size": {"width": 16, "height": 16},
                            "no_background": True}  # no style image: no style_strength; no palette: no color_image
    assert data["sent"] is True and data["model"] == "bitforge" and len(data["variants"]) == 1
    assert data["estimated_generations"] == 1 and data["estimated_usd"] == USD and data["generations"] == 1.0
    [line] = ledger(project)
    assert line["model"] == "bitforge" and line["generations"] == 1.0 and line["estimated"] is False
    assert line["usd"] == USD and line["images"] == 1
    assert [r["method"] for r in requests(project)] == ["POST"]  # synchronous: no job to poll


def test_bitforge_sends_the_style_image_its_strength_the_palette_as_a_colour_image_and_the_seed(project: Kiripix) -> None:
    pixellab(project)
    save_image(project.cwd / "style.png", (24, 16))
    palette = ("#081820", "#346856", "#88c070", "#e0f8d0")

    project.json("gen", PROP, *BITFORGE, "--size", "32x32", "--reference", "style.png", "--seed", "7",
                 "--target-palette", ",".join(palette), "--keep-background", "--prompt", "a key")
    project.json("gen", PROP, *BITFORGE, "--size", "32x32", "--reference", "style.png", "--style-strength", "80",
                 "--prompt", "a key")

    default, strong = (p["body"] for p in posts(project))
    assert set(default) == {"description", "image_size", "no_background", "style_image", "style_strength", "color_image",
                            "seed"}
    assert set(default["style_image"]) == {"type", "base64", "format"}  # a bare base64 image, not generate-image-v2's {image, size}
    assert decoded(default["style_image"]).size == (24, 16)
    assert default["style_strength"] == 50 and strong["style_strength"] == 80  # balanced unless asked
    assert default["seed"] == 7 and default["no_background"] is False and "seed" not in strong
    colours = decoded(default["color_image"]).convert("RGB")
    assert colours.size == (4, 1)
    assert ["#%02x%02x%02x" % colours.getpixel((x, 0)) for x in range(4)] == list(palette)
    assert "color_image" not in strong


def test_n_images_are_n_requests_with_the_seed_counted_up(project: Kiripix) -> None:
    pixellab(project)

    data = project.json("gen", PROP, *BITFORGE, "-n", "3", "--seed", "7", "--size", "24x24", "--prompt", "a key")["data"]

    assert [p["body"]["seed"] for p in posts(project)] == [7, 8, 9]
    assert len(data["variants"]) == 3 and data["generations"] == 3.0 and data["estimated_generations"] == 3
    [line] = ledger(project)  # one call, one line
    assert line["images"] == 3 and line["generations"] == 3.0 and line["usd"] == round(3 * USD, 6)


def test_a_later_request_that_fails_keeps_the_images_already_made(project: Kiripix) -> None:
    pixellab(project)

    data = project.json("gen", PROP, *BITFORGE, "-n", "3", "--prompt", "a FAIL-AFTER-2 key")["data"]
    first = project("gen", PROP, *BITFORGE, "-n", "2", "--prompt", "a FAIL-AFTER-0 key", "--json")

    assert len(data["variants"]) == 2 and data["generations"] == 2.0  # charged for the two made
    assert first.codes == ["provider.call_failed"] and "HTTP 500" in first.json["findings"][0]["message"]
    [line] = ledger(project)  # the call that made nothing was charged nothing
    assert line["images"] == 2 and line["generations"] == 2.0


def test_a_size_outside_16_to_200_is_refused_naming_the_limit(project: Kiripix) -> None:
    pixellab(project)

    over = project("gen", PROP, *BITFORGE, "--size", "201x200", "--prompt", "a key", "--json")
    long = project("gen", PROP, *BITFORGE, "--size", "256x128", "--prompt", "a key", "--json")  # 32768 px, a side past 200
    small = project("gen", PROP, *BITFORGE, "--size", "15x32", "--prompt", "a key", "--json")
    default = project.json("gen", PROP, *BITFORGE, "--prompt", "a key")["data"]  # a Prop's 1024 square, fitted

    assert over.code == 1 and over.codes == ["provider.size_unsupported"]
    message = over.json["findings"][0]["message"]
    assert "16 to 200 px" in message and "200x200 (40000 px)" in message
    assert "--size 200x199" in over.json["findings"][0]["fix"]
    assert long.codes == ["provider.size_unsupported"] and "--size 200x100" in long.json["findings"][0]["fix"]
    assert small.codes == ["provider.size_unsupported"] and "--size 16x32" in small.json["findings"][0]["fix"]
    assert default["size"] == "200x200"
    assert [p["body"]["image_size"] for p in posts(project)] == [{"width": 200, "height": 200}]


def test_options_bitforge_cant_take_are_refused_before_anything_is_sent(project: Kiripix) -> None:
    pixellab(project)
    save_image(project.cwd / "style.png", (24, 16))

    cap = project("gen", PROP, *BITFORGE, "--max-colours", "8", "--prompt", "a key", "--json")
    no_style = project("gen", PROP, *BITFORGE, "--style-strength", "60", "--prompt", "a key", "--json")
    image_model = project("gen", PROP, "--provider", "pixellab", "--reference", "style.png", "--style-strength", "60",
                          "--prompt", "a key", "--json")
    too_strong = project("gen", PROP, *BITFORGE, "--reference", "style.png", "--style-strength", "101", "--prompt", "a",
                         "--json")

    assert cap.codes == ["gen.palette_invalid"] and "--max-colours" in cap.json["findings"][0]["message"]
    assert "--max-colours" not in cap.json["findings"][0]["fix"]
    assert no_style.codes == ["gen.style_strength_unsupported"] and "--reference" in no_style.json["findings"][0]["message"]
    assert image_model.codes == ["gen.style_strength_unsupported"]
    assert "bitforge does" in image_model.json["findings"][0]["message"]
    assert "--style-strength" not in image_model.json["findings"][0]["fix"]
    assert too_strong.code == 1
    assert nothing_sent(project)


def test_the_estimates_generate_image_v2_ten_a_call_bitforge_one_an_image(project: Kiripix) -> None:
    pixellab(project)
    providers(project, approve="each")

    def estimate(*flags: str) -> tuple[float, float]:
        call = project("gen", PROP, "--provider", "pixellab", *flags, "--prompt", "a key", "--json").json["data"]["pending"]
        return call["estimated_generations"], call["estimated_usd"]

    assert estimate("--size", "16x16") == (10, round(10 * USD, 6))
    assert estimate("--size", "256x256", "-n", "4") == (10, round(10 * USD, 6))  # one call, however many candidates
    assert estimate("--model", "bitforge", "--size", "200x200") == (1, USD)
    assert estimate("--model", "bitforge", "-n", "4") == (4, round(4 * USD, 6))
    again = project.json("approve", "--list", owner=True)["data"]["pending"][-1]["again"]
    assert "--model bitforge" in again and "-n 4" in again


def test_a_style_strength_waits_in_the_pending_call_and_a_version_4_call_still_approves(project: Kiripix) -> None:
    pixellab(project)
    providers(project, approve="each")
    save_image(project.cwd / "style.png", (24, 16))

    waiting = project.json("gen", PROP, *BITFORGE, "--reference", "style.png", "--style-strength", "30",
                           "--prompt", "a key", expect=3)["data"]
    older = project.json("gen", PROP, *BITFORGE, "--reference", "style.png", "--prompt", "an old key", expect=3)["data"]
    path = project.cwd / ".kiripix" / "calls" / f"{older['call']}.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    del document["style_strength"]
    path.write_text(json.dumps({**document, "schema_version": 4}), encoding="utf-8")

    assert waiting["pending"]["style_strength"] == 30 and waiting["pending"]["schema_version"] == 6
    assert "--style-strength 30" in waiting["pending"]["again"]
    project.json("approve", waiting["call"], owner=True)
    project.json("approve", older["call"], owner=True)
    assert [p["body"]["style_strength"] for p in posts(project)] == [30, 50]
    assert pending(project) == []


def test_a_sprite_image_takes_bitforge_with_its_style_and_strength(project: Kiripix) -> None:
    sprite(project)
    a_style_sprite(project)

    data = project.json("gen", SPRITE, "--image", "--model", "bitforge", "--style", "sprite.raccoon", "--style-strength",
                        "70", "--prompt", "a boss raccoon", "-n", "2")["data"]
    big = project("gen", SPRITE, "--image", "--model", "bitforge", "--canvas", "256", "--prompt", "x", "--json")
    unstyled = project("gen", SPRITE, "--image", "--model", "bitforge", "--style-strength", "70", "--prompt", "x", "--json")
    not_image = project("gen", SPRITE, "--model", "bitforge", "--prompt", "a raccoon", "--json")
    unknown = project("gen", SPRITE, "--image", "--model", "bitforge-9", "--prompt", "x", "--json")

    first, second = posts(project)
    assert first["path"] == "/create-image-bitforge" and first["body"]["image_size"] == {"width": 64, "height": 64}
    assert decoded(first["body"]["style_image"]).size == (16, 20) and first["body"]["style_strength"] == 70
    assert second["body"]["style_strength"] == 70
    assert data["model"] == "bitforge" and len(data["variants"]) == 2 and data["generations"] == 2.0
    assert big.codes == ["provider.size_unsupported"] and "--canvas 200" in big.json["findings"][0]["fix"]
    assert unstyled.codes == ["gen.style_strength_unsupported"] and "--style" in unstyled.json["findings"][0]["message"]
    assert not_image.codes == ["gen.flag_unsupported"] and "--model" not in not_image.json["findings"][0]["fix"]
    assert unknown.codes == ["provider.model_unknown"]
