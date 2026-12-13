"""The Owner's review of a Variant (ticket 0420): `verdict` records a rejection or a note, `attach` stores an agent's findings
and images with a Variant. Both only append to the Asset's folder; neither is a Stage input."""

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from kiripix.checks import Finding
from kiripix.commands.contract import Context, Outcome
from kiripix.commands.registry import CliMeta, LockNeeds, command
from kiripix.core import variant_review as review
from kiripix.core.assets import is_asset_id, load_asset
from kiripix.core.errors import fail
from kiripix.core.project import find_project


class _VariantInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset: str = Field(description="The Asset ID, such as room.queen_west_alley.")
    variant: str = Field(description="The Variant's name, as `kiripix show` lists it. With --look, --loop and --frame, "
                                     "--state or --emotion, one of that place's Variants, as `pick` takes them.")
    look: str | None = Field(None, description="A room's Look: the Variant is one of that Look's edits.")
    loop: str | None = Field(None, description="A room's frame Loop, with --frame: the Variant is one of that frame's edits.")
    frame: int | None = Field(None, ge=0, description="With --loop: the frame, from 1 as `pick --loop --frame` counts (frame 0 "
                                                      "is the room's own and is refused).")
    state: str | None = Field(None, description="A Prop's other state: the Variant is one of that state's.")
    emotion: str | None = Field(None, description="A portrait's emotion: the Variant is one of that emotion's.")
    piece: bool = Field(False, description="An extend piece: a candidate `gen --side` kept (extend/candidates/) or one joined "
                                           "(extend/pieces/); the Variant is its name, the start of its hash.")

    def scope(self) -> review.Scope:
        return review.Scope(look=self.look, loop=self.loop, frame=self.frame, state=self.state, emotion=self.emotion,
                            piece=True if self.piece else None)


def _asset_lock(arguments: _VariantInput) -> str | None:
    return arguments.asset if is_asset_id(arguments.asset) else None


# verdict


class VerdictInput(_VariantInput):
    verdict: review.Verdict = Field(
        description="reject: the Owner rejects the Variant, with the note saying why; the verdict stays when the Variant is "
                    "deleted. note: a note on the Variant with no verdict (not the hand-over `note` of a Stage); the Variant "
                    "still waits in `queue`.")
    note: str = Field(description="Why, in words (at most 2000 characters).")


class VerdictData(BaseModel):
    asset: str
    variant: str
    verdict: review.Verdict
    id: str = Field(description="The line's ID (a ULID), in `verdicts.jsonl` of the Asset's folder.")
    note: str

    def text(self) -> str:
        return f"{self.asset}: {'rejected' if self.verdict == 'reject' else 'noted'} Variant {self.variant}: {self.note}"


@command(
    "verdict",
    summary="Record the Owner's verdict on a Variant (owner-only, never an MCP tool: the UI's session token, or an interactive "
            "terminal): `reject` with a note, or `note` alone, which leaves the Variant unreviewed. Appends to the Asset's "
            "verdicts.jsonl; the verdict survives deleting the Variant. `pick` is the other verdict.",
    input=VerdictInput,
    output=VerdictData,
    kind="owner-only",
    mcp="owner-only",
    cli=CliMeta(positional=("asset", "variant", "verdict")),
    locks=LockNeeds(asset=_asset_lock),
)
def verdict(arguments: VerdictInput, context: Context) -> Outcome[VerdictData]:
    project = find_project(context.cwd)
    asset = load_asset(project, arguments.asset)
    line = review.add_verdict(project, asset, arguments.variant, arguments.scope(), arguments.verdict, arguments.note)
    return Outcome(VerdictData(asset=asset.id, variant=line.variant, verdict=line.verdict, id=line.id, note=line.note))


# attach


class AttachInput(_VariantInput):
    findings: Path = Field(description="A JSON file: a list of findings (Kiripix's shape: code, severity, message, position "
                                       "with x, y, width and height, and exactly one of fix and owner_action), or an object "
                                       "with a `findings` list. The newest attach's findings are the ones `show` lists.")
    image: list[Path] = Field([], description="Images to keep with the Variant, such as a contact sheet (PNG or JPEG, stored "
                                              "as PNG). Repeat for several. Over REST, one `image` part per image.")


class AttachData(BaseModel):
    asset: str
    variant: str
    id: str = Field(description="The line's ID (a ULID), in `attachments.jsonl` of the Asset's folder.")
    findings: list[Finding]
    images: list[str] = Field(description="The stored images, relative to the Project: served at /files/<path>.")

    def text(self) -> str:
        return (f"{self.asset}: attached {len(self.findings)} finding(s) and {len(self.images)} image(s) to Variant "
                f"{self.variant}")


@command(
    "attach",
    summary="Attach findings (a findings.json) and images to a Variant, so `show` and the review screen list them. Refused "
            "for a Variant the Asset doesn't have (`variant.unknown`). Appends to the Asset's attachments.jsonl.",
    input=AttachInput,
    output=AttachData,
    kind="writing",
    mcp="exposed",
    cli=CliMeta(positional=("asset", "variant", "findings")),
    locks=LockNeeds(asset=_asset_lock),
    files=("findings", "image"),
)
def attach(arguments: AttachInput, context: Context) -> Outcome[AttachData]:
    project = find_project(context.cwd)
    asset = load_asset(project, arguments.asset)
    scope = arguments.scope()
    file = arguments.findings if arguments.findings.is_absolute() else context.cwd / arguments.findings
    shown = str(arguments.findings)
    try:
        document = json.loads(file.read_bytes().decode("utf-8"))
    except FileNotFoundError:
        raise fail("attach.findings_not_found", f"no findings file at {shown}", fix="kiripix attach --help") from None
    except (ValueError, OSError) as error:
        raise fail("attach.findings_invalid", f"{shown} isn't readable JSON: {error}", fix="kiripix attach --help") from None
    findings = review.parse_findings(document, shown)
    images = review.load_images([p if p.is_absolute() else context.cwd / p for p in arguments.image],
                                [str(p) for p in arguments.image])
    line, stored = review.add_attachment(project, asset, arguments.variant, scope, findings, images)
    return Outcome(AttachData(asset=asset.id, variant=line.variant, id=line.id, findings=line.findings, images=stored))
