"""PixelLab's pixflux through `gen --model pixflux` (ticket 0415): image-to-image from our own art with `--init`, over the fake
transport of the test recipes (`pixellab-requests/`): no test reaches the network. pixflux answers at once, one image a
request, charged 1 generation; the fake answers the init image back."""

import base64
import io
import json

from PIL import Image

from conftest import Kiripix, save_image
from test_gen import PROP, ledger, pending, providers
from test_gen_sprite import a_style_sprite, sprite
from test_pixellab import pixellab
from test_pixellab_ui import nothing_sent, posts
from test_sprite import SPRITE

PIXFLUX = ("--provider", "pixellab", "--model", "pixflux")
USD = 0.0173  # a generation, the dated rate


def decoded(image: dict[str, str]) -> Image.Image:
    return Image.open(io.BytesIO(base64.b64decode(image["base64"].split(",", 1)[-1])))


def test_an_init_image_is_sent_as_it_is_at_its_own_size_with_its_strength(project: Kiripix) -> None:
    pixellab(project)
    save_image(project.cwd / "gate.png", (48, 40), (120, 80, 40, 255))
    palette = ("#081820", "#346856", "#88c070", "#e0f8d0")

    data = project.json("gen", PROP, *PIXFLUX, "--init", "gate.png", "--init-strength", "150", "--text-guidance", "6.5",
                        "--seed", "3", "--target-palette", ",".join(palette), "--prompt", "the gate swung open")["data"]

    [post] = posts(project)
    assert post["path"] == "/create-image-pixflux"
    body = post["body"]
    assert set(body) == {"description", "image_size", "no_background", "init_image", "init_image_strength",
                         "text_guidance_scale", "seed", "color_image"}
    assert body["description"] == "the gate swung open" and body["image_size"] == {"width": 48, "height": 40}
    assert body["init_image_strength"] == 150 and body["text_guidance_scale"] == 6.5 and body["seed"] == 3
    assert body["no_background"] is True
    init = decoded(body["init_image"]).convert("RGBA")
    assert init.size == (48, 40) and init.getpixel((0, 0)) == (120, 80, 40, 255)  # not padded, not scaled
    assert decoded(body["color_image"]).size == (4, 1)  # the forced palette, as bitforge's
    assert data["size"] == "48x40" and data["model"] == "pixflux" and len(data["variants"]) == 1
    assert data["estimated_generations"] == 1 and data["estimated_usd"] == USD and data["generations"] == 1.0
    [line] = ledger(project)
    assert line["model"] == "pixflux" and line["generations"] == 1.0 and line["estimated"] is False
    [stored] = data["files"]
    assert Image.open(project.cwd / stored).convert("RGBA").getpixel((0, 0)) == (120, 80, 40, 255)  # the fake's echo


def test_without_init_it_paints_from_text_and_leaves_the_defaults_out(project: Kiripix) -> None:
    pixellab(project)

    data = project.json("gen", PROP, *PIXFLUX, "-n", "2", "--seed", "7", "--size", "64x32", "--prompt", "a fridge")["data"]

    first, second = (p["body"] for p in posts(project))
    assert set(first) == {"description", "image_size", "no_background", "seed"}
    assert first["seed"] == 7 and second["seed"] == 8  # -n N is N requests, the seed counted up
    assert data["estimated_generations"] == 2 and data["generations"] == 2.0 and len(data["variants"]) == 2
    default = project.json("gen", PROP, *PIXFLUX, "--prompt", "a fridge", "--keep-background")["data"]
    assert default["size"] == "400x400"  # a Prop's square, fitted to pixflux's largest


def test_an_init_image_of_another_size_than_the_canvas_is_refused_before_sending(project: Kiripix) -> None:
    pixellab(project)
    save_image(project.cwd / "gate.png", (48, 40))
    save_image(project.cwd / "odd.png", (31, 45))

    other = project("gen", PROP, *PIXFLUX, "--init", "gate.png", "--size", "64x64", "--prompt", "open", "--json")
    odd = project("gen", PROP, *PIXFLUX, "--init", "odd.png", "--prompt", "open", "--json")
    odd_sized = project("gen", PROP, *PIXFLUX, "--init", "odd.png", "--size", "32x44", "--prompt", "open", "--json")

    assert other.code == 1 and other.codes == ["provider.reference_size"]
    finding = other.json["findings"][0]
    assert "48x40" in finding["message"] and "64x64" in finding["message"] and "never pads or scales" in finding["message"]
    assert "--size" not in finding["fix"] and "--init gate.png" in finding["fix"]  # its own size is one pixflux takes
    assert odd.codes == ["provider.reference_size"]
    assert "31x45" in odd.json["findings"][0]["message"] and "even sides" in odd.json["findings"][0]["message"]
    assert odd.json["findings"][0]["owner_action"] and odd.json["findings"][0]["fix"] is None
    assert odd_sized.codes == ["provider.reference_size"] and odd_sized.json["findings"][0]["owner_action"]
    assert nothing_sent(project)


def test_sizes_outside_pixfluxs_rule_are_refused_naming_it(project: Kiripix) -> None:
    pixellab(project)

    small = project("gen", PROP, *PIXFLUX, "--size", "16x16", "--prompt", "a key", "--json")  # 256 px of area, under 32x32
    odd = project("gen", PROP, *PIXFLUX, "--size", "33x40", "--prompt", "a key", "--json")
    four = project("gen", PROP, *PIXFLUX, "--size", "190x154", "--prompt", "a key", "--json")  # over 150x150: multiples of 4
    wide = project("gen", PROP, *PIXFLUX, "--size", "402x100", "--prompt", "a key", "--json")

    for refused in (small, odd, four, wide):
        assert refused.codes == ["provider.size_unsupported"], refused.json
        assert "multiples of 4 above 150x150" in refused.json["findings"][0]["message"]
    assert "--size 32x32" in small.json["findings"][0]["fix"]
    assert nothing_sent(project)


def test_background_removal_past_200x200_is_refused_and_keep_background_sends_it(project: Kiripix) -> None:
    pixellab(project)

    removed = project("gen", PROP, *PIXFLUX, "--size", "240x200", "--prompt", "a yard", "--json")
    assert removed.code == 1 and removed.codes == ["provider.background_unsupported"]
    assert "flat colour" in removed.json["findings"][0]["message"]
    assert removed.json["findings"][0]["fix"].endswith("--keep-background")
    assert nothing_sent(project)

    kept = project.json("gen", PROP, *PIXFLUX, "--size", "240x200", "--keep-background", "--prompt", "a yard")["data"]
    small = project.json("gen", PROP, *PIXFLUX, "--size", "200x200", "--prompt", "a yard")["data"]  # 40000 px: still clear

    assert kept["sent"] is True and small["sent"] is True
    assert [p["body"]["no_background"] for p in posts(project)] == [False, True]


def test_options_pixflux_cant_take_and_init_with_another_model_are_refused(project: Kiripix) -> None:
    pixellab(project)
    save_image(project.cwd / "gate.png", (48, 40))

    reference = project("gen", PROP, *PIXFLUX, "--reference", "gate.png", "--prompt", "open", "--json")
    cap = project("gen", PROP, *PIXFLUX, "--max-colours", "8", "--prompt", "open", "--json")
    image_model = project("gen", PROP, "--provider", "pixellab", "--init", "gate.png", "--prompt", "open", "--json")
    no_init = project("gen", PROP, *PIXFLUX, "--init-strength", "150", "--prompt", "open", "--json")
    guidance = project("gen", PROP, "--provider", "pixellab", "--text-guidance", "6", "--prompt", "open", "--json")
    too_strong = project("gen", PROP, *PIXFLUX, "--init", "gate.png", "--init-strength", "1000", "--prompt", "o", "--json")

    assert reference.codes == ["gen.reference_unsupported"] and "--init" in reference.json["findings"][0]["message"]
    assert "--reference" not in reference.json["findings"][0]["fix"]
    assert cap.codes == ["gen.palette_invalid"] and "--max-colours" in cap.json["findings"][0]["message"]
    assert image_model.codes == ["gen.init_unsupported"] and "pixflux does" in image_model.json["findings"][0]["message"]
    assert "--model pixflux" in image_model.json["findings"][0]["fix"]
    assert no_init.codes == ["gen.init_unsupported"] and "--init-strength" not in no_init.json["findings"][0]["fix"]
    assert guidance.codes == ["gen.text_guidance_unsupported"]
    assert too_strong.code == 1  # past the flag's 1 to 999
    assert nothing_sent(project)


def test_a_pending_init_call_approves_and_a_changed_init_image_is_stale(project: Kiripix) -> None:
    pixellab(project)
    providers(project, approve="each")
    save_image(project.cwd / "gate.png", (48, 40))

    waiting = project("gen", PROP, *PIXFLUX, "--init", "gate.png", "--init-strength", "300", "--prompt", "open", "--json")

    [path] = pending(project)
    call = json.loads(path.read_text(encoding="utf-8"))
    assert waiting.code == 3 and call["schema_version"] == 6 and call["init_strength"] == 300
    assert [i["role"] for i in call["inputs"]] == ["init"] and "--init gate.png --init-strength 300" in call["again"]
    sent = project.json("approve", call["id"], owner=True)["data"]["sent"]
    assert sent["sent"] is True and posts(project)[0]["body"]["init_image_strength"] == 300

    project("gen", PROP, *PIXFLUX, "--init", "gate.png", "--prompt", "open", "--json")
    save_image(project.cwd / "gate.png", (48, 40), (1, 2, 3, 255))
    [again] = pending(project)
    stale = project("approve", again.stem, "--json", owner=True)
    assert stale.codes == ["provider.call_stale"]


def test_a_sprite_refuses_init_and_its_image_refuses_a_style_with_pixflux(project: Kiripix) -> None:
    sprite(project)
    a_style_sprite(project)
    save_image(project.cwd / "gate.png", (48, 40))

    init = project("gen", SPRITE, "--image", "--init", "gate.png", "--prompt", "a raccoon", "--json")
    styled = project("gen", SPRITE, "--image", "--model", "pixflux", "--style", "sprite.raccoon", "--prompt", "a raccoon",
                     "--json")

    assert init.codes == ["gen.not_for_sprite"] and "--init" in init.json["findings"][0]["message"]
    assert styled.codes == ["gen.reference_unsupported"]
