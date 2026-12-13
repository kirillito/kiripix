---
status: todo
milestone: M7
agent: ui-engineer
type: ticket
---

# M7: a review screen for new Variants: side by side, at game size, with the Owner's verdict recorded

Filed at the Owner's request on 2026-12-12, from the game's room work.

## Why

Today the Owner reviews a generated room piece as a PNG opened in an editor, compares tries by switching files, and
gives the verdict in chat; the agent then copies the reason into the room's brief by hand. A pending paid call is
approved at a terminal (`kiripix approve <id>`) without its prompt and references in view. One room piece took eight
tries on 2026-12-11, and each was reviewed this way. The review queue (`queue`) covers Stages and findings, but not a
new Variant waiting for a verdict.

## What to build

1. **Pending calls in the UI:** each pending `gen` call with its prompt, reference thumbnails, canvas size, estimate
   and what is left of the month's budget. Approve and Reject buttons go through the UI's session token, like the other
   owner-only Commands.
2. **Variant review:** the newest Variant of an Asset (or of a piece, Look or State) beside an earlier one. The earlier
   one is any Variant still on disk, or, for an `extend` piece, the pick of the piece it joins. The screen has:
   - a flip between the two on one key, and a wipe slider;
   - the call's layout reference overlaid at a set opacity;
   - a game-size view (box-shrunk by the Asset's fit k, ×4 nearest) beside full size;
   - zoom and pan locked between the two images.
3. **Findings from outside tools:** a new writing Command,
   `kiripix attach <asset> <variant> <findings.json> [--image <png>...]`, stores findings (Kiripix's Finding shape) and
   images, such as a contact sheet, with a Variant. The screen lists them, draws their boxes (`position` x, y, w, h) over
   the image and shows the images. `queue` marks Variants with error findings.
4. **The verdict:**
   - **Pick:** the existing `pick` Decision.
   - **Reject with a note:** a new Decision, recorded append-only with its note; the Variant can be deleted afterwards.
   - **Note only:** a note without a verdict.

   `show <asset> --json` and `queue` list verdicts and notes, so an agent reads them instead of asking. Keys follow the
   queue's flow: next/previous, P pick, R reject, N note, F flip.
5. **A queue stop:** a new Variant without a verdict is a stop (`type: "variant"`) in `queue`, and so in the UI's queue
   mode.

## Acceptance criteria

- [ ] CLI seam: `attach` stores findings and images with a Variant and refuses an unknown Variant; a reject with a note
      shows in `show --json`; an unreviewed Variant is a `queue` stop and leaves it on Pick or Reject.
- [ ] Owner-only: Approve, Pick and Reject from the UI work with the session token and are refused over REST without
      it (`owner.required`).
- [ ] e2e (Playwright): a pending call shows its prompt, references and estimate; flip, wipe and the game-size view
      work on two Variants; attached findings draw their boxes.
- [ ] A format change to the Decisions bumps `schema_version` with its migration; each new Command has its sample in
      `tests/cli/test_contract.py`.
