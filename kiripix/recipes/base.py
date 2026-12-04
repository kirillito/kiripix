"""How a Kind and its Recipe are declared: Stages with inputs, parameters, Decisions, Checks and a run function."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Generic, Literal, TypeVar

from kiripix.ops.lazy import lazy_module
if TYPE_CHECKING:
    import numpy as np
else:
    np = lazy_module("numpy")
from pydantic import BaseModel, ConfigDict, Field
from pydantic.json_schema import SkipJsonSchema

from kiripix.checks import Finding
from kiripix.ops import DARK_SHARE, SEPARATION

Scalar = str | int | float | bool
ParamType = Literal["int", "float", "bool", "str", "choice"]


class ParamSpec(BaseModel):
    """A parameter of a Kind or a Stage, with its type, default and range."""

    model_config = ConfigDict(extra="forbid")

    name: str
    type: ParamType
    description: str
    default: Scalar | None = None
    required: bool = False
    minimum: float | None = None
    maximum: float | None = None
    choices: list[str] | None = None
    # False: an Asset made from a base (ADR 0012) never takes this parameter's value from its base, because the value
    # describes the Asset's own files (a Model's `facing`) or is worked out another way (render's `height` is scaled).
    from_base: bool = True

    def problem(self, value: object) -> str | None:
        """Why `value` isn't valid for this parameter, or None."""
        expected: dict[str, tuple[type, ...]] = {
            "int": (int,),
            "float": (int, float),
            "bool": (bool,),
            "str": (str,),
            "choice": (str,),
        }
        if isinstance(value, bool) and self.type != "bool" or not isinstance(value, expected[self.type]):
            return f"expected {self.type}, got {value!r}"
        if self.choices is not None and value not in self.choices:
            return f"expected one of {', '.join(self.choices)}, got {value!r}"
        if isinstance(value, int | float) and not isinstance(value, bool):
            if self.minimum is not None and value < self.minimum:
                return f"must be at least {self.minimum:g}, got {value}"
            if self.maximum is not None and value > self.maximum:
                return f"must be at most {self.maximum:g}, got {value}"
        return None


class DecisionSpec(BaseModel):
    """A kind of Decision a Stage accepts, with the JSON Schema of one entry.

    An `on_image` Decision (a click) is made on the Stage's input image: core records that image's hash with it, and
    replaying it onto a changed image puts the Stage in needs-review.
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    description: str
    entry_schema: dict[str, Any]
    on_image: bool = False
    # What a JSON Schema can't say (one field against another): why this entry is refused, or None. Never described.
    problem: SkipJsonSchema[Callable[[dict[str, Any]], str | None] | None] = Field(default=None, exclude=True)


class CheckSpec(BaseModel):
    """A Check a Stage runs, by the finding code it reports."""

    model_config = ConfigDict(extra="forbid")

    code: str
    description: str


class SortPosition(BaseModel):
    """A foreground Layer's sort position (spec §9; D3 in ticket 0037): the one number the walk test and the Exporter read,
    never work out again. The Body sorts below the Layer while its y is under `y`."""

    model_config = ConfigDict(extra="forbid")

    layer: str
    above: bool  # always above the Body; `marker` and `y` are then None
    marker: str | None  # the ID of the y-sort line that sorts the Layer
    y: int | None  # the line's mean y, rounded half up; None while the Layer has neither line nor flag
    slope: int  # how far the line's ends differ in y, in px


BASE_PARAM = "base"  # the Asset parameter that names the Asset's base, for a Kind that takes one (ADR 0012)


class BaseInputs(BaseModel):
    """What a Stage reads of the Asset's base (ADR 0012), when the Asset has one. All of it is part of the Stage's input
    hash, so a change on the base makes the Stage stale.

    `files` are globs relative to the base's folder. `decisions` names Stages whose current Decisions the base has: a
    Stage that names itself is handed the base's Decisions first, then its own. `built` names Stages of the base whose
    built output the Stage reads; each counts by its input hash and must be done, or the Stage is needs-input with the
    command that builds it.
    """

    model_config = ConfigDict(extra="forbid")

    files: list[str] = []
    decisions: list[str] = []
    built: list[str] = []


BODY_PARAM = "body"  # the Asset parameter that names a Wearable's body (ticket 0290)


class BodyInputs(BaseModel):
    """What a Stage reads of the Asset's body (ticket 0290), for a Kind that takes one (a Wearable). `built` names, by the
    body's Kind, the Stages of the body whose input hashes are part of this Stage's input hash: a change to any of them makes
    the Stage stale, and `status` names the body. A body of a Kind not listed counts for nothing."""

    model_config = ConfigDict(extra="forbid")

    built: dict[str, list[str]] = {}
    # The Stage reads the body's built files (ticket 0291): until each of these Stages of the body is done, it is
    # needs-input with the command that builds it. Without it the Stage only follows the body's hashes.
    wait: bool = False


class ChosenInputs(BaseModel):
    """What a Stage reads of the Assets that a parameter of its own lists (ticket 0356, ADR 0015: an NPC's Wearables).
    `param` is the Stage parameter holding their IDs, comma-separated (an entry may carry `@<number>` after the ID; the
    number is not part of the ID). `built` names the Stages of each one whose input hash is part of this Stage's input hash;
    each must be done, or the Stage is needs-input with the command that builds it. An Asset that isn't there, or whose Kind has
    none of the Stages, counts for nothing: the Stage's own `needs_input` says what is wrong with the list."""

    model_config = ConfigDict(extra="forbid")

    param: str
    built: list[str] = []


def chosen_ids(text: object) -> list[str]:
    """The Asset IDs in a `ChosenInputs.param` value: comma-separated, each without its `@<number>` suffix, blanks dropped."""
    if not isinstance(text, str):
        return []
    return [item.split("@", 1)[0].strip() for item in text.split(",") if item.strip()]


@dataclass(frozen=True)
class ChosenView:
    """One Asset a Stage's `StageInputs.chosen` lists, as it is now: its Kind, its `body` parameter (a Wearable's body) and the
    output folders of the Stages named, for those its Kind has. READ-ONLY."""

    asset_id: str
    kind: str
    body: str | None
    built: dict[str, Path] = field(default_factory=dict)


@dataclass(frozen=True)
class BodyView:
    """What a Stage is handed of a Wearable's body (ticket 0291), for a Stage whose `StageInputs.body` has `built`. READ-ONLY:
    a Stage never writes into the body's folder. `built` holds the output folders of the body's Stages named for its Kind;
    `files` the body's source files that those Stages read (its clip sources, and its base's under the same names), by their
    path relative to the body's folder."""

    asset_id: str
    asset_dir: Path
    kind: str
    built: dict[str, Path] = field(default_factory=dict)
    files: dict[str, Path] = field(default_factory=dict)


class StageInputs(BaseModel):
    """What a Stage's input hash covers.

    `files` are globs relative to the Asset folder; `upstream` names earlier Stages; `settings` names project settings
    by dotted path into `kiripix.toml` (`body`, `project.tile`), where `palette` means the palette file's contents, or a
    computed setting (`computed_setting`). `given` names settings the Stage is given but that don't count as inputs, such
    as where a tool is installed: moving it must not make anything stale. Both reach the Stage in `StageRun.settings`.
    `base` is what the Stage reads of the Asset's base (`BaseInputs`); a Stage without it reads nothing of a base. `body` is
    the same for a Wearable's body (`BodyInputs`).
    """

    model_config = ConfigDict(extra="forbid")

    files: list[str] = []
    upstream: list[str] = []
    settings: list[str] = []
    given: list[str] = []
    base: BaseInputs | None = None
    body: BodyInputs | None = None
    chosen: ChosenInputs | None = None


COMPUTED_SETTINGS: dict[str, Callable[[], Any]] = {}


def computed_setting(name: str, value: Callable[[], Any]) -> None:
    """Declare a setting that isn't in `kiripix.toml` but is worked out when asked, such as the version of a tool a Stage
    runs (ADR 0010). A Stage lists it in `StageInputs.settings`, so a change makes the Stage stale."""
    COMPUTED_SETTINGS[name] = value


class StageFailure(Exception):
    """Raised by a Stage's run function when it can't produce its output. The finding is `stage.failed`, with a `fix` that
    runs the Stage again, unless the failure gives its own `code` or an `owner_action`: something only the Owner can do,
    such as installing Blender, and no agent can fix by running the Stage again. A `fix` is a command that does."""

    def __init__(self, message: str, *, code: str | None = None, owner_action: str | None = None,
                 fix: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.owner_action = owner_action
        self.fix = fix


ProgressCallback = Callable[[int, int, str], None]


@dataclass(frozen=True)
class CurrentDecision:
    """One of a Stage's current Decisions: the journal replayed. `image_hash` is the hash of the image a click or
    Override was made on, when the entry recorded one."""

    id: str
    name: str
    data: dict[str, Any]
    image_hash: str | None = None


@dataclass(frozen=True)
class RunnerCall:
    """One Runner call a Stage's current Decisions need, pinned by core (ADR 0002). `image` is the input image's file,
    `params` are handed to the Runner, and `decisions` are what the Owner decided, as they were recorded: the same
    `decisions` under another key mean the call's input changed. Everything here is part of the key."""

    runner: str
    image: Path
    params: dict[str, Any]
    decisions: list[dict[str, Any]]


def _no_pinned_results(call: RunnerCall) -> Path:
    raise StageFailure(f"this Stage has no pinned result for {call.runner}")


_Value = TypeVar("_Value")


class LazyMap(Mapping[str, _Value], Generic[_Value]):
    """A read-only map whose values are loaded on first read, one key at a time: a Stage pays for (and sees the errors of)
    only the upstream Decisions or parameters it reads."""

    def __init__(self, keys: list[str], load: Callable[[str], _Value]) -> None:
        self._keys = list(keys)
        self._load = load
        self._loaded: dict[str, _Value] = {}

    def __getitem__(self, key: str) -> _Value:
        if key not in self._keys:
            raise KeyError(key)
        if key not in self._loaded:
            self._loaded[key] = self._load(key)
        return self._loaded[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._keys)

    def __len__(self) -> int:
        return len(self._keys)


ParamSource = Literal["asset", "base", "default"]  # who set a parameter's value: the Asset's own `asset.toml`, its base's, or nobody


@dataclass(frozen=True)
class BaseView:
    """What a Stage is handed of the Asset's base (ADR 0012): what its `StageInputs.base` declares, and nothing else.
    READ-ONLY: a Stage never writes into the base's folder. Everything here is part of the Stage's input hash.

    `files` are the base's files the globs found, by their path relative to the base's folder. `decisions` are the current
    Decisions of the base's Stages named. `built` are the output folders of the base's Stages named, each complete and
    current when the Stage runs. `params` are the base's own values of this Stage's parameters that are never taken over
    from a base (`ParamSpec.from_base` false), such as render's `height`; the others reach the Stage in `StageRun.params`."""

    asset_id: str
    asset_dir: Path
    files: dict[str, Path] = field(default_factory=dict)
    decisions: Mapping[str, tuple[CurrentDecision, ...]] = field(default_factory=dict)
    built: dict[str, Path] = field(default_factory=dict)
    params: dict[str, Scalar] = field(default_factory=dict)


@dataclass(frozen=True)
class StageRun:
    """What core hands a Stage's run function. Outputs go into `output_dir`, which core moves into place."""

    asset_id: str
    asset_dir: Path
    output_dir: Path
    files: dict[str, Path]
    upstream: dict[str, Path]
    params: dict[str, Scalar]
    settings: dict[str, Any]
    progress: ProgressCallback
    decisions: tuple[CurrentDecision, ...] = ()
    asset_params: dict[str, Scalar] = field(default_factory=dict)
    # The Asset's Kind, such as room: for a Stage shared between Kinds that words a finding by Kind.
    kind: str = ""
    # The current Decisions of each upstream Stage, by name, for a Stage that must know what an earlier Stage was told
    # (the `looks` Stage reads which Source the room picked). Read-only; it is already part of the upstream's input hash.
    upstream_decisions: Mapping[str, tuple[CurrentDecision, ...]] = field(default_factory=dict)
    # The parameters of each upstream Stage, by name: the `looks` Stage maps an edit with the `palette` Stage's own
    # parameters. Read-only; they are already part of the upstream's input hash.
    upstream_params: Mapping[str, dict[str, Scalar]] = field(default_factory=dict)
    # Raises if the Command was cancelled. Call it between chunks of work (tiles, frames, batches); `progress` calls it
    # too. A Stage never catches what it raises.
    check_cancel: Callable[[], None] = lambda: None
    # The run was asked for `--cpu`: it holds no GPU lock, so a Stage that can use the GPU (Blender) must stay off it.
    cpu: bool = False
    # The file of a call's pinned result, which core has made sure exists before the Stage runs. A Stage never calls a
    # Runner itself: it reads what was pinned.
    pinned: Callable[[RunnerCall], Path] = _no_pinned_results
    # The Stage's own last complete output folder (it holds its stamp), or None on a first build or when that folder is
    # missing or half-made. READ-ONLY: copy from it into `output_dir`, never write to it. It is set whether or not the
    # stamp's input hash still matches, so a Stage that reuses old output must check its own finer-grained keys. It is
    # not an input: it never enters a hash, and a Stage that ignores it behaves as before.
    previous: Path | None = None
    # The run was asked for `--force`: "don't trust the cache". A Stage that reuses its `previous` output must build everything.
    forced: bool = False
    # A Stage appends a short sentence about what it did (what it reused); core gives them as the run's message when it is done.
    notes: list[str] = field(default_factory=list)
    # What the Stage's `StageInputs.base` declares of the Asset's base (ADR 0012); None for an Asset without a base and for
    # a Stage that declares nothing.
    base: BaseView | None = None
    # What the Stage's `StageInputs.body` declares of a Wearable's body (ticket 0291); None for any other Asset.
    body: BodyView | None = None
    # The Assets the Stage's `StageInputs.chosen` parameter lists, by ID, for those that exist (ticket 0356).
    chosen: dict[str, ChosenView] = field(default_factory=dict)
    # The Wearables worn on this Asset (ticket 0294), for a Stage with `StageSpec.worn_stage`: each Wearable's ID and the output
    # folder of its Stage of that name, for those that are built, in ID order. READ-ONLY. Empty for any other Stage.
    wearing: dict[str, Path] = field(default_factory=dict)
    # Each of those Wearables' default stacking `order` (its `sheet` parameter, ticket 0293), by ID.
    wearing_order: dict[str, int] = field(default_factory=dict)
    # Who set each of `params`: "asset" (the Asset's own `asset.toml`), "base" (its base's) or "default". A Stage that has
    # a better value than a default (one a Model's generator worked out) uses it unless the Asset set the parameter itself.
    param_sources: Mapping[str, ParamSource] = field(default_factory=dict)
    # The files and folders the Stage's `project_files` names, by the path it gave (relative to the Project's root), each
    # with its absolute path. They are the only files of the Project outside the Asset that the Stage may read.
    project_files: dict[str, Path] = field(default_factory=dict)
    # The parts of a Stage with `StageSpec.parts` that this run builds; the others are already in `output_dir`, copied from
    # `previous`. None builds every part (a first build, `--force`, or a Stage without parts).
    build_parts: frozenset[str] | None = None


def param_or_generated(run: StageRun, name: str, generated: Mapping[str, Scalar]) -> Scalar | None:
    """A parameter's value for a Stage whose upstream may give a better one than a default (`StageSpec.generated_params`):
    the Asset's own value when it set one, then the generated one, then the base's, then the declared default."""
    if name in generated and run.param_sources.get(name) != "asset":
        return generated[name]
    return run.params.get(name)


StageFunction = Callable[[StageRun], None]
RunnerCallsFunction = Callable[[StageRun], "list[RunnerCall]"]


@dataclass(frozen=True)
class NeedsInput:
    """Why a Stage can't run until the Owner acts, and what `next` offers: a `command`, or else an `owner_action`."""

    reason: str
    command: str | None = None
    owner_action: str | None = None
    code: str | None = None  # the finding code `run` gives it, instead of `stage.needs_input` (`prop.state_unpicked`)
    data: dict[str, Any] | None = None  # the finding's `data` (`portrait.emotion_unpicked` names its `emotion`)


NeedsInputFunction = Callable[[StageRun], NeedsInput | None]
CheckFunction = Callable[[StageRun], list[Finding]]
ClickPoint = tuple[int, int, bool]  # x and y in target pixels, and whether the click is a positive one
BoxCorners = tuple[int, int, int, int]  # x0, y0, x1, y1 in target pixels: the pixels from (x0, y0) to (x1, y1), both included


@dataclass(frozen=True)
class SegmentHooks:
    """What the `segment-preview` Probe needs from a Stage that segments. `call` is the Runner call for clicks in target
    pixels: None until what it needs upstream is built, and StageFailure for a point off the image. `box_call` is the same
    for a box (ticket 0079). `to_target` maps the Runner's result back to the target grid. A preview is never recorded or
    pinned."""

    call: Callable[[StageRun, list[ClickPoint]], RunnerCall | None]
    to_target: Callable[[StageRun, np.ndarray], np.ndarray]
    box_call: Callable[[StageRun, BoxCorners], RunnerCall | None] | None = None


@dataclass(frozen=True)
class LayerStatsHooks:
    """What the `layer-stats` Probe needs from a Stage that lifts Layers, read from its output as built (including one
    awaiting review). `read` gives the Layers in order, each as (ID, PNG file), and the IDs removed; it is called with the
    Stage's output folder and the Asset ID, and an empty folder gives none. `sort_stage` is the Stage whose Decisions say
    how each Layer sorts, and `sort` is its `StageSpec.sort` with the built Layers and the removed ones. `ysort` is a
    suggested y-sort line as the `data` of a Decision of that Stage, from the Layer's ID, its left and right columns and
    its lowest row. `polygon`, for the `polygon-preview` Probe, is the pixels a `polygon` Decision's `data` picks on the
    Stage's input image (RGBA). A Probe records nothing."""

    read: Callable[[Path, str], tuple[list[tuple[str, Path]], list[str]]]
    sort_stage: str
    sort: Callable[[tuple[CurrentDecision, ...], list[str], list[str]], list[SortPosition]]
    ysort: Callable[[str, int, int, int], dict[str, Any]]
    polygon: Callable[[np.ndarray, dict[str, Any]], np.ndarray] | None = None


@dataclass(frozen=True)
class ReachHooks:
    """What the `reach` Probe needs from a Stage that floods the Body over the Masks (ticket 0078). The Probe answers with
    what the Stage reports, from the Masks as built (one awaiting review too) and the Markers a Stage's current Decisions
    place now. `unsupported` says why the Stage can't answer for this Asset, or None. `targets` are the Markers it floods
    from, given `marker_stage`'s Decisions. `report` is the Stage's own computation, handed the Stage's run (whose
    `upstream` holds `masks_stage`) and those targets; the Stage and the Probe share it. A Probe records nothing."""

    marker_stage: str
    masks_stage: str
    unsupported: Callable[[StageRun], str | None]
    targets: Callable[[tuple[CurrentDecision, ...]], list[dict[str, Any]]]
    report: Callable[[StageRun, list[dict[str, Any]]], dict[str, Any]]


@dataclass(frozen=True)
class PartHooks:
    """A Stage whose output is made of parts that are built from their own inputs (a Prop's states, ticket 0288). The
    Stage's input hash stays one, but core also keeps a hash per part in the stamp, so a run builds only the parts whose
    inputs changed and copies the others from the Stage's previous output, inside the one folder it swaps into place.

    `inputs` gives each part's own inputs as JSON-able values, content hashes of what it reads (its Decisions, its files,
    its upstream's part of the output), the default part first; core adds what every part shares (parameters, settings,
    the version). It must name everything a part is built from, or a stale part is copied. `copy` copies one part from
    the previous output folder into the new one, and says whether it could (else the part is built). `default_feeds_all`: the other parts are built from the default part
    too (one scale for every state), so a change to it is a change to all of them, as `status` says."""

    inputs: Callable[[StageRun], dict[str, Any]]
    copy: Callable[[Path, Path, str], bool]
    default_feeds_all: bool = False


@dataclass(frozen=True)
class StageSpec:
    """One Stage of a Recipe.

    A Stage without a run function is declared but not built yet; it reports needs-input with `available_from`.
    `image` names the file in its output that is its image: what the next Stage's clicks are made on, and what an
    Override paints over. `needs_input` says, from the Stage's inputs alone, why it can't run yet. `check` runs the
    Stage's Checks on its output (`output_dir` is the built output). `runner_calls` lists the Runner calls its current
    Decisions need, from what is built upstream; only `run --rerun` makes one that isn't pinned yet, and takes the GPU lock
    for it. `gpu` holds that lock through the run function, for one that loads a Runner itself; one that only reads pinned
    results must leave it off, or each rebuild makes a warm Runner unload.
    """

    name: str
    description: str
    # Part of the input hash: a change to what the Stage writes bumps it, and the Stage is stale on every Asset (ticket 0278).
    version: int = 1
    inputs: StageInputs = field(default_factory=StageInputs)
    params: tuple[ParamSpec, ...] = ()
    decisions: tuple[DecisionSpec, ...] = ()
    checks: tuple[CheckSpec, ...] = ()
    owner_input: str | None = None
    gpu: bool = False
    output_root: Literal["work", "out"] = "work"
    run: StageFunction | None = None
    available_from: str | None = None
    image: str | None = None
    needs_input: NeedsInputFunction | None = None
    check: CheckFunction | None = None
    # The name of a Wearable's Stage: this Stage's `check` is handed the built output of that Stage of each Wearable whose body
    # is this Asset (`StageRun.wearing`), so a Check of the body can look across its Wearables (ticket 0294).
    worn_stage: str | None = None
    # On a Wearable's Stage: its default stacking order over the body, from the Stage's parameters, so core names no Stage
    # or parameter (`AssetGraph.worn_order`).
    worn_order: Callable[[dict[str, Scalar]], int] | None = None
    # Runs after core paints the Stage's Overrides over its image and before its Checks, on the same output folder
    # (`output_dir`), so it sees the image as painted and its Checks see what it wrote. The image's unpainted hash and
    # the Stage's input hash don't depend on it. A Stage without it behaves as before.
    after_overrides: StageFunction | None = None
    # A built, current Stage whose Decisions were made on inputs that have since moved without making it stale (a kit
    # painted on another palette, ticket 0194) lists them here: each current Decision with the data that re-records it
    # against what is now. Any makes the Stage needs-review with `review_reason`; `accept` appends the re-recordings.
    review: Callable[[StageRun], list[tuple[CurrentDecision, dict[str, Any]]]] | None = None
    review_reason: str | None = None
    runner_calls: RunnerCallsFunction | None = None
    segment: SegmentHooks | None = None
    layer_stats: LayerStatsHooks | None = None
    reach: ReachHooks | None = None
    markers: Callable[[tuple[CurrentDecision, ...]], list[dict[str, Any]]] | None = None  # for `show`, before any build
    # Each Layer's sort position, from the Decisions alone, for `show` (the Exporter and the walk test read the built file).
    sort: Callable[[tuple[CurrentDecision, ...]], list[SortPosition]] | None = None
    # The Decisions the Stage's own functions see (`StageRun.decisions`), from the replayed journal: a Stage whose
    # Decisions edit its earlier ones (a Loop's `rename` and `remove`, ticket 0207) applies them here. The input hash and
    # `show` keep the journal as recorded.
    decisions_view: Callable[[tuple[CurrentDecision, ...]], tuple[CurrentDecision, ...]] | None = None
    # The Project's own files that build this Asset in this Stage (a generator's script and its library, ticket 0224), as
    # paths relative to the Project's root, from the Stage's other inputs; none for an Asset that has none. Core adds each
    # file's content (every file under a folder) to the input hash and hands the Stage their place in
    # `StageRun.project_files`. It is called with a run whose `project_files` is still empty.
    project_files: Callable[[StageRun], list[str]] | None = None
    # What this Stage's `check` reads outside its own output folder, the Asset's own folder, its upstream outputs, its related
    # Assets' folders (base, body, Wearables), `kiripix.toml` and the palette: Project files, as paths relative to the Project's
    # root (a folder stands for every file under it), from the run as `project_files` is. Core keeps a Stage's Check findings until
    # something the Check reads changes (ticket 0367) and adds each file's content to that key. A Check that reads anything else
    # (another Asset, a file of the Project's) must name it here, or `check_cache=False` leaves the Stage out of the cache.
    check_reads: Callable[[StageRun], list[str]] | None = None
    # False leaves this Stage's findings out of the cache: its Check runs on every call.
    check_cache: bool = True
    # The parameter values that what is built upstream gives this Stage (a generated Model's eye materials), by name; none
    # before it is built. The Stage uses one unless the Asset set that parameter itself (`StageRun.param_sources`), and
    # `show` reports it the same way.
    generated_params: Callable[[StageRun], dict[str, Scalar]] | None = None
    # The Stage's parts, each built from its own inputs (`PartHooks`); none for a Stage that is built whole.
    parts: PartHooks | None = None
    # `preview --stage` draws this Stage's figure instead of reading an image from its output (an NPC's `choose`, ticket 0356):
    # core stacks and swaps the Stage's output as `cast-sheet` does.
    preview_figure: bool = False


@dataclass(frozen=True)
class KindSpec:
    """A Kind and its Recipe: the ordered Stages, plus the Asset-level parameters given to `new`."""

    name: str
    description: str
    stages: tuple[StageSpec, ...]
    params: tuple[ParamSpec, ...] = ()
    takes_sheets: bool = False  # imports 2D frame sheets (`import --role sheet`, `src/sheets/`) instead of Variants
    # An Asset of this Kind can be made from a base (ADR 0012): its `base` parameter names another Asset of the Kind, whose
    # parameters it falls back to and of which its Stages read what their `StageInputs.base` declares.
    takes_base: bool = False
    # The Kind of the base, when it isn't this Kind's own (an `npc`'s base is a character), and the finding code that refuses a
    # base that can't be one (`npc.base_unknown`); `asset.base_invalid` when unset.
    base_kind: str | None = None
    base_refusal: str = "asset.base_invalid"
    # An Asset of this Kind names its body in the `body` parameter (ticket 0290): an Asset of one of these Kinds, never of
    # this Kind. Its Stages' `StageInputs.body` say what they read of it. Empty: the Kind has no body.
    takes_body: tuple[str, ...] = ()

    def stage(self, name: str) -> StageSpec | None:
        return next((s for s in self.stages if s.name == name), None)


def chain(*stages: StageSpec) -> tuple[StageSpec, ...]:
    """Make each Stage's upstream the Stage before it, unless it declares its own."""
    result: list[StageSpec] = []
    for stage in stages:
        if result and not stage.inputs.upstream:
            inputs = stage.inputs.model_copy(update={"upstream": [result[-1].name]})
            stage = replace(stage, inputs=inputs)
        result.append(stage)
    return tuple(result)


def point_decision(name: str, description: str, *, on_image: bool = False, **extra: dict[str, Any]) -> DecisionSpec:
    """A Decision placed at a target pixel, with any extra properties."""
    properties: dict[str, Any] = {"x": {"type": "integer", "minimum": 0}, "y": {"type": "integer", "minimum": 0}}
    properties.update(extra)
    return DecisionSpec(
        name=name,
        description=description,
        entry_schema={
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
        on_image=on_image,
    )


def box_decision(name: str, description: str, *, on_image: bool = False, **extra: dict[str, Any]) -> DecisionSpec:
    """A Decision on a box in target pixels, from (x0, y0) to (x1, y1), both pixels included, with any extra properties."""
    properties: dict[str, Any] = {corner: {"type": "integer", "minimum": 0} for corner in ("x0", "y0", "x1", "y1")}
    properties.update(extra)
    return DecisionSpec(
        name=name,
        description=description,
        entry_schema={
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
        on_image=on_image,
    )


PICK = DecisionSpec(
    name="pick",
    description="Choose one Variant as the Source.",
    entry_schema={
        "type": "object",
        "properties": {"variant": {"type": "string"}},
        "required": ["variant"],
        "additionalProperties": False,
    },
)

PLATE = DecisionSpec(
    name="plate",
    description="Take the Plate from an image of the Asset's size, stored under decisions/imports/ by its hash; "
                "`plate-import` records it.",
    entry_schema={
        "type": "object",
        "properties": {"png": {"type": "string", "pattern": "^[0-9a-f]{64}$"}},
        "required": ["png"],
        "additionalProperties": False,
    },
)

PALETTE_PARAMS = (
    ParamSpec(
        name="dither",
        type="choice",
        description="Ordered dithering before mapping.",
        default="none",
        choices=["none", "bayer2", "bayer4", "bayer8"],
    ),
    ParamSpec(name="strength", type="float", description="Dither strength.", default=1.0, minimum=0, maximum=1),
    ParamSpec(
        name="orphan_size",
        type="int",
        description="Remove pixel islands up to this size.",
        default=1,
        minimum=0,
        maximum=16,
    ),
)

FIT_PARAMS = (
    ParamSpec(
        name="mode",
        type="choice",
        description="Detect the Source's pixel grid, or downscale at one scale on both axes, cropping the rest.",
        default="grid",
        choices=["grid", "downscale"],
    ),
    ParamSpec(name="scale", type="int", description="Source pixels per target pixel; 0 detects it.", default=0, minimum=0),
    ParamSpec(name="offset_x", type="int", default=0, minimum=0,
              description="Source pixels from the left to the first cell: the grid's offset, or in downscale mode "
                          "where the crop starts."),
    ParamSpec(name="offset_y", type="int", default=0, minimum=0,
              description="Source pixels from the top to the first cell: the grid's offset, or in downscale mode "
                          "where the crop starts."),
    ParamSpec(name="dark_share", type="float", default=DARK_SHARE, minimum=0, maximum=1,
              description="In downscale mode, the share of a cell its dark pixels need to win it. Lower keeps thinner "
                          "outlines: a line 1 Source pixel wide covers 1/3 of a cell at scale 3, so 0.33 keeps it."),
    ParamSpec(name="separation", type="float", default=SEPARATION, minimum=0, maximum=1,
              description="In downscale mode, the OKLab lightness gap between a cell's dark and light pixels above which "
                          "it holds a line or an edge; under it the cell takes its mean colour. Raise it with a lower "
                          "dark_share, so soft shading isn't taken for lines."),
)
