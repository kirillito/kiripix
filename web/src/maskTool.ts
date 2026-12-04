// The Masks on the canvas (ADR 0008): a plain class, so a stroke or a hover never goes through React state. The screen
// draws the built Masks tinted over the Plate, and the tools turn a gesture into one call, on release (spec §11): a
// stroke is one brush Decision, a click is one flood or click Decision. A hover only asks the segment-preview Probe.

import type { CanvasFrame, CanvasPixel, CanvasTool } from "./pixelCanvas";
import { isTyping } from "./pixelCanvas";
import type { MaskPixels } from "./walkTest";

export type MaskToolName = "brush" | "erase" | "polygon" | "polygon-erase" | "flood" | "click";

export interface MaskGestures {
  stroke(mask: string, erase: boolean, radius: number, points: [number, number][]): void;
  polygon?(mask: string, erase: boolean, points: [number, number][]): void;
  // What a polygon of these points would pick, as runs; asked once it has three points. None: no preview for polygons.
  polygonPreview?(mask: string, erase: boolean, points: [number, number][]): Promise<PreviewRuns | null>;
  point(tool: "flood" | "click", mask: string, pixel: CanvasPixel, positive: boolean): void;
  // The Mask a click at the pixel would make, as runs of [y, x, length]; null when no preview can be made.
  preview(pixel: CanvasPixel, subtract: boolean): Promise<PreviewRuns | null>;
}

export interface PreviewRuns {
  width: number;
  height: number;
  pixels: number;
  runs: [number, number, number][];
}

const TINTS = ["#ff4d4d", "#4d7dff", "#4dd68c", "#ffb84d", "#c77dff", "#4dd6d6"];
const PREVIEW_TINT = "#ffe14d";
const SUBTRACT_TINT = "#ff3b6b";
const HOVER_DELAY_MS = 60; // a hover that has settled; the Probe is cheap but a moving pointer needn't ask at every pixel
export const MIN_RADIUS = 0;
export const MAX_RADIUS = 32;

export function tintOf(index: number): string {
  return TINTS[index % TINTS.length];
}

function tinted(width: number, height: number, set: (x: number, y: number) => boolean, colour: string): HTMLCanvasElement {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const context = canvas.getContext("2d")!;
  context.fillStyle = colour;
  for (let y = 0; y < height; y++) {
    let start = -1;
    for (let x = 0; x <= width; x++) {
      const on = x < width && set(x, y);
      if (on && start < 0) start = x;
      if (!on && start >= 0) {
        context.fillRect(start, y, x - start, 1);
        start = -1;
      }
    }
  }
  return canvas;
}

// A gesture the Stage hasn't answered yet: drawn where the Owner made it, so a wait doesn't look like nothing happened.
export type PendingMark =
  | { kind: "point"; x: number; y: number; positive: boolean; layer?: string }
  | { kind: "polygon"; mask: string; erase: boolean; points: [number, number][] }
  | { kind: "stroke"; mask: string; erase: boolean; radius: number; points: [number, number][] };

interface Overlay {
  name: string;
  image: HTMLCanvasElement;
  count: number;
}

export class MaskTool implements CanvasTool {
  tool: MaskToolName = "brush";
  mask = "";
  radius = 2;
  opacity = 0.5;
  // Where a click will go (ticket 0092): named beside the cursor, and on each click still waiting for its answer.
  label = "";
  layerColours = new Map<string, string>();
  // The Project's colour for each painted Mask (`describe room`), and the Masks whose overlay is switched off.
  maskColours = new Map<string, string>();
  hidden = new Set<string>();
  // The areas of the room that have a cell, as the Place Stage's markers give them: the grid the Owner paints whole cells for.
  private halfFor: { name: string; cells: { x: number; y: number; cell: number }[] } | null = null; // the half-cells Probe's last answer
  private areas: { x: number; y: number; x2: number; y2: number; cell: number }[] = [];
  private names: string[] = [];
  private overlays: Overlay[] = [];
  private pixels = new Map<string, MaskPixels>();
  // What a Shift-hover can take away from: the Layer's own pixels, where the screen's masks aren't the thing edited.
  taking: MaskPixels | null = null;
  private preview: { image: HTMLCanvasElement; count: number; subtract: boolean } | null = null;
  private marks: { mark: PendingMark; image: HTMLCanvasElement | null }[] = [];
  private stroke: [number, number][] | null = null;
  private draft: [number, number][] = []; // the polygon being built: nothing is recorded until it closes
  private strokeImage: HTMLCanvasElement | null = null;
  private stamped = 0; // how many of the stroke's points are on strokeImage
  private stamps = 0; // fillRects made for the stroke, and in the latest frame: what the tests count
  private frameStamps = 0;
  private cursor: CanvasPixel | null = null;
  private shift = false;
  private asked = 0;
  private timer: number | undefined;

  constructor(
    private readonly gestures: MaskGestures,
    private readonly changed: () => void,
  ) {
    window.addEventListener("keydown", this.onKey);
    window.addEventListener("keyup", this.onKey);
  }

  destroy(): void {
    window.removeEventListener("keydown", this.onKey);
    window.removeEventListener("keyup", this.onKey);
    window.clearTimeout(this.timer);
    this.asked++;
  }

  // Returns what clears the mark: the screen calls it when the action ends, whether it worked, failed or was cancelled.
  addMark(mark: PendingMark): () => void {
    const entry = { mark, image: null as HTMLCanvasElement | null };
    this.marks.push(entry);
    this.changed();
    return () => {
      this.marks = this.marks.filter((one) => one !== entry);
      this.changed();
    };
  }

  private drawMarks(context: CanvasRenderingContext2D, frame: CanvasFrame): void {
    const width = frame.width * frame.zoom;
    const height = frame.height * frame.zoom;
    for (const entry of this.marks) {
      const { mark } = entry;
      if (mark.kind === "polygon") {
        context.save();
        context.globalAlpha = 0.45;
        context.fillStyle = mark.erase ? "#ffffff" : this.colourOf(mark.mask);
        this.trace(context, frame, mark.points, true);
        context.fill();
        context.restore();
      } else if (mark.kind === "stroke") {
        if (!entry.image || entry.image.width !== frame.width || entry.image.height !== frame.height) {
          const image = document.createElement("canvas");
          image.width = frame.width;
          image.height = frame.height;
          const own = image.getContext("2d")!;
          own.fillStyle = mark.erase ? "#ffffff" : this.colourOf(mark.mask);
          let previous = mark.points[0];
          mark.points.forEach((point, index) => {
            for (const [x, y] of this.segment(previous, point, index === 0)) {
              for (let dy = -mark.radius; dy <= mark.radius; dy++) {
                const half = Math.floor(Math.sqrt(mark.radius * mark.radius - dy * dy));
                own.fillRect(x - half, y + dy, 2 * half + 1, 1);
              }
            }
            previous = point;
          });
          entry.image = image;
        }
        context.globalAlpha = 0.45;
        context.drawImage(entry.image, frame.left, frame.top, width, height);
        context.globalAlpha = 1;
      } else {
        const left = frame.left + mark.x * frame.zoom;
        const top = frame.top + mark.y * frame.zoom;
        const reach = Math.max(frame.zoom, 6);
        context.save();
        context.strokeStyle = mark.positive ? (mark.layer ? this.colourOf(mark.layer) : PREVIEW_TINT) : SUBTRACT_TINT;
        context.lineWidth = 2;
        context.setLineDash([4, 3]);
        context.strokeRect(left + frame.zoom / 2 - reach, top + frame.zoom / 2 - reach, reach * 2, reach * 2);
        context.setLineDash([]);
        context.fillStyle = context.strokeStyle;
        context.fillRect(left, top, frame.zoom, frame.zoom);
        if (mark.layer) this.text(context, `${mark.positive ? "+" : "-"} ${mark.layer}`, left + reach + frame.zoom, top, context.strokeStyle);
        context.restore();
      }
    }
  }

  // The path through the centres of the points' pixels.
  private trace(context: CanvasRenderingContext2D, frame: CanvasFrame, points: [number, number][], close: boolean): void {
    context.beginPath();
    points.forEach(([x, y], index) => {
      const at: [number, number] = [frame.left + (x + 0.5) * frame.zoom, frame.top + (y + 0.5) * frame.zoom];
      if (index === 0) context.moveTo(...at);
      else context.lineTo(...at);
    });
    if (close) context.closePath();
  }

  private drawDraft(context: CanvasRenderingContext2D, frame: CanvasFrame): void {
    const points = this.draft;
    if (points.length === 0) return;
    const colour = this.tool === "polygon-erase" ? "#ffffff" : this.colourOf(this.mask);
    const next: [number, number][] = this.cursor ? [...points, [this.cursor.x, this.cursor.y]] : points;
    context.save();
    if (next.length >= 3) {
      context.globalAlpha = 0.25;
      context.fillStyle = colour;
      this.trace(context, frame, next, true);
      context.fill();
    }
    context.globalAlpha = 1;
    context.lineWidth = 2;
    context.strokeStyle = colour;
    context.setLineDash([4, 3]);
    this.trace(context, frame, next, false);
    context.stroke();
    context.setLineDash([]);
    context.strokeStyle = "#000000";
    context.lineWidth = 1;
    const size = Math.max(frame.zoom, 6);
    points.forEach(([x, y], index) => {
      const cx = frame.left + (x + 0.5) * frame.zoom;
      const cy = frame.top + (y + 0.5) * frame.zoom;
      const half = index === 0 ? size : size / 2; // the first point is bigger: a click on it closes the polygon
      context.fillStyle = index === 0 ? "#ffffff" : colour;
      context.fillRect(cx - half / 2, cy - half / 2, half, half);
      context.strokeRect(cx - half / 2 + 0.5, cy - half / 2 + 0.5, half, half);
    });
    context.restore();
  }

  private text(context: CanvasRenderingContext2D, words: string, x: number, y: number, colour: string | CanvasGradient | CanvasPattern): void {
    context.font = "12px monospace";
    context.textBaseline = "top";
    context.fillStyle = "#000000";
    context.fillText(words, x + 1, y + 1);
    context.fillStyle = colour;
    context.fillText(words, x, y);
  }

  setMasks(masks: { name: string; pixels: MaskPixels }[]): void {
    this.names = masks.map((entry) => entry.name);
    this.pixels = new Map(masks.map((entry) => [entry.name, entry.pixels]));
    this.overlays = masks.map(({ name, pixels }, index) => {
      let count = 0;
      for (const value of pixels.set) count += value;
      const image = tinted(pixels.width, pixels.height, (x, y) => pixels.set[y * pixels.width + x] === 1, this.maskColours.get(name) ?? tintOf(index));
      return { name, image, count };
    });
  }

  setAreas(areas: { x: number; y: number; x2: number; y2: number; cell: number }[]): void {
    this.areas = areas;
  }

  // The cells of the room's areas that the picked Mask half covers, each by its top-left pixel, as the `half-cells`
  // Probe answers them: the backend counts, the screen only draws (ADR 0008).
  setHalfCells(name: string, cells: { x: number; y: number; cell: number }[]): void {
    this.halfFor = { name, cells };
  }

  private halfCovered(name: string): { x: number; y: number; cell: number }[] {
    return this.halfFor?.name === name ? this.halfFor.cells : [];
  }

  colourOf(name: string): string {
    return this.layerColours.get(name) ?? this.maskColours.get(name) ?? tintOf(Math.max(0, this.names.indexOf(name)));
  }

  setTool(tool: MaskToolName): void {
    if (this.tool !== tool) this.draft = [];
    this.tool = tool;
    this.clearPreview();
  }

  clearPreview(): void {
    window.clearTimeout(this.timer);
    this.asked++;
    if (this.preview) {
      this.preview = null;
      this.changed();
    }
  }

  // Shift picks the negative click; the preview follows it without the pointer having to move.
  private readonly onKey = (event: KeyboardEvent): void => {
    if (event.type === "keydown" && this.draft.length > 0 && this.polygonKey(event)) return;
    if (event.key !== "Shift" || this.shift === event.shiftKey) return;
    this.shift = event.shiftKey;
    if (this.cursor && this.tool === "click") this.ask(this.cursor);
    this.changed();
  };

  // Enter closes the polygon, Backspace takes off its last point, Esc drops it.
  private polygonKey(event: KeyboardEvent): boolean {
    if (!this.polygonTool() || isTyping(event.target) || event.ctrlKey || event.metaKey || event.altKey) return false;
    if (event.key === "Enter") {
      if (this.draft.length >= 3) this.close();
    } else if (event.key === "Backspace") {
      this.draft.pop();
      this.askPolygon();
    } else if (event.key === "Escape") {
      this.draft = [];
      this.clearPreview();
    } else {
      return false;
    }
    event.preventDefault();
    this.changed();
    return true;
  }

  // The pixels the polygon so far would pick, tinted as a click's preview is; an erasing one only where it takes away.
  private askPolygon(): void {
    const ask = this.gestures.polygonPreview;
    if (!ask || this.draft.length < 3) {
      this.clearPreview();
      return;
    }
    const erase = this.tool === "polygon-erase";
    const asked = ++this.asked;
    void ask(this.mask, erase, [...this.draft]).then((made) => {
      if (asked !== this.asked) return; // Another point came, or the polygon closed.
      this.preview = made ? this.previewOf(made, erase) : null;
      this.changed();
    });
  }

  private polygonTool(): boolean {
    return this.tool === "polygon" || this.tool === "polygon-erase";
  }

  private close(): void {
    const points = this.draft;
    this.draft = [];
    this.clearPreview();
    this.gestures.polygon?.(this.mask, this.tool === "polygon-erase", points);
  }

  hover(pixel: CanvasPixel | null): void {
    this.cursor = pixel;
    if (this.polygonTool()) return; // its preview follows its points, not the pointer
    if (!pixel || this.tool !== "click" || this.stroke) {
      if (this.preview) this.clearPreview();
      return;
    }
    window.clearTimeout(this.timer);
    this.timer = window.setTimeout(() => this.ask(pixel), HOVER_DELAY_MS);
  }

  private ask(pixel: CanvasPixel): void {
    if (!this.mask) return;
    const subtract = this.shift;
    const asked = ++this.asked;
    void this.gestures.preview(pixel, subtract).then((made) => {
      if (asked !== this.asked) return; // The pointer has moved on, or left.
      this.preview = made
        ? this.previewOf(made, subtract)
        : null;
      this.changed();
    });
  }

  // A Shift-click takes its segment away from the current Mask or Layer, so only the part of it that is there is tinted.
  private previewOf(made: PreviewRuns, subtract: boolean): { image: HTMLCanvasElement; count: number; subtract: boolean } {
    const canvas = document.createElement("canvas");
    canvas.width = made.width;
    canvas.height = made.height;
    const context = canvas.getContext("2d")!;
    context.fillStyle = subtract ? SUBTRACT_TINT : PREVIEW_TINT;
    if (!subtract) {
      for (const [y, x, length] of made.runs) context.fillRect(x, y, length, 1);
      return { image: canvas, count: made.pixels, subtract };
    }
    const there = this.taking ?? this.pixels.get(this.mask) ?? null;
    let count = 0;
    if (there && there.width === made.width && there.height === made.height) {
      for (const [y, x, length] of made.runs) {
        let start = -1;
        for (let at = x; at <= x + length; at++) {
          const on = at < x + length && there.set[y * there.width + at] === 1;
          if (on && start < 0) start = at;
          if (!on && start >= 0) {
            context.fillRect(start, y, at - start, 1);
            count += at - start;
            start = -1;
          }
        }
      }
    }
    return { image: canvas, count, subtract };
  }

  pointerDown(pixel: CanvasPixel): boolean {
    if (!this.mask) return false;
    if (!this.polygonTool()) this.clearPreview();
    this.strokeImage = null;
    this.stamped = 0;
    this.stamps = 0;
    this.frameStamps = 0;
    if (this.tool === "brush" || this.tool === "erase") this.stroke = [[pixel.x, pixel.y]];
    else this.stroke = null;
    this.cursor = pixel;
    return true;
  }

  pointerMove(pixel: CanvasPixel): void {
    this.cursor = pixel;
    const last = this.stroke?.at(-1);
    if (this.stroke && last && (last[0] !== pixel.x || last[1] !== pixel.y)) this.stroke.push([pixel.x, pixel.y]);
  }

  pointerUp(pixel: CanvasPixel): void {
    this.pointerMove(pixel);
    if (this.polygonTool()) {
      const first = this.draft[0];
      const last = this.draft.at(-1);
      if (first && this.draft.length >= 3 && first[0] === pixel.x && first[1] === pixel.y) this.close();
      else if (!last || last[0] !== pixel.x || last[1] !== pixel.y) {
        this.draft.push([pixel.x, pixel.y]);
        this.askPolygon();
      }
      return;
    }
    const stroke = this.stroke;
    this.stroke = null;
    this.strokeImage = null;
    if (stroke) this.gestures.stroke(this.mask, this.tool === "erase", this.radius, stroke);
    else if (this.tool === "flood" || this.tool === "click") this.gestures.point(this.tool, this.mask, pixel, !this.shift);
  }

  // The pixels from the previous point to this one, with the gap between two pointer events filled in.
  private segment(from: [number, number], point: [number, number], first: boolean): [number, number][] {
    const path: [number, number][] = [];
    const steps = Math.max(Math.abs(point[0] - from[0]), Math.abs(point[1] - from[1]), 1);
    for (let step = first ? steps : 1; step <= steps; step++) {
      path.push([
        Math.round(from[0] + ((point[0] - from[0]) * step) / steps),
        Math.round(from[1] + ((point[1] - from[1]) * step) / steps),
      ]);
    }
    return path;
  }

  // One row of the disc at a time, in pixels of the image: a stamp is 2r+1 fillRects whatever the stroke's length.
  private disc(context: CanvasRenderingContext2D, x: number, y: number): number {
    const radius = this.radius;
    let calls = 0;
    for (let dy = -radius; dy <= radius; dy++) {
      const half = Math.floor(Math.sqrt(radius * radius - dy * dy));
      context.fillRect(x - half, y + dy, 2 * half + 1, 1);
      calls++;
    }
    return calls;
  }

  // Stamps only the points the stroke has gained since the last frame onto the stroke's own canvas, at the image's
  // resolution; the frame then costs one drawImage.
  private stamp(frame: CanvasFrame, stroke: [number, number][]): number {
    if (!this.strokeImage || this.strokeImage.width !== frame.width || this.strokeImage.height !== frame.height) {
      this.strokeImage = document.createElement("canvas");
      this.strokeImage.width = frame.width;
      this.strokeImage.height = frame.height;
      this.stamped = 0;
    }
    const context = this.strokeImage.getContext("2d")!;
    context.fillStyle = this.tool === "erase" ? "#ffffff" : this.colourOf(this.mask);
    let calls = 0;
    for (let index = this.stamped; index < stroke.length; index++) {
      const point = stroke[index];
      for (const [x, y] of this.segment(stroke[index - 1] ?? point, point, index === 0)) calls += this.disc(context, x, y);
    }
    this.stamped = stroke.length;
    return calls;
  }

  draw(context: CanvasRenderingContext2D, frame: CanvasFrame): void {
    context.imageSmoothingEnabled = false;
    const width = frame.width * frame.zoom;
    const height = frame.height * frame.zoom;
    for (const overlay of this.overlays) {
      if (this.hidden.has(overlay.name)) continue;
      context.globalAlpha = overlay.name === this.mask ? this.opacity : this.opacity * 0.6;
      context.drawImage(overlay.image, frame.left, frame.top, width, height);
    }
    const half = this.areas.length > 0 ? this.halfCovered(this.mask) : [];
    for (const { x, y, cell } of half) {
      context.globalAlpha = 1;
      context.fillStyle = "#ffd40066";
      context.fillRect(frame.left + x * frame.zoom, frame.top + y * frame.zoom, cell * frame.zoom, cell * frame.zoom);
      context.strokeStyle = "#ffd400";
      context.strokeRect(frame.left + x * frame.zoom + 0.5, frame.top + y * frame.zoom + 0.5, cell * frame.zoom - 1, cell * frame.zoom - 1);
    }
    if (this.preview) {
      context.globalAlpha = Math.min(1, this.opacity + 0.2);
      context.drawImage(this.preview.image, frame.left, frame.top, width, height);
    }
    const painting = this.tool === "brush" || this.tool === "erase";
    this.drawDraft(context, frame);
    if (this.stroke) {
      context.globalAlpha = 0.6;
      this.frameStamps = this.stamp(frame, this.stroke);
      this.stamps += this.frameStamps;
      context.drawImage(this.strokeImage!, frame.left, frame.top, width, height);
    } else if (painting && this.cursor) {
      context.globalAlpha = 0.35;
      context.fillStyle = this.tool === "erase" ? "#ffffff" : this.colourOf(this.mask);
      const { x, y } = this.cursor;
      const radius = this.radius;
      for (let dy = -radius; dy <= radius; dy++) {
        const half = Math.floor(Math.sqrt(radius * radius - dy * dy));
        context.fillRect(frame.left + (x - half) * frame.zoom, frame.top + (y + dy) * frame.zoom, (2 * half + 1) * frame.zoom, frame.zoom);
      }
    }
    context.globalAlpha = 1;
    if (this.cursor && !painting) {
      context.strokeStyle = this.shift && this.tool === "click" ? SUBTRACT_TINT : "#ffffff";
      context.strokeRect(
        frame.left + this.cursor.x * frame.zoom + 0.5,
        frame.top + this.cursor.y * frame.zoom + 0.5,
        frame.zoom - 1,
        frame.zoom - 1,
      );
    }
    if (this.cursor && this.label && !painting && !this.stroke) {
      const word = `${this.shift ? "- from" : "+ into"} ${this.label}`;
      this.text(context, word, frame.left + (this.cursor.x + 1) * frame.zoom + 4, frame.top + this.cursor.y * frame.zoom, this.shift ? SUBTRACT_TINT : this.colourOf(this.label));
    }
    this.drawMarks(context, frame);
    const data = frame.element.dataset;
    data.pendingMarks = this.marks.map((entry) => entry.mark.kind).join(" ");
    data.masks = this.overlays.map((overlay) => `${overlay.name}:${overlay.count}`).join(" ");
    data.target = this.label;
    data.hiddenMasks = [...this.hidden].join(" ");
    data.halfCells = half.map((cell) => `${cell.x},${cell.y}`).join(" ");
    data.tool = this.tool;
    data.mask = this.mask;
    data.polygonPoints = String(this.draft.length);
    data.radius = String(this.radius);
    data.opacity = String(this.opacity);
    data.strokeStamps = String(this.stamps);
    data.strokeFrameStamps = String(this.frameStamps);
    data.preview = String(this.preview?.count ?? 0);
  }
}
