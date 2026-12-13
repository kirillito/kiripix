---
status: done
milestone: M7
agent: core-engineer
type: ticket
depends_on: []
---

# M7: Variant verdicts, `attach` and a `variant` stop in `queue`

Split from [0419](0419-m7-variant-review-screen.md) on 2026-12-12 at the Owner's request: this is the backend part of the
Variant review screen, and 0419 keeps the UI. See 0419's "Why".

## What to build

1. **`kiripix verdict <asset> <variant> reject|note --note <text>`:** a new writing Command. `reject` records a new
   Decision, append-only, with its note; afterwards the Variant can be deleted, and the verdict stays. `note` records a
   note with no verdict. A piece, Look or State Variant is addressed the same way `pick` addresses it. Picking stays the
   existing `pick` Decision. Name chosen by the Owner: `reject` is taken, since it deletes a pending Provider call
   (`kiripix/commands/gen.py`), and `verdict` keeps reject and note in one Command.
2. **`kiripix attach <asset> <variant> <findings.json> [--image <png>...]`:** a new writing Command. It stores findings
   (Kiripix's Finding shape, `position` x, y, w, h included) and images, such as a contact sheet, with a Variant, and
   refuses an unknown Variant.
3. **Reading them:** `show <asset> --json` lists each Variant's verdicts, notes, attached findings and attached image
   paths, so an agent reads them instead of asking. The images can be fetched through the existing file route.
4. **`queue`:**
   - A new Variant without a verdict is a stop (`type: "variant"`). Pick or reject removes it; a note alone doesn't.
   - A Variant with an attached error finding is marked.
   - Order and the stop's fields are what the UI needs for next/previous (0419).
5. **Owner-only:** `verdict reject` and `pick` need the Owner, like `approve`: from the UI with the session token,
   refused over REST without it (`owner.required`). Check that `approve --list` gives the UI each pending call's prompt,
   reference paths, canvas size, estimate and the month's remaining budget. If something is missing, add it here.

## Acceptance criteria

- [x] CLI seam: `attach` stores findings and images with a Variant and refuses an unknown Variant; `verdict … reject
      --note` shows in `show --json`; an unreviewed Variant is a `queue` stop and leaves it on pick or reject, not on a
      note.
- [x] Owner-only: `pick` and `verdict reject` are refused over REST without the session token (`owner.required`).
- [x] A format change to the Decisions bumps `schema_version` with its migration; `verdict` and `attach` each have their
      sample in `tests/cli/test_contract.py`.

## Result

Deliberate departures from the ticket text (approved by the Owner):

- **D1. A Verdict is a line, not a Decision.** `verdict ... reject` appends to the Asset's `verdicts.jsonl`, not to a Stage's
  Decision journal: a journal entry would change Stage input hashes. `undo` can't reach it. The Decisions' format is
  unchanged, so there is no Decisions `schema_version` bump and no migration. The two new files start at `schema_version` 1,
  and their read/migrate hook is in `kiripix/core/settings.py` (`migrate_verdict_line`, `migrate_attachment_line`, no
  migrations yet). No Stage `version` bump.
- **D2. `pick` is owner-only over REST only.** Without the session token it is refused with `owner.required`; on the CLI
  agents keep picking.
- **D3. `verdict` is one Command and an owner-only one, never an MCP tool** (`kind="owner-only"`, `mcp="owner-only"`, as
  `approve`). That makes a `note` owner-only too: the note is the Owner's.
- **D4. "New" is a recorded time, never a file's mtime.** A Variant is unreviewed when it came in after its place's latest
  *current* pick (an undone pick counts neither as a pick nor for the cutoff; for extend pieces, the pieces joined, `undo`
  taking one back), isn't picked/joined now, and has no `reject` verdict in that place. "Came in" is the earliest `at` of the
  Variant's `imported.jsonl` line (new: `import`, `import --look/--state/--emotion/--loop --frame` and `gen` write it) or the
  `time` of its call's `history.jsonl` entry (what an extend candidate has). **A Variant with neither recorded (one imported
  before this ticket) is not new: it is no stop**, so old Projects don't fill the queue.

Built:

- `verdict <asset> <variant> reject|note --note <text>` and `attach <asset> <variant> <findings.json> [--image <png>...]`
  (`kiripix/commands/variant_review.py`; storage in `kiripix/core/variant_review.py`). Addressing takes `pick`'s `--look`,
  `--loop --frame` (frame 0 refused as `pick` refuses it), `--state`, `--emotion`, and `--piece` for an extend piece (a
  candidate `gen --side` kept, or a joined one); none is the Source.
- Storage: `verdicts.jsonl` and `attachments.jsonl` (append-only, LF, `merge=union`), each line with its place (`scope`, a
  typed `Scope`) and the Variant's name: the same image in two places is two Variants, and a verdict outlives the file.
  Attached images are PNGs in `attachments/<variant>/<hash>.png`.
- Codes: `variant.unknown`, `variant.scope_conflict`, `variant.loop_needs_frame`, `variant.frame_zero`, `verdict.note_empty`,
  `verdict.note_too_long`, `attach.findings_invalid`, `attach.findings_not_found`, `verdict.invalid`, `attachment.invalid`.
- `show --json`: each Variant has `verdicts`, `notes`, `findings` (every attach's, each `{attachment, finding}`), `images` (served
  at `/files/<path>`) and `call` (the Provider call that made it: id, Provider, prompt, `inputs` with paths and roles, so the
  layout reference can be drawn; null for an imported image). `pieces` lists the extend candidates and joined pieces;
  `removed_reviews` holds the reviews of Variants whose file is gone from the place they were made in.
- `queue`: stop `type: "variant"` with `variant`, `file`, `scope` (all null: the Source; else `look`, `state`, `emotion` or
  `piece: true`), `error_findings` (> 0 marks it), `command` and `owner_action`; `counts.variant`. Order: Asset ID, Stage, then
  Source, extend candidates, Looks, states, emotions, each in the order they came in. Not covered: a Loop's frame edits, a
  sprite's candidates, a character's Models. A piece's stop ends with `extend add`, not `pick`.
- `approve --list` already gives `prompt`, `inputs`, `size`, `estimated_usd`, `remaining_usd` and `budget_usd_month`; a test in
  `tests/cli/test_gen.py` holds it.
- GLOSSARY: Verdict and Attachment.
