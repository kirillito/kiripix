---
status: done
milestone: M7
agent: ui-engineer
type: ticket
depends_on: [0420-m7-variant-verdicts-attach-and-queue-stop.md]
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

The UI only. The Commands it uses come from [0420](0420-m7-variant-verdicts-attach-and-queue-stop.md): `verdict`,
`attach`, the `variant` stop in `queue`, and what `show --json` returns. Split on 2026-12-12 at the Owner's request.

1. **Pending calls in the UI:** each pending `gen` call (`approve --list`) with its prompt, reference thumbnails, canvas
   size, estimate and what is left of the month's budget. Approve and Reject buttons go through the UI's session token,
   like the other owner-only Commands.
2. **Variant review:** the newest Variant of an Asset (or of a piece, Look or State) beside an earlier one. The earlier
   one is any Variant still on disk, or, for an `extend` piece, the pick of the piece it joins. The screen has:
   - a flip between the two on one key, and a wipe slider;
   - the call's layout reference overlaid at a set opacity;
   - a game-size view (box-shrunk by the Asset's fit k, ×4 nearest) beside full size;
   - zoom and pan locked between the two images.
3. **Attached findings:** the screen lists a Variant's attached findings, draws their boxes (`position` x, y, w, h) over
   the image and shows the attached images.
4. **The verdict:** Pick (`pick`), Reject with a note (`verdict … reject`), Note only (`verdict … note`). Keys follow the
   queue's flow: next/previous, P pick, R reject, N note, F flip.
5. **Queue mode:** the `variant` stop opens this screen.

## Acceptance criteria

- [x] Owner-only: Approve, Pick and Reject from the UI work with the session token.
- [x] e2e (Playwright): a pending call shows its prompt, references and estimate; flip, wipe and the game-size view
      work on two Variants; attached findings draw their boxes; a `variant` stop in queue mode opens the screen.

## Result

Built in `web/src/variantReview.tsx` (the review screen and the pending-calls panel), wired in `App.tsx`; e2e in `web/e2e/variant-review.spec.ts`.
Departures from the ticket text and what the UI does where the Commands leave a choice:

- **A verdict is a `verdict` line, not a Decision** (0420 D1): R is `verdict ... reject --note`, N is `verdict ... note --note`; both need a note,
  typed in a field that opens on the key. Both and `pick` go with the session token.
- **Where it opens:** a `variant` stop of queue mode (arrows go to the previous or next stop; on a Variant stop N and P are the note and the
  pick, not next and previous), and a "Review the Variants" button on the Source screen (arrows step through the Source's Variants).
- **The earlier Variant** defaults to the pick of the place. For an extend piece, `show` doesn't say which joined piece a candidate joins, so it
  is the latest joined piece (`extend/pieces/`), else the one before; the Owner can choose any other Variant in the "against" list. P on a
  piece is `extend add` with the piece's PNG sent as the file part (no `pick` exists for a piece); it is not covered by an e2e test.
- **The fit scale** for the game-size view is the `scale_x` of the `fit` Stage's `grid.json` (1 where there is no fit yet).
- **Box-shrink** is computed in the browser (average of the covered pixels, weighted by alpha), then drawn at 4x; the panes share one whole zoom
  and pan (Z, Space and drag, the pan kept in image pixels so the game-size view shows the same part).
- **A call's reference image** outside the Project can't be served by the file route: its thumbnail and the overlay say so or stay out.
- **Loop frame edits** have no Variant list in `show`, so a `variant` stop with a Loop scope shows "No Variant to review here" (0420 doesn't
  make Loop frames stops).
- **Pending calls** show in a "Calls" button in the header, only while `approve --list` has any, and in a panel in place of the main area.
