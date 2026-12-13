// The Variant review screen and the pending-calls panel (ticket 0419, spec §11). Nothing here decides anything: a verdict is one `verdict`,
// `pick` or `extend add` Command, an approval one `approve` or `reject`, and what waits comes from `queue`, `show` and `approve --list`.
// The pictures are drawn at whole-number zoom with nearest-neighbour only. The game-size view is the one thing computed here: the box-shrink
// of the image by the Asset's fit scale, then x4, which is what the game's pixels will look like.

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { call, callWithFile, fileUrl, type Envelope, type PendingCall, type ReviewScope, type ShowData, type VariantEntry } from "./api";
import { outputOf, useDocument } from "./characterScreens";
import { isTyping } from "./pixelCanvas";

export type Act = (label: string, run: () => Promise<Envelope<unknown>>) => Promise<Envelope<unknown> | null>;

const ZOOMS = [1, 2, 3, 4, 6, 8, 12, 16];
const GAME_ZOOM = 4; // the game-size view: the shrunk image x4
const OVERLAY_OPACITY = 40; // percent: the layout reference's opacity when it is first shown
const FIT_STAGE = "fit";

// ---- what `show` says about a place

// The Variants of the place a scope names, in the order `show` lists them, and the one picked there.
export function placeOf(show: ShowData, scope: ReviewScope): { variants: VariantEntry[]; picked: string | null } {
  if (scope.piece) return { variants: show.pieces ?? [], picked: null };
  if (scope.look) {
    const look = show.looks?.find((item) => item.look === scope.look);
    return { variants: look?.variants ?? [], picked: look?.picked ?? null };
  }
  if (scope.state) {
    const state = show.states?.find((item) => item.state === scope.state);
    return { variants: state?.variants ?? [], picked: state?.picked ?? null };
  }
  if (scope.emotion) {
    const emotion = show.emotions?.find((item) => item.emotion === scope.emotion);
    return { variants: emotion?.variants ?? [], picked: emotion?.picked ?? null };
  }
  if (scope.loop) return { variants: [], picked: null };
  return { variants: show.variants, picked: show.picked };
}

// The addressing flags of `pick`, `verdict` and `attach`: only what the scope sets.
function scopeInput(scope: ReviewScope, withPiece: boolean): Record<string, string | number | boolean> {
  const out: Record<string, string | number | boolean> = {};
  for (const [key, value] of Object.entries(scope)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "piece" && !withPiece) continue;
    out[key] = value;
  }
  return out;
}

function placeName(scope: ReviewScope): string {
  if (scope.piece) return "extend piece";
  if (scope.look) return `Look ${scope.look}`;
  if (scope.loop) return `Loop ${scope.loop}, frame ${scope.frame}`;
  if (scope.state) return `state ${scope.state}`;
  if (scope.emotion) return `emotion ${scope.emotion}`;
  return "Source";
}

// The fit's scale (`grid.json`: a number, or "n/d" for a ratio); 1 where there is no fit yet.
function fitScale(value: unknown): number {
  const text = String(value ?? "1");
  const [top, bottom] = text.split("/");
  const k = bottom ? Number(top) / Number(bottom) : Number(top);
  return Number.isFinite(k) && k >= 1 ? k : 1;
}

// ---- pictures

function useImage(url: string | null): HTMLImageElement | null {
  const [found, setFound] = useState<{ url: string; image: HTMLImageElement } | null>(null);
  useEffect(() => {
    if (!url) return;
    let live = true;
    const image = new Image();
    image.onload = () => live && setFound({ url, image });
    image.onerror = () => live && setFound(null);
    image.src = url;
    return () => {
      live = false;
    };
  }, [url]);
  return url && found?.url === url ? found.image : null;
}

// Box-shrink: every pixel of the result is the average of the source pixels it covers (colours weighted by alpha). As a PNG data URL, so
// that it is drawn as every other picture is.
function boxShrink(image: HTMLImageElement, k: number): { url: string; width: number; height: number } | null {
  const width = image.naturalWidth;
  const height = image.naturalHeight;
  const tw = Math.max(1, Math.round(width / k));
  const th = Math.max(1, Math.round(height / k));
  const source = document.createElement("canvas");
  source.width = width;
  source.height = height;
  const context = source.getContext("2d", { willReadFrequently: true });
  if (!context) return null;
  context.imageSmoothingEnabled = false;
  context.drawImage(image, 0, 0);
  const from = context.getImageData(0, 0, width, height).data;
  const target = document.createElement("canvas");
  target.width = tw;
  target.height = th;
  const out = target.getContext("2d");
  if (!out) return null;
  const to = out.createImageData(tw, th);
  for (let ty = 0; ty < th; ty++) {
    const y0 = Math.floor((ty * height) / th);
    const y1 = Math.max(y0 + 1, Math.floor(((ty + 1) * height) / th));
    for (let tx = 0; tx < tw; tx++) {
      const x0 = Math.floor((tx * width) / tw);
      const x1 = Math.max(x0 + 1, Math.floor(((tx + 1) * width) / tw));
      let r = 0;
      let g = 0;
      let b = 0;
      let a = 0;
      let n = 0;
      for (let y = y0; y < y1; y++) {
        for (let x = x0; x < x1; x++) {
          const at = (y * width + x) * 4;
          const alpha = from[at + 3];
          r += from[at] * alpha;
          g += from[at + 1] * alpha;
          b += from[at + 2] * alpha;
          a += alpha;
          n += 1;
        }
      }
      const o = (ty * tw + tx) * 4;
      to.data[o] = a ? Math.round(r / a) : 0;
      to.data[o + 1] = a ? Math.round(g / a) : 0;
      to.data[o + 2] = a ? Math.round(b / a) : 0;
      to.data[o + 3] = Math.round(a / n);
    }
  }
  out.putImageData(to, 0, 0);
  return { url: target.toDataURL("image/png"), width: tw, height: th };
}

const PIXELATED = { imageRendering: "pixelated" as const };

interface Box {
  x: number;
  y: number;
  width: number;
  height: number;
  severity: string;
  code: string;
}

// One pane: the reviewed Variant and the one it is compared with on top of each other, cut by the wipe, with the layout reference and the
// findings' boxes over them. `scale` is whole; `pan` is where the pane's top left is, in the pane's own pixels.
function Pane(props: {
  testid: string;
  top: { url: string; width: number; height: number } | null;
  bottom: { url: string; width: number; height: number } | null;
  wipe: number;
  scale: number;
  pan: [number, number];
  overlay: string | null;
  opacity: number;
  boxes: Box[];
  onPointerDown: (event: React.PointerEvent) => void;
  onPointerMove: (event: React.PointerEvent) => void;
  onPointerUp: (event: React.PointerEvent) => void;
}) {
  const { top, bottom, scale } = props;
  const base = top ?? bottom;
  const width = base ? base.width * scale : 0;
  const height = base ? base.height * scale : 0;
  const [hidden, setHidden] = useState<string | null>(null);
  return (
    <div
      className="vr-pane"
      data-testid={props.testid}
      data-scale={scale}
      onPointerDown={props.onPointerDown}
      onPointerMove={props.onPointerMove}
      onPointerUp={props.onPointerUp}
    >
      {base && (
        <div className="vr-stack" style={{ left: -Math.round(props.pan[0]), top: -Math.round(props.pan[1]), width, height }}>
          {bottom && (
            <img src={bottom.url} alt="" draggable={false} style={{ ...PIXELATED, width: bottom.width * scale, height: bottom.height * scale }} />
          )}
          {top && (
            <img
              src={top.url}
              alt=""
              draggable={false}
              data-testid={`${props.testid}-top`}
              style={{ ...PIXELATED, width: top.width * scale, height: top.height * scale, clipPath: `inset(0 ${100 - props.wipe}% 0 0)` }}
            />
          )}
          {props.overlay && hidden !== props.overlay && (
            <img
              src={props.overlay}
              alt="Layout reference"
              draggable={false}
              data-testid={`${props.testid}-overlay`}
              onError={() => setHidden(props.overlay)}
              style={{ ...PIXELATED, width, height, opacity: props.opacity / 100 }}
            />
          )}
          {props.boxes.map((box, index) => (
            <div
              key={index}
              className="vr-box"
              data-testid={`${props.testid}-box`}
              data-severity={box.severity}
              title={box.code}
              style={{ left: box.x * scale, top: box.y * scale, width: box.width * scale, height: box.height * scale }}
            />
          ))}
        </div>
      )}
    </div>
  );
}

// ---- the review screen

export function VariantReview(props: {
  show: ShowData;
  scope: ReviewScope;
  variant: string | null; // the Variant under review (a queue stop's); null: the Owner chooses
  standalone: boolean; // not queue mode: this screen steps with the arrow keys, the queue's flow does it otherwise
  refreshes: number;
  disabled: boolean;
  act: Act;
  onClose?: () => void;
}) {
  const { show, scope } = props;
  const place = placeOf(show, scope);
  const names = place.variants.map((item) => item.name);
  const [chosen, setChosen] = useState<string | null>(props.variant);
  const [against, setAgainst] = useState<string | null>(null);
  const reviewedName = chosen && names.includes(chosen) ? chosen : (props.variant && names.includes(props.variant) ? props.variant : (names[names.length - 1] ?? null));
  const reviewed = place.variants.find((item) => item.name === reviewedName) ?? null;
  // The earlier one: any other Variant still on disk. By default the pick of the place; for an extend piece, the pick of the piece it joins
  // (the latest one joined), else the one before.
  const others = place.variants.filter((item) => item.name !== reviewedName);
  const joined = others.filter((item) => item.file.includes("/pieces/"));
  const index = reviewedName ? names.indexOf(reviewedName) : -1;
  const fallback = scope.piece
    ? (joined[joined.length - 1] ?? others[others.length - 1] ?? null)
    : (others.find((item) => item.name === place.picked) ?? place.variants[index - 1] ?? place.variants[index + 1] ?? null);
  const earlier = (against ? others.find((item) => item.name === against) : null) ?? fallback;

  const [flipped, setFlipped] = useState(false);
  const [wipe, setWipe] = useState(100);
  const [overlayOn, setOverlayOn] = useState(true);
  const [opacity, setOpacity] = useState(OVERLAY_OPACITY);
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState<[number, number]>([0, 0]); // in image pixels: the top left of what both panes show
  const [asking, setAsking] = useState<null | "reject" | "note">(null);
  const [text, setText] = useState("");
  const [reported, setReported] = useState<string | null>(null);

  const newImage = useImage(reviewed ? fileUrl(reviewed.file, 0) : null);
  const oldImage = useImage(earlier ? fileUrl(earlier.file, 0) : null);
  const grid = useDocument<{ scale_x?: number | string }>(outputOf(show.stages.find((stage) => stage.stage === FIT_STAGE), "grid.json"), props.refreshes);
  const k = fitScale(grid?.scale_x);
  const full = (image: HTMLImageElement | null) => (image ? { url: image.src, width: image.naturalWidth, height: image.naturalHeight } : null);
  const shrunkNew = useMemo(() => (newImage ? boxShrink(newImage, k) : null), [newImage, k]);
  const shrunkOld = useMemo(() => (oldImage ? boxShrink(oldImage, k) : null), [oldImage, k]);

  // A new Variant starts from the whole image.
  const key = `${reviewedName}/${earlier?.name}`;
  useEffect(() => {
    setFlipped(false);
    setWipe(100);
    setPan([0, 0]);
    setAsking(null);
    setText("");
    setReported(null);
  }, [reviewedName, scope.look, scope.state, scope.emotion, scope.piece]);
  // The largest whole zoom that fits the pane, when a Variant first shows.
  const fullPane = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!newImage) return;
    const host = fullPane.current?.querySelector<HTMLElement>(".vr-pane");
    if (!host) return;
    const fits = Math.floor(Math.min(host.clientWidth / newImage.naturalWidth, host.clientHeight / newImage.naturalHeight));
    const best = ZOOMS.filter((value) => value <= Math.max(1, fits)).pop() ?? 1;
    setZoom(best);
  }, [newImage?.src]); // eslint-disable-line react-hooks/exhaustive-deps

  const top = flipped ? full(oldImage) : full(newImage);
  const bottom = flipped ? full(newImage) : full(oldImage);
  const gameTop = flipped ? shrunkOld : shrunkNew;
  const gameBottom = flipped ? shrunkNew : shrunkOld;
  const reference = reviewed?.call?.inputs.find((input) => input.role === "reference") ?? null;
  const boxes: Box[] = (reviewed?.findings ?? []).flatMap(({ finding }) => {
    const at = finding.position;
    if (!at || at.x == null || at.y == null) return [];
    return [{ x: at.x, y: at.y, width: at.width ?? 1, height: at.height ?? 1, severity: finding.severity, code: finding.code }];
  });

  // The verdicts: each one Command, on the one Variant under review.
  const asset = show.asset;
  const done = (label: string, run: () => Promise<Envelope<unknown>>) => {
    setReported(null);
    void props.act(label, run).then((result) => {
      if (result && !result.ok) setReported(result.findings.map((finding) => finding.message).join(" "));
    });
  };
  const pick = () => {
    if (!reviewed || props.disabled) return;
    if (scope.piece) {
      // A piece is joined, not picked: `extend add` takes its PNG.
      done(`Joining ${reviewed.name.slice(0, 8)}`, async () => {
        const blob = await (await fetch(fileUrl(reviewed.file, 0))).blob();
        const file = new File([blob], reviewed.file.split("/").pop() ?? "piece.png", { type: "image/png" });
        return callWithFile("extend", { asset, action: "add" }, "piece", file);
      });
      return;
    }
    done(`Picking ${reviewed.name.slice(0, 8)}`, () => call("pick", { asset, variant: reviewed.name, ...scopeInput(scope, false) }));
  };
  const submit = () => {
    if (!reviewed || !asking || text.trim() === "") return;
    const verdict = asking;
    const note = text.trim();
    setAsking(null);
    setText("");
    done(verdict === "reject" ? `Rejecting ${reviewed.name.slice(0, 8)}` : `Noting ${reviewed.name.slice(0, 8)}`, () =>
      call("verdict", { asset, variant: reviewed.name, verdict, note, ...scopeInput(scope, true) }),
    );
  };

  const latest = useRef({ pick, flipped, zoom, standalone: props.standalone, names, reviewedName, hasVariant: reviewed !== null });
  latest.current = { pick, flipped, zoom, standalone: props.standalone, names, reviewedName, hasVariant: reviewed !== null };
  const spaceHeld = useRef(false);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.code === "Space" && !isTyping(event.target)) {
        spaceHeld.current = event.type === "keydown";
        if (event.type === "keydown") event.preventDefault();
        return;
      }
      if (event.type === "keyup" || isTyping(event.target) || event.ctrlKey || event.metaKey || event.altKey) return;
      const now = latest.current;
      const letter = event.key.toLowerCase();
      if (letter === "f") {
        event.preventDefault();
        setFlipped((before) => !before);
      } else if (letter === "z") {
        event.preventDefault();
        setZoom((before) => {
          const at = ZOOMS.indexOf(before);
          return event.shiftKey ? ZOOMS[Math.max(0, at - 1)] : ZOOMS[(at + 1) % ZOOMS.length];
        });
      } else if (letter === "o") {
        event.preventDefault();
        setOverlayOn((before) => !before);
      } else if (event.shiftKey) {
        return;
      } else if (letter === "p" && now.hasVariant) {
        event.preventDefault();
        now.pick();
      } else if (letter === "r" && now.hasVariant) {
        event.preventDefault();
        setAsking("reject");
      } else if (letter === "n" && now.hasVariant) {
        event.preventDefault();
        setAsking("note");
      } else if (now.standalone && (letter === "arrowright" || letter === "arrowleft")) {
        event.preventDefault();
        const at = now.names.indexOf(now.reviewedName ?? "") + (letter === "arrowright" ? 1 : -1);
        if (at >= 0 && at < now.names.length) {
          setChosen(now.names[at]);
          setAgainst(null);
        }
      }
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("keyup", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("keyup", onKey);
    };
  }, []);

  // Space and a drag, or the middle button, pans both panes together: the pan is in image pixels.
  const drag = useRef<{ x: number; y: number; per: number } | null>(null);
  const pointerDown = (per: number) => (event: React.PointerEvent) => {
    if (!spaceHeld.current && event.button !== 1) return;
    event.preventDefault();
    (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
    drag.current = { x: event.clientX, y: event.clientY, per };
  };
  const pointerMove = (event: React.PointerEvent) => {
    const start = drag.current;
    if (!start) return;
    const dx = (event.clientX - start.x) / start.per;
    const dy = (event.clientY - start.y) / start.per;
    drag.current = { ...start, x: event.clientX, y: event.clientY };
    setPan(([x, y]) => [Math.max(0, x - dx), Math.max(0, y - dy)]);
  };
  const pointerUp = () => {
    drag.current = null;
  };

  const picked = reviewed !== null && place.picked === reviewed.name;
  const rejected = (reviewed?.verdicts ?? []).length > 0;
  const gameScale = GAME_ZOOM;
  const errors = (reviewed?.findings ?? []).filter(({ finding }) => finding.severity === "error").length;
  const option = (item: VariantEntry): ReactNode => (
    <option key={item.name} value={item.name}>
      {item.name.slice(0, 8)}
      {place.picked === item.name ? " (picked)" : ""}
      {item.call ? " (generated)" : ""}
    </option>
  );

  return (
    <div className="vr" data-testid="variant-review" data-key={key}>
      <div className="vr-bar">
        <strong data-testid="vr-title">
          {asset} · {placeName(scope)}
        </strong>
        {props.standalone || !props.variant ? (
          <label>
            Review
            <select
              data-testid="vr-variant"
              value={reviewedName ?? ""}
              onChange={(event) => {
                setChosen(event.target.value);
                setAgainst(null);
              }}
            >
              {place.variants.map(option)}
            </select>
          </label>
        ) : (
          <span data-testid="vr-variant-name">Variant {reviewedName?.slice(0, 8)}</span>
        )}
        <label>
          against
          <select data-testid="vr-compare" value={earlier?.name ?? ""} onChange={(event) => setAgainst(event.target.value)}>
            {!earlier && <option value="">nothing</option>}
            {others.map(option)}
          </select>
        </label>
        <button data-testid="vr-flip" aria-pressed={flipped} disabled={!earlier} onClick={() => setFlipped((before) => !before)} title="Flip (F)">
          Flip <kbd>F</kbd>
        </button>
        <label>
          Wipe
          <input
            data-testid="vr-wipe"
            type="range"
            min={0}
            max={100}
            value={wipe}
            disabled={!earlier}
            onChange={(event) => setWipe(Number(event.target.value))}
          />
        </label>
        <button data-testid="vr-zoom" onClick={() => setZoom((before) => ZOOMS[(ZOOMS.indexOf(before) + 1) % ZOOMS.length])} title="Zoom (Z)">
          {zoom}x <kbd>Z</kbd>
        </button>
        {reference && (
          <label title="The call's layout reference over the image (O)">
            <input data-testid="vr-overlay-on" type="checkbox" checked={overlayOn} onChange={(event) => setOverlayOn(event.target.checked)} />
            Layout reference
            <input
              data-testid="vr-opacity"
              type="range"
              min={0}
              max={100}
              value={opacity}
              disabled={!overlayOn}
              onChange={(event) => setOpacity(Number(event.target.value))}
            />
          </label>
        )}
        {props.onClose && (
          <button data-testid="vr-close" onClick={props.onClose}>
            Back to the Variants
          </button>
        )}
      </div>

      {!reviewed ? (
        <p className="hint" data-testid="vr-none">
          No Variant to review here.
        </p>
      ) : (
        <>
          <div className="vr-panes" ref={fullPane}>
            <figure className="vr-figure vr-full">
              <figcaption>
                Full size · {newImage ? `${newImage.naturalWidth}x${newImage.naturalHeight}` : "…"} · {flipped ? "earlier" : "newest"} on top
              </figcaption>
              <Pane
                testid="vr-full"
                top={top}
                bottom={bottom}
                wipe={wipe}
                scale={zoom}
                pan={[pan[0] * zoom, pan[1] * zoom]}
                overlay={reference && overlayOn ? fileUrl(reference.path, 0) : null}
                opacity={opacity}
                boxes={boxes}
                onPointerDown={pointerDown(zoom)}
                onPointerMove={pointerMove}
                onPointerUp={pointerUp}
              />
            </figure>
            <figure className="vr-figure vr-game">
              <figcaption data-testid="vr-game-caption">
                Game size · fit scale {+k.toFixed(2)} · {shrunkNew ? `${shrunkNew.width}x${shrunkNew.height}` : "…"} at {gameScale}x
              </figcaption>
              <Pane
                testid="vr-game"
                top={gameTop}
                bottom={gameBottom}
                wipe={wipe}
                scale={gameScale}
                pan={[(pan[0] / k) * gameScale, (pan[1] / k) * gameScale]}
                overlay={null}
                opacity={0}
                boxes={[]}
                onPointerDown={pointerDown(gameScale / k)}
                onPointerMove={pointerMove}
                onPointerUp={pointerUp}
              />
            </figure>
          </div>

          <div className="vr-details">
            <p data-testid="vr-state">
              {picked && <span className="vr-tag">picked</span>}
              {rejected && <span className="vr-tag vr-reject">rejected</span>}
              {errors > 0 && (
                <span className="vr-tag vr-reject" data-testid="vr-errors">
                  {errors} error {errors === 1 ? "finding" : "findings"} attached
                </span>
              )}
              {reviewed.empty && <span className="vr-tag vr-reject">empty</span>}
            </p>
            {(reviewed.verdicts ?? []).map((verdict) => (
              <p key={verdict.id} data-testid="vr-verdict">
                Rejected: {verdict.note}
              </p>
            ))}
            {(reviewed.notes ?? []).map((note) => (
              <p key={note.id} data-testid="vr-note">
                Note: {note.note}
              </p>
            ))}
            {(reviewed.findings ?? []).length > 0 && (
              <ul className="vr-findings" data-testid="vr-findings">
                {(reviewed.findings ?? []).map(({ attachment, finding }, at) => (
                  <li key={`${attachment}/${at}`} data-testid="vr-finding" data-severity={finding.severity}>
                    <strong>{finding.severity}</strong> <code>{finding.code}</code> {finding.message}
                    {finding.position?.x != null && (
                      <span className="vr-at">
                        {" "}
                        at {finding.position.x},{finding.position.y}
                        {finding.position.width != null ? ` (${finding.position.width}x${finding.position.height})` : ""}
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            )}
            {(reviewed.images ?? []).length > 0 && (
              <div className="vr-attached" data-testid="vr-attached">
                {(reviewed.images ?? []).map((path) => (
                  <img key={path} src={fileUrl(path, 0)} alt="Attached image" data-testid="vr-attached-image" style={PIXELATED} />
                ))}
              </div>
            )}
            {reviewed.call && (
              <details data-testid="vr-call">
                <summary>
                  Made by {reviewed.call.provider} {reviewed.call.model} (call {reviewed.call.call.slice(0, 8)})
                </summary>
                <pre className="vr-prompt">{reviewed.call.prompt}</pre>
              </details>
            )}
            {reported && (
              <p className="vr-refused" role="alert" data-testid="vr-refused">
                {reported}
              </p>
            )}
          </div>

          <div className="vr-actions">
            {asking ? (
              <>
                <input
                  data-testid="vr-note-input"
                  autoFocus
                  placeholder={asking === "reject" ? "Why reject this Variant?" : "A note on this Variant"}
                  value={text}
                  onChange={(event) => setText(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") submit();
                    else if (event.key === "Escape") {
                      event.preventDefault();
                      event.stopPropagation();
                      setAsking(null);
                      setText("");
                    }
                  }}
                />
                <button data-testid="vr-note-send" className="primary" disabled={text.trim() === "" || props.disabled} onClick={submit}>
                  {asking === "reject" ? "Reject" : "Note"}
                </button>
                <button
                  onClick={() => {
                    setAsking(null);
                    setText("");
                  }}
                >
                  Cancel
                </button>
              </>
            ) : (
              <>
                <button data-testid="vr-pick" className="primary" disabled={props.disabled || picked} onClick={pick}>
                  {scope.piece ? "Join" : "Pick"} <kbd>P</kbd>
                </button>
                <button data-testid="vr-reject" disabled={props.disabled} onClick={() => setAsking("reject")}>
                  Reject <kbd>R</kbd>
                </button>
                <button data-testid="vr-note-open" disabled={props.disabled} onClick={() => setAsking("note")}>
                  Note <kbd>N</kbd>
                </button>
                <span className="hint">
                  {props.standalone ? (
                    <>
                      <kbd>←</kbd> <kbd>→</kbd> step through the Variants.
                    </>
                  ) : (
                    <>
                      <kbd>←</kbd> <kbd>→</kbd> go to the previous or next stop.
                    </>
                  )}{" "}
                  Hold <kbd>Space</kbd> and drag to pan.
                </span>
              </>
            )}
          </div>
        </>
      )}
    </div>
  );
}

// ---- pending calls

// `approve --list`, read again when asked to: a call is written by `gen`, an agent's, at any time. The Command is the Owner's, so the
// session token goes with it; where it can't be read the list stays as it was.
export function usePendingCalls(key: unknown): { calls: PendingCall[] | null; reload: () => void } {
  const [calls, setCalls] = useState<PendingCall[] | null>(null);
  const [again, setAgain] = useState(0);
  useEffect(() => {
    let live = true;
    call<{ pending: PendingCall[] }>("approve", { list: true })
      .then((result) => live && result.ok && result.data && setCalls(result.data.pending))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [key, again]);
  const reload = useCallback(() => setAgain((count) => count + 1), []);
  return { calls, reload };
}

function Thumb(props: { path: string; role: string }) {
  const [broken, setBroken] = useState(false);
  return (
    <figure className="call-thumb" data-testid="call-input" data-role={props.role}>
      {broken ? (
        <span className="hint">{props.path} (outside the Project)</span>
      ) : (
        <img src={fileUrl(props.path, 0)} alt={`${props.role}: ${props.path}`} style={PIXELATED} onError={() => setBroken(true)} />
      )}
      <figcaption>{props.role}</figcaption>
    </figure>
  );
}

function estimate(call: PendingCall): string {
  if (call.generations_month != null) {
    return `est. ${call.estimated_generations ?? 0} generations; ${call.remaining_generations ?? 0} of ${call.generations_month} generations left this month`;
  }
  return `est. $${call.estimated_usd.toFixed(2)}; $${call.remaining_usd.toFixed(2)} of $${call.budget_usd_month.toFixed(2)} left this month`;
}

export function PendingCalls(props: { calls: PendingCall[] | null; disabled: boolean; act: Act; onChanged: () => void; onClose: () => void }) {
  const { calls } = props;
  const [refused, setRefused] = useState<string | null>(null);
  const run = (label: string, command: "approve" | "reject", id: string) => {
    setRefused(null);
    void props.act(label, () => call(command, { id })).then((result) => {
      if (result && !result.ok) setRefused(result.findings.map((finding) => finding.message).join(" "));
      props.onChanged();
    });
  };
  return (
    <div className="calls" data-testid="pending-calls">
      <div className="vr-bar">
        <strong>Calls waiting for you</strong>
        <button data-testid="calls-close" onClick={props.onClose}>
          Close
        </button>
      </div>
      {refused && (
        <p className="vr-refused" role="alert" data-testid="calls-refused">
          {refused}
        </p>
      )}
      {calls !== null && calls.length === 0 && <p className="hint">No Provider call waits for you.</p>}
      {(calls ?? []).map((one) => (
        <section className="call" key={one.id} data-testid="pending-call" data-call={one.id}>
          <h2>
            {one.asset} · {one.target} · {one.provider} {one.model}
          </h2>
          <p data-testid="call-size">
            {one.operation ? `${one.operation}` : `${one.count} image${one.count === 1 ? "" : "s"} at ${one.size}${one.quality ? `, ${one.quality}` : ""}`}
          </p>
          <p data-testid="call-estimate">{estimate(one)}</p>
          <pre className="vr-prompt" data-testid="call-prompt">
            {one.prompt}
          </pre>
          <div className="call-inputs">
            {one.inputs.map((input) => (
              <Thumb key={input.sha256 + input.path} path={input.path} role={input.role} />
            ))}
          </div>
          <div className="vr-actions">
            <button className="primary" data-testid="call-approve" disabled={props.disabled} onClick={() => run(`Approving ${one.id.slice(0, 8)}`, "approve", one.id)}>
              Approve
            </button>
            <button data-testid="call-reject" disabled={props.disabled} onClick={() => run(`Rejecting ${one.id.slice(0, 8)}`, "reject", one.id)}>
              Reject
            </button>
          </div>
        </section>
      ))}
    </div>
  );
}
