// The room's layers screen (spec §11, tickets 0043, 0044, 0053): click an object to lift it into a Layer, Shift-click to take
// away from it, trim a rim with a brush, draw an exact polygon (ticket 0416), or import a Plate image and name the regions of
// its difference. Every gesture is one `decide` on release (a polygon's when it closes), a hover only asks the
// `segment-preview` Probe and a polygon's points the `polygon-preview` Probe, and the Layers, the Plate and the hole shown are
// the Stage's own output files: the screen computes none of them.

import { useEffect, useRef, useState, type RefObject } from "react";
import { call, fileUrl, type Envelope, type StageDescription, type StageDetail } from "./api";
import { MAX_RADIUS, MaskTool, MIN_RADIUS, tintOf, type PreviewRuns } from "./maskTool";
import { isTyping, type CanvasFrame, type CanvasPixel, type CanvasTool, type PixelCanvas } from "./pixelCanvas";
import { layerIdOf, removedLayers } from "./sortView";
import { loadMask, type MaskPixels } from "./walkTest";

export const LAYERS_STAGE = "layers";
export const LAYERS_DECISION = "trim"; // what marks the screen: the decisions only `layers` has
export const PLATE_DECISION = "plate";
const PREVIEW_PROBE = "segment-preview";
const POLYGON_PROBE = "polygon-preview";

interface LayerImage {
  id: string;
  image: HTMLImageElement;
}

const FLASH_MS = 1600;

// The pixels a lift just added to a Layer, in the Layer's colour; they fade, so a result is shown against its click.
interface Flash {
  layer: string;
  image: HTMLCanvasElement;
  count: number;
}

// The Layers as the Stage built them, drawn with their own pixels over the Plate, and the Plate itself on or off.
class LayerView implements CanvasTool {
  layers: LayerImage[] = [];
  shown = new Set<string>();
  plate = true;
  flashes: Flash[] = [];
  flashedAt = 0;
  flashed = ""; // the latest landing, kept for the tests: "lamp:123"

  draw(context: CanvasRenderingContext2D, frame: CanvasFrame): void {
    context.imageSmoothingEnabled = false;
    const width = frame.width * frame.zoom;
    const height = frame.height * frame.zoom;
    if (!this.plate) {
      context.fillStyle = "#1c1c1c";
      context.fillRect(frame.left, frame.top, width, height);
    }
    for (const { id, image } of this.layers) {
      if (this.shown.has(id)) context.drawImage(image, frame.left, frame.top, width, height);
    }
    const age = Date.now() - this.flashedAt;
    if (age < FLASH_MS) {
      context.globalAlpha = 0.85 * (1 - age / FLASH_MS);
      for (const flash of this.flashes) {
        if (this.shown.has(flash.layer)) context.drawImage(flash.image, frame.left, frame.top, width, height);
      }
      context.globalAlpha = 1;
    }
    const data = frame.element.dataset;
    data.layerFlash = this.flashed;
    data.layersShown = this.layers.filter((layer) => this.shown.has(layer.id)).map((layer) => layer.id).join(" ");
    data.plateShown = String(this.plate);
  }
}

// A Layer's own pixels, from its image's alpha: what a Shift-click can take away from.
function pixelsOf(image: HTMLImageElement): MaskPixels {
  const canvas = document.createElement("canvas");
  canvas.width = image.naturalWidth;
  canvas.height = image.naturalHeight;
  const context = canvas.getContext("2d", { willReadFrequently: true })!;
  context.drawImage(image, 0, 0);
  const { data } = context.getImageData(0, 0, canvas.width, canvas.height);
  const set = new Uint8Array(canvas.width * canvas.height);
  for (let index = 0; index < set.length; index++) set[index] = data[index * 4 + 3] > 0 ? 1 : 0;
  return { width: canvas.width, height: canvas.height, set };
}

// Whether a positive click, box or polygon has lifted the Layer, with no `remove` after it. A Layer has no other source, so
// `layers` refuses a negative one before (ticket 0070); the screen says so before it is recorded.
function lifted(decisions: StageDetail["decisions"], layer: string): boolean {
  let on = false;
  for (const decision of decisions) {
    if (decision.data.layer !== layer) continue;
    if (decision.name === "remove") on = false;
    else if (["click", "box", "polygon"].includes(decision.name) && decision.data.positive) on = true;
  }
  return on;
}

// The Layers the Stage built and a `remove` has not taken out.
function layerIds(detail: StageDetail): string[] {
  const removed = removedLayers(detail.decisions);
  return detail.outputs
    .map(layerIdOf)
    .filter((id): id is string => id !== undefined && !removed.has(id));
}

// The pixels of `now` that `before` did not have, as a tinted image.
function added(now: MaskPixels, before: MaskPixels | undefined, colour: string): { image: HTMLCanvasElement; count: number } {
  const image = document.createElement("canvas");
  image.width = now.width;
  image.height = now.height;
  const context = image.getContext("2d")!;
  const data = context.createImageData(now.width, now.height);
  let count = 0;
  for (let index = 0; index < now.set.length; index++) {
    const had = before && before.width === now.width && before.height === now.height ? before.set[index] : 0;
    if (now.set[index] && !had) {
      data.data[index * 4 + 3] = 255;
      count++;
    }
  }
  context.putImageData(data, 0, 0);
  context.globalCompositeOperation = "source-in";
  context.fillStyle = colour;
  context.fillRect(0, 0, now.width, now.height);
  return { image, count };
}

function countOf(pixels: MaskPixels): number {
  let count = 0;
  for (const value of pixels.set) count += value;
  return count;
}

export function LayersPanel(props: {
  canvas: RefObject<PixelCanvas | null>;
  asset: string;
  detail: StageDetail;
  decisions: StageDescription["decisions"];
  imageVersion: number;
  disabled: boolean;
  rebuild: boolean;
  onRebuild: (rebuild: boolean) => void;
  decide: (decision: string, data: Record<string, unknown>, settled?: () => void) => void;
  importPlate: (file: File) => void;
}) {
  const { canvas, detail, imageVersion, disabled, rebuild, onRebuild } = props;
  const [tool, setTool] = useState<"click" | "trim" | "polygon">("click");
  const [polygonSign, setPolygonSign] = useState<"+" | "-">("+");
  // A polygon's background (ticket 0416): the pixels within `tolerance` of the colour at `background` stay in the Plate.
  const [tolerance, setTolerance] = useState(0);
  const [background, setBackground] = useState<[number, number] | null>(null);
  const [pickingBackground, setPickingBackground] = useState(false);
  const [layer, setLayer] = useState("layer1");
  const [radius, setRadius] = useState(2);
  const [hidden, setHidden] = useState<string[]>([]);
  const [plateOn, setPlateOn] = useState(true);
  const [holeOn, setHoleOn] = useState(false);
  const [unavailable, setUnavailable] = useState<string | null>(null);
  const [over, setOver] = useState(false);
  const ids = layerIds(detail);
  const [planned, setPlanned] = useState<string[]>([]); // Layers named here that no click has lifted yet
  const [pending, setPending] = useState<Record<string, { lift: number; remove: number }>>({});
  const [counts, setCounts] = useState<Record<string, number>>({});
  const bump = (id: string, key: "lift" | "remove", by: number) =>
    setPending((now) => {
      const was = now[id] ?? { lift: 0, remove: 0 };
      return { ...now, [id]: { ...was, [key]: Math.max(0, was[key] + by) } };
    });
  const removed = removedLayers(detail.decisions);
  const removedKey = [...removed].join(" ");
  const decided = detail.decisions
    .filter((decision) => typeof decision.data.layer === "string")
    .map((decision) => decision.data.layer as string);
  const waiting = Object.keys(pending).filter((id) => pending[id].lift > 0);
  // Built Layers, then the ones with a Decision, the ones named here, and the ones a click is lifting into right now.
  const listed = [...new Set([...ids, ...decided, ...planned, ...waiting])].filter((id) => !removed.has(id));
  const listedKey = listed.join(" ");
  // A string, so the effect below reloads the images only when the files change, not on every new `show`.
  const idsKey = JSON.stringify(detail.outputs.filter((path) => layerIdOf(path) !== undefined));
  const pattern = props.decisions.find((entry) => entry.name === "click")?.entry_schema?.properties?.layer?.pattern;
  const valid = pattern ? new RegExp(pattern).test(layer) : /^[a-z0-9_]+$/.test(layer);
  const fromDifference = detail.decisions.some((decision) => decision.name === PLATE_DECISION);
  const hole = detail.outputs.find((path) => path.endsWith("foreground.png"));

  // What a polygon sends beyond its points: the background and its tolerance, when both are set.
  const leaves = tolerance > 0 && background ? { colour_tolerance: tolerance, background } : null;
  const latest = useRef({ ...props, layer, valid, ids, fromDifference, bump, leaves, pickingBackground });
  latest.current = { ...props, layer, valid, ids, fromDifference, bump, leaves, pickingBackground };
  const painter = useRef<MaskTool | null>(null);
  const view = useRef(new LayerView());
  const own = useRef(new Map<string, MaskPixels>());
  const loadedOnce = useRef(false);

  useEffect(() => {
    const painting = new MaskTool(
      {
        stroke(on, _erase, size, points) {
          const { decide, ids: known } = latest.current;
          if (!known.includes(on)) setUnavailable(`Nothing to trim: ${on} isn't a lifted Layer yet.`);
          else decide("trim", { layer: on, radius: size, points }, painter.current?.addMark({ kind: "stroke", mask: on, erase: false, radius: size, points }));
        },
        point(_kind, on, pixel: CanvasPixel, positive) {
          if (latest.current.pickingBackground) {
            setBackground([pixel.x, pixel.y]); // records nothing: it goes with the next polygon
            setPickingBackground(false);
            return;
          }
          const { decide, detail: stage, valid: usable, bump: count } = latest.current;
          if (!usable) setUnavailable("A Layer ID is lower-case letters, digits and underscores, and plate is reserved.");
          else if (!positive && !lifted(stage.decisions, on)) {
            setUnavailable(`Nothing to take away from: click an object to lift it into ${on} first.`);
          } else {
            const clear = painter.current?.addMark({ kind: "point", x: pixel.x, y: pixel.y, positive, layer: on });
            count(on, "lift", 1);
            decide("click", { x: pixel.x, y: pixel.y, layer: on, positive }, () => {
              clear?.();
              count(on, "lift", -1);
            });
          }
        },
        polygon(on, erase, points) {
          const { decide, detail: stage, valid: usable, bump: count, leaves: kept } = latest.current;
          if (!usable) setUnavailable("A Layer ID is lower-case letters, digits and underscores, and plate is reserved.");
          else if (erase && !lifted(stage.decisions, on)) {
            setUnavailable(`Nothing to take away from: lift something into ${on} first.`);
          } else {
            const clear = painter.current?.addMark({ kind: "polygon", mask: on, erase, points });
            count(on, "lift", 1);
            decide("polygon", { layer: on, points, positive: !erase, ...(kept ?? {}) }, () => {
              clear?.();
              count(on, "lift", -1);
            });
          }
        },
        async polygonPreview(on, erase, points): Promise<PreviewRuns | null> {
          const { asset: id, valid: usable, leaves: kept } = latest.current;
          if (!usable) return null;
          const args = [
            on,
            ...points.map(([x, y]) => `${x},${y}`),
            ...(erase ? ["neg"] : []),
            ...(kept ? [`tolerance=${kept.colour_tolerance}`, `background=${kept.background.join(",")}`] : []),
          ];
          try {
            const result = (await call("probe", { name: POLYGON_PROBE, asset: id, args })) as Envelope<{
              result: { picked: PreviewRuns };
            }>;
            setUnavailable(result.ok ? null : (result.findings[0]?.message ?? "No preview."));
            return result.ok && result.data ? result.data.result.picked : null;
          } catch {
            return null; // The connection banner says so.
          }
        },
        async preview(pixel): Promise<PreviewRuns | null> {
          const { asset: id, fromDifference: planned, valid: usable } = latest.current;
          if (planned || !usable) return null; // A Plate image has no Runner to preview.
          // A Shift-click is segmented like a click: the Probe is asked for the click alone, and the tool tints the part
          // of the segment that is on the Layer.
          const here = `${pixel.x},${pixel.y}`;
          try {
            const result = (await call("probe", { name: PREVIEW_PROBE, asset: id, args: [here] })) as Envelope<{
              result: PreviewRuns;
            }>;
            setUnavailable(result.ok ? null : (result.findings[0]?.message ?? "No preview."));
            return result.ok && result.data ? result.data.result : null;
          } catch {
            return null; // The connection banner says so.
          }
        },
      },
      () => canvas.current?.redraw(),
    );
    painter.current = painting;
    canvas.current?.setTools([view.current, painting]);
    return () => {
      painting.destroy();
      canvas.current?.setTools([]);
    };
  }, [canvas]);

  useEffect(() => {
    const painting = painter.current;
    if (!painting) return;
    // While the background is picked, a click is a point (the flood gesture, which records nothing here), not a corner.
    painting.setTool(
      tool === "click" ? "click" : tool === "trim" ? "brush" : pickingBackground ? "flood" : polygonSign === "+" ? "polygon" : "polygon-erase",
    );
    painting.mask = layer;
    painting.label = valid ? layer : ""; // the Layer a click goes to, beside the cursor
    painting.taking = own.current.get(layer) ?? null;
    painting.radius = radius;
    canvas.current?.redraw();
  }, [canvas, tool, polygonSign, pickingBackground, layer, radius, valid]);

  // Each Layer keeps its colour in the list, on the cursor, on a waiting click and in the flash of its new pixels.
  useEffect(() => {
    if (!painter.current) return;
    painter.current.layerColours = new Map(listedKey.split(" ").filter(Boolean).map((id, index) => [id, tintOf(index)]));
    canvas.current?.redraw();
  }, [canvas, listedKey]);

  // The Layers and the hole as built; a refresh brings the new ones.
  const holeFile = hole ?? "";
  useEffect(() => {
    let current = true;
    const files = JSON.parse(idsKey) as string[];
    void Promise.all(
      files.map(async (file) => {
        const image = new Image();
        image.src = fileUrl(file, imageVersion);
        await image.decode();
        return { id: layerIdOf(file)!, image };
      }),
    )
      .then((loaded) => {
        if (!current) return;
        view.current.layers = loaded;
        const before = own.current;
        own.current = new Map(loaded.map((entry) => [entry.id, pixelsOf(entry.image)]));
        setCounts(Object.fromEntries([...own.current].map(([id, pixels]) => [id, countOf(pixels)])));
        // Pixels a lift has just brought, flashed in the Layer's colour; the first read of the screen is not a landing.
        if (loadedOnce.current) {
          const flashes: Flash[] = [];
          for (const [id, pixels] of own.current) {
            const made = added(pixels, before.get(id), painter.current?.colourOf(id) ?? tintOf(0));
            if (made.count > 0) flashes.push({ layer: id, ...made });
          }
          if (flashes.length > 0) {
            view.current.flashes = flashes;
            view.current.flashedAt = Date.now();
            view.current.flashed = flashes.map((flash) => `${flash.layer}:${flash.count}`).join(" ");
            const timer = window.setInterval(() => {
              canvas.current?.redraw();
              if (Date.now() - view.current.flashedAt >= FLASH_MS) window.clearInterval(timer);
            }, 60);
          }
        }
        loadedOnce.current = true;
        if (painter.current) painter.current.taking = own.current.get(latest.current.layer) ?? null;
        canvas.current?.redraw();
      })
      .catch(() => undefined); // Rebuilt while it was read; the next refresh reads it again.
    return () => {
      current = false;
    };
  }, [canvas, idsKey, imageVersion]);

  useEffect(() => {
    let current = true;
    if (!holeOn || !holeFile) {
      painter.current?.setMasks([]);
      canvas.current?.redraw();
      return;
    }
    void loadMask(fileUrl(holeFile, imageVersion))
      .then((pixels) => {
        if (!current) return;
        painter.current?.setMasks([{ name: "hole", pixels }]);
        canvas.current?.redraw();
      })
      .catch(() => undefined);
    return () => {
      current = false;
    };
  }, [canvas, holeOn, holeFile, imageVersion]);

  useEffect(() => {
    view.current.shown = new Set(ids.filter((id) => !hidden.includes(id) && !removed.has(id)));
    view.current.plate = plateOn;
    canvas.current?.redraw();
  }, [canvas, idsKey, hidden, plateOn, removedKey]);

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (isTyping(event.target) || event.ctrlKey || event.metaKey || event.altKey) return;
      const key = event.key.toLowerCase();
      if (key === "c") setTool("click");
      else if (key === "t") setTool("trim");
      else if (key === "p") setTool("polygon");
      else if (event.key === "[") setRadius((size) => Math.max(MIN_RADIUS, size - 1));
      else if (event.key === "]") setRadius((size) => Math.min(MAX_RADIUS, size + 1));
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  // A Plate image dropped on the canvas is imported.
  const importPlate = props.importPlate;
  useEffect(() => {
    const host = canvas.current?.element.parentElement;
    if (!host) return;
    const allow = (event: DragEvent) => {
      if (!event.dataTransfer?.types.includes("Files")) return;
      event.preventDefault();
      setOver(true);
    };
    const leave = () => setOver(false);
    const drop = (event: DragEvent) => {
      event.preventDefault();
      setOver(false);
      const file = [...(event.dataTransfer?.files ?? [])].find((entry) => /\.png$/i.test(entry.name));
      if (file && !latest.current.disabled) importPlate(file);
    };
    host.addEventListener("dragover", allow);
    host.addEventListener("dragleave", leave);
    host.addEventListener("drop", drop);
    return () => {
      host.removeEventListener("dragover", allow);
      host.removeEventListener("dragleave", leave);
      host.removeEventListener("drop", drop);
    };
  }, [canvas, importPlate]);

  const input = useRef<HTMLInputElement>(null);
  const newLayer = () => {
    let number = ids.length + 1;
    while (listed.includes(`layer${number}`)) number++;
    setLayer(`layer${number}`);
    setPlanned((now) => [...now, `layer${number}`]);
    setTool("click");
  };
  // A name typed into the field is a Layer from then on: in the list at once, with no pixels until a lift lands.
  const commitName = () => {
    if (valid && layer !== "plate" && !listed.includes(layer)) setPlanned((now) => [...now, layer]);
  };
  const remove = (id: string) => {
    if (!decided.includes(id) && !ids.includes(id)) {
      setPlanned((now) => now.filter((one) => one !== id)); // never lifted: nothing to record
      return;
    }
    bump(id, "remove", 1);
    props.decide("remove", { layer: id }, () => bump(id, "remove", -1));
  };
  const stateOf = (id: string): { state: string; text: string } => {
    if ((pending[id]?.remove ?? 0) > 0) return { state: "removing", text: "removing..." };
    if ((pending[id]?.lift ?? 0) > 0) return { state: "lifting", text: "lifting..." };
    if (!ids.includes(id)) return { state: "none", text: "no pixels yet" };
    const count = counts[id];
    if (count === undefined) return { state: "lifting", text: "reading..." };
    return count > 0 ? { state: "lifted", text: `${count} px` } : { state: "empty", text: "empty" };
  };

  return (
    <fieldset disabled={disabled} className={over ? "mask-form over" : "mask-form"} data-testid="layers-panel">
      <h2>Tool</h2>
      <div className="tools" role="group" aria-label="Tool">
        <button data-testid="tool-click" aria-pressed={tool === "click"} title="Click to lift (C)" onClick={() => setTool("click")}>
          Lift an object <kbd>C</kbd>
        </button>
        <button data-testid="tool-trim" aria-pressed={tool === "trim"} title="Trim a rim (T)" onClick={() => setTool("trim")}>
          Trim <kbd>T</kbd>
        </button>
        <button
          data-testid="tool-polygon"
          aria-pressed={tool === "polygon"}
          title="Draw an exact shape (P)"
          onClick={() => setTool("polygon")}
        >
          Polygon <kbd>P</kbd>
        </button>
      </div>
      {tool === "polygon" && (
        <div className="tools" role="group" aria-label="Polygon adds or takes away">
          <button data-testid="polygon-add" aria-pressed={polygonSign === "+"} title="Add the polygon's pixels to the Layer" onClick={() => setPolygonSign("+")}>
            + Add
          </button>
          <button
            data-testid="polygon-take"
            aria-pressed={polygonSign === "-"}
            title="Give the polygon's pixels back to the Plate"
            onClick={() => setPolygonSign("-")}
          >
            − Take away
          </button>
        </div>
      )}
      {tool === "polygon" && (
        <div className="param" data-testid="polygon-background">
          <label htmlFor="polygon-tolerance">Leave the background</label>
          <input
            id="polygon-tolerance"
            data-testid="polygon-tolerance"
            type="number"
            min={0}
            max={1}
            step={0.01}
            value={tolerance}
            title="OKLab distance from the background's colour; 0 leaves nothing"
            onChange={(event) => setTolerance(Math.min(1, Math.max(0, Number(event.target.value) || 0)))}
          />
          <button
            data-testid="polygon-pick-background"
            aria-pressed={pickingBackground}
            title="The next click on the canvas samples the background's colour"
            onClick={() => setPickingBackground((now) => !now)}
          >
            {background ? `Background ${background[0]}, ${background[1]}` : "Pick background"}
          </button>
          {background && (
            <button data-testid="polygon-clear-background" onClick={() => setBackground(null)}>
              Clear
            </button>
          )}
        </div>
      )}
      {tool === "polygon" && tolerance > 0 && !background && (
        <p className="reason" data-testid="polygon-background-missing">
          Pick a background: the tolerance is measured from its colour, and without one a polygon takes every pixel inside.
        </p>
      )}
      <p className="hint">
        {tool === "trim"
          ? "Drag over a rim of the Layer to give those pixels back to the Plate."
          : tool === "polygon" && pickingBackground
            ? "Click the floor or wall behind the object: its colour is the background a polygon leaves in the Plate."
            : tool === "polygon"
            ? polygonSign === "+"
              ? "Click the corners of the shape; click the first again, or press Enter, to add every pixel inside to the Layer."
              : "Click the corners of the shape; click the first again, or press Enter, to give the Layer's pixels inside back to the Plate."
            : fromDifference
            ? "Click a region of the difference between the full image and the Plate image to name it a Layer."
            : "Click an object to add it; Shift-click an object to take it away. Hover shows what a click would do."}
      </p>
      <h2>Layer</h2>
      <div className="param">
        <label htmlFor="layer-id">Layer ID</label>
        <input
          id="layer-id"
          data-testid="layer-id"
          type="text"
          value={layer}
          aria-invalid={!valid}
          onChange={(event) => setLayer(event.target.value)}
          onBlur={commitName}
          onKeyDown={(event) => {
            if (event.key === "Enter") commitName();
          }}
        />
        <button data-testid="layer-new" onClick={newLayer}>
          New Layer
        </button>
      </div>
      {!valid && <p className="reason">A Layer ID is lower-case letters, digits and underscores, and plate is reserved.</p>}
      {valid && tool !== "trim" && (
        <p className="hint" data-testid="layer-target">
          A click goes to <b style={{ color: painter.current?.colourOf(layer) ?? tintOf(0) }}>{layer}</b>.
        </p>
      )}
      {listed.length === 0 ? (
        <p className="hint">No Layer is lifted yet: this room's foreground is empty.</p>
      ) : (
        <ul className="layer-list" data-testid="layer-list">
          {listed.map((id) => (
            <li key={id}>
              <span className="swatch" style={{ background: painter.current?.colourOf(id) ?? tintOf(0) }} aria-hidden="true" />
              <button data-testid={`layer-${id}`} aria-pressed={layer === id} onClick={() => setLayer(id)}>
                {id}
              </button>
              <span className="hint" data-testid={`layer-state-${id}`} data-state={stateOf(id).state}>
                {stateOf(id).text}
              </span>
              <label className="toggle">
                <input
                  type="checkbox"
                  data-testid={`show-${id}`}
                  checked={!hidden.includes(id)}
                  onChange={(event) =>
                    setHidden((now) => (event.target.checked ? now.filter((one) => one !== id) : [...now, id]))
                  }
                />
                show
              </label>
              <button
                data-testid={`layer-remove-${id}`}
                title={`Remove ${id} (Ctrl+Z brings it back)`}
                disabled={(pending[id]?.remove ?? 0) > 0}
                onClick={() => remove(id)}
              >
                Remove
              </button>
            </li>
          ))}
        </ul>
      )}
      <label className="toggle">
        <input type="checkbox" data-testid="show-plate" checked={plateOn} onChange={(event) => setPlateOn(event.target.checked)} />
        Show the Plate
      </label>
      <label className="toggle">
        <input
          type="checkbox"
          data-testid="show-hole"
          checked={holeOn}
          disabled={!hole}
          onChange={(event) => setHoleOn(event.target.checked)}
        />
        Show the hole
      </label>
      {tool === "trim" && (
        <div className="param">
          <label htmlFor="layer-radius">Brush size</label>
          <input
            id="layer-radius"
            data-testid="layer-radius"
            type="number"
            min={MIN_RADIUS}
            max={MAX_RADIUS}
            value={radius}
            onChange={(event) =>
              setRadius(Math.min(MAX_RADIUS, Math.max(MIN_RADIUS, Math.trunc(Number(event.target.value)) || 0)))
            }
          />
        </div>
      )}
      <label className="toggle">
        <input
          type="checkbox"
          data-testid="layers-rebuild"
          checked={rebuild}
          onChange={(event) => onRebuild(event.target.checked)}
        />
        Re-run the Runner after each click
      </label>
      <p className="hint">
        <kbd>[</kbd> <kbd>]</kbd> change the brush size, <kbd>Z</kbd> zooms, hold <kbd>Space</kbd> and drag or use the arrow keys to pan, <kbd>Home</kbd> fits, <kbd>Ctrl+Z</kbd> undoes.
        {tool === "polygon" && " Enter closes a polygon, Backspace removes its last point, Esc drops it."}
      </p>
      {unavailable && (
        <p className="reason" data-testid="layers-notice">
          {unavailable}
        </p>
      )}
      <h2>Plate image</h2>
      <button data-testid="plate-import" onClick={() => input.current?.click()}>
        Import a Plate image
      </button>
      <input
        ref={input}
        type="file"
        accept="image/png,image/jpeg"
        hidden
        data-testid="plate-import-input"
        onChange={(event) => {
          const file = event.target.files?.[0];
          if (file) importPlate(file);
          event.target.value = "";
        }}
      />
      <p className="hint">Or drop a PNG or JPEG on the canvas. It is the full image without the objects, the Source's size.</p>
    </fieldset>
  );
}
