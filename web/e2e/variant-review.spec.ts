// The flows of ticket 0419 (spec §11): the pending Provider calls, and the Variant review screen, standalone and as a `variant` stop of
// queue mode. The Owner's actions go with the session token in the page's address; the changes made behind it are a CLI as an agent runs it.

import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { Page } from "@playwright/test";
import { art, expect, png, test, type Studio } from "./harness";

const ROOM = "room.alley";

interface ShownVariant {
  name: string;
  verdicts: { note: string }[];
  notes: { note: string }[];
}

function shown(studio: Studio, id: string): { picked: string | null; variants: ShownVariant[] } {
  return studio.json("show", id).data as unknown as { picked: string | null; variants: ShownVariant[] };
}

// A room whose first Variant is picked and fitted (scale 2), then two newer Variants: the stops of the review. Returns [picked, first new, second new].
function roomWithNewVariants(studio: Studio): [string, string, string] {
  const id = studio.room();
  const first = studio.importVariant(id, "a.png", art(24));
  studio.kiripix("pick", id, first);
  studio.run(id);
  const second = studio.importVariant(id, "b.png", art(10));
  const third = studio.importVariant(id, "c.png", art(30));
  return [first, second, third];
}

// An agent's attached findings: one error box at 4,6 of 10 x 8 pixels, and an image.
function attachTo(studio: Studio, variant: string): void {
  writeFileSync(
    join(studio.cwd, "findings.json"),
    JSON.stringify([
      {
        code: "paint.seam",
        severity: "error",
        message: "a seam runs through the door",
        position: { x: 4, y: 6, width: 10, height: 8 },
        fix: "kiripix gen room.alley --prompt again",
      },
    ]),
  );
  studio.write("sheet.png", png(16, 16, (x, y) => ((x + y) % 2 === 0 ? [255, 0, 77, 255] : [29, 43, 83, 255])));
  studio.kiripix("attach", ROOM, variant, "findings.json", "--image", join(studio.cwd, "incoming", "sheet.png"));
}

// Queue mode, stepping forward until the Variant review is the screen (other stops of the Asset may come first).
async function openVariantStop(page: Page): Promise<void> {
  await page.getByTestId("queue-open").click();
  for (let step = 0; step < 6; step++) {
    if ((await page.getByTestId("queue-type").textContent()) === "Variant") return;
    await page.getByTestId("queue-next").click();
  }
  throw new Error("the queue has no Variant stop");
}

test("a Variant stop in queue mode opens the review: flip, wipe, game size, boxes and attached images", async ({ page, studio }) => {
  const [picked, second, third] = roomWithNewVariants(studio);
  attachTo(studio, second);
  await page.goto(studio.home);

  await openVariantStop(page);
  await expect(page.getByTestId("variant-review")).toBeVisible();
  await expect(page.getByTestId("queue-reason")).toContainText("Variant");
  await expect(page.getByTestId("vr-variant-name")).toHaveText(`Variant ${second.slice(0, 8)}`);
  // Against the picked one, which is on disk.
  await expect(page.getByTestId("vr-compare")).toHaveValue(picked);

  // The game-size view: the 96 x 64 Variant shrunk by the fit's scale 2, shown at 4x.
  await expect(page.getByTestId("vr-game-caption")).toContainText("fit scale 2");
  await expect(page.getByTestId("vr-game-caption")).toContainText("48x32 at 4x");
  const game = page.getByTestId("vr-game-top");
  await expect(game).toBeVisible();
  expect(await game.evaluate((image: HTMLImageElement) => [image.naturalWidth, image.naturalHeight])).toEqual([48, 32]);
  expect(await game.evaluate((image: HTMLImageElement) => [image.width, image.height])).toEqual([192, 128]);
  expect(await game.evaluate((image: HTMLImageElement) => getComputedStyle(image).imageRendering)).toBe("pixelated");
  const full = page.getByTestId("vr-full-top");
  expect(await full.evaluate((image: HTMLImageElement) => [image.naturalWidth, image.naturalHeight])).toEqual([96, 64]);
  expect(await full.evaluate((image: HTMLImageElement) => getComputedStyle(image).imageRendering)).toBe("pixelated");
  const zoom = Number(await page.getByTestId("vr-full").getAttribute("data-scale"));
  expect(Number.isInteger(zoom)).toBe(true);
  expect(await full.evaluate((image: HTMLImageElement) => image.width)).toBe(96 * zoom);

  // Flip on F: the earlier Variant is on top.
  await expect(page.getByTestId("vr-flip")).toHaveAttribute("aria-pressed", "false");
  const newestSrc = await full.getAttribute("src");
  await page.keyboard.press("f");
  await expect(page.getByTestId("vr-flip")).toHaveAttribute("aria-pressed", "true");
  expect(await full.getAttribute("src")).not.toBe(newestSrc);
  await page.keyboard.press("f");
  await expect(page.getByTestId("vr-flip")).toHaveAttribute("aria-pressed", "false");
  expect(await full.getAttribute("src")).toBe(newestSrc);

  // The wipe slider cuts the top image, in both panes.
  await page.getByTestId("vr-wipe").fill("40");
  await expect(full).toHaveCSS("clip-path", /inset\(0(px)? 60%/);
  await expect(game).toHaveCSS("clip-path", /inset\(0(px)? 60%/);
  await page.getByTestId("vr-wipe").fill("100");

  // Zoom is whole and the game-size view stays at 4x.
  await page.keyboard.press("z");
  const next = Number(await page.getByTestId("vr-full").getAttribute("data-scale"));
  expect(Number.isInteger(next) && next !== zoom).toBe(true);
  await expect(page.getByTestId("vr-game")).toHaveAttribute("data-scale", "4");

  // The attached finding is listed, its box drawn over the image at the zoom, and the attached image shown.
  await expect(page.getByTestId("vr-finding")).toContainText("a seam runs through the door");
  await expect(page.getByTestId("vr-finding")).toHaveAttribute("data-severity", "error");
  const box = page.getByTestId("vr-full-box");
  await expect(box).toHaveCount(1);
  const box1 = await box.evaluate((element: HTMLElement) => [element.style.left, element.style.top, element.style.width, element.style.height]);
  expect(box1).toEqual([`${4 * next}px`, `${6 * next}px`, `${10 * next}px`, `${8 * next}px`]);
  const attached = page.getByTestId("vr-attached-image");
  await expect(attached).toHaveCount(1);
  expect(await attached.evaluate((image: HTMLImageElement) => image.naturalWidth)).toBe(16);
  await page.screenshot({ path: "shots/variant-review.png" });

  // Next stop: the other new Variant, which has no finding.
  await page.keyboard.press("ArrowRight");
  await expect(page.getByTestId("vr-variant-name")).toHaveText(`Variant ${third.slice(0, 8)}`);
  await expect(page.getByTestId("vr-findings")).toHaveCount(0);
  await expect(page.getByTestId("vr-full-box")).toHaveCount(0);
});

test("space and a drag pans the full-size and the game-size view together", async ({ page, studio }) => {
  roomWithNewVariants(studio);
  await page.goto(studio.home);
  await openVariantStop(page);
  await expect(page.getByTestId("vr-game-top")).toBeVisible();
  // At the largest zoom the 96 x 64 image is wider than the pane's room for it, so there is something to pan to.
  for (let presses = 0; presses < 9 && (await page.getByTestId("vr-full").getAttribute("data-scale")) !== "16"; presses++) await page.keyboard.press("z");
  await expect(page.getByTestId("vr-full")).toHaveAttribute("data-scale", "16");
  const left = (testid: string) =>
    page.getByTestId(testid).locator(".vr-stack").evaluate((element: HTMLElement) => parseFloat(element.style.left));
  expect(await left("vr-full")).toBe(0);
  const pane = page.getByTestId("vr-full");
  const at = (await pane.boundingBox())!;
  await page.keyboard.down("Space");
  await page.mouse.move(at.x + 200, at.y + 100);
  await page.mouse.down();
  await page.mouse.move(at.x + 120, at.y + 80);
  await page.mouse.up();
  await page.keyboard.up("Space");
  expect(await left("vr-full")).toBeLessThan(0);
  expect(await left("vr-game")).toBeLessThan(0);
  // Both show the same part: 80 screen px at 16x is 5 image px, which is 2.5 game px at 4x (rounded to a screen pixel).
  expect(Math.abs(await left("vr-full"))).toBe(80);
  expect(Math.abs(await left("vr-game"))).toBe(10);
});

test("N notes, R rejects with a note and P picks: each one Command with the session token, and a verdict ends the stop", async ({ page, studio }) => {
  const [, second, third] = roomWithNewVariants(studio);
  await page.goto(studio.home);
  await openVariantStop(page);
  await expect(page.getByTestId("vr-variant-name")).toHaveText(`Variant ${second.slice(0, 8)}`);
  const waiting = Number((await page.getByTestId("queue-open").textContent())?.split("·")[1]);

  // A note keeps the Variant a stop.
  await page.keyboard.press("n");
  await page.getByTestId("vr-note-input").fill("the door is too small");
  await page.getByTestId("vr-note-input").press("Enter");
  await expect(page.getByTestId("vr-note")).toHaveText("Note: the door is too small");
  expect(shown(studio, ROOM).variants.find((one) => one.name === second)?.notes.map((one) => one.note)).toEqual(["the door is too small"]);
  await expect(page.getByTestId("queue-open")).toHaveText(`Queue · ${waiting}`);

  // A reject needs a note, ends the stop, and the verdict stays on the Variant.
  await page.keyboard.press("r");
  await expect(page.getByTestId("vr-note-send")).toBeDisabled();
  await page.getByTestId("vr-note-input").fill("wrong palette");
  await page.getByTestId("vr-note-input").press("Enter");
  await expect(page.getByTestId("queue-open")).toHaveText(`Queue · ${waiting - 1}`);
  expect(shown(studio, ROOM).variants.find((one) => one.name === second)?.verdicts.map((one) => one.note)).toEqual(["wrong palette"]);

  // The queue moves on to the other new Variant; P picks it.
  await expect(page.getByTestId("vr-variant-name")).toHaveText(`Variant ${third.slice(0, 8)}`);
  await page.keyboard.press("p");
  await expect(page.getByTestId("queue-open")).toHaveText(`Queue · ${waiting - 2}`);
  expect(shown(studio, ROOM).picked).toBe(third);
});

test("the Source screen opens the review on a Variant against the picked one, and a click on Pick picks", async ({ page, studio }) => {
  const [picked, second] = roomWithNewVariants(studio);
  await page.goto(`${studio.url}?asset=${ROOM}&stage=source${studio.home.slice(studio.url.length)}`);
  await page.getByTestId("review-open").click();
  await expect(page.getByTestId("variant-review")).toBeVisible();
  await page.getByTestId("vr-variant").selectOption(second);
  await expect(page.getByTestId("vr-compare")).toHaveValue(picked);
  await page.getByTestId("vr-pick").click();
  await expect.poll(() => shown(studio, ROOM).picked).toBe(second);
});

// A prop whose `gen` is the fake Provider, asking the Owner first.
function pendingCall(studio: Studio): void {
  const file = join(studio.cwd, "kiripix.toml");
  let text = readFileSync(file, "utf-8");
  text = text.replace(/^default = [^#\n]*?(\s*#|$)/m, (_all, tail: string) => `default = "fake"${tail}`);
  writeFileSync(file, text);
  studio.write("layout.png", png(8, 8, (x) => (x < 4 ? [0, 228, 54, 255] : [41, 173, 255, 255])));
  try {
    studio.kiripix("gen", "prop.bench", "--prompt", "a wooden bench in the rain", "--reference", join(studio.cwd, "incoming", "layout.png"));
  } catch {
    // Exit 3: the call waits for the Owner.
  }
}

test("a pending call shows its prompt, reference and estimate; Approve sends it and its Variant is reviewed with the layout reference", async ({
  page,
  segmentingStudio: studio,
}) => {
  studio.kiripix("new", "prop", "bench");
  pendingCall(studio);
  await page.goto(studio.home);

  await expect(page.getByTestId("calls-open")).toHaveText("Calls · 1");
  await page.getByTestId("calls-open").click();
  const pending = page.getByTestId("pending-call");
  await expect(pending).toHaveCount(1);
  await expect(page.getByTestId("call-prompt")).toContainText("a wooden bench in the rain");
  await expect(page.getByTestId("call-estimate")).toContainText("est. $0.04");
  await expect(page.getByTestId("call-estimate")).toContainText("left this month");
  await expect(page.getByTestId("call-size")).toContainText("1 image");
  const reference = page.getByTestId("call-input").locator("img");
  await expect(reference).toHaveCount(1);
  await expect.poll(() => reference.evaluate((image: HTMLImageElement) => image.naturalWidth)).toBe(8);
  await page.screenshot({ path: "shots/pending-calls.png" });

  await page.getByTestId("call-approve").click();
  await expect(pending).toHaveCount(0);
  await expect(page.getByTestId("calls-open")).toHaveCount(0);
  const [made] = shown(studio, "prop.bench").variants;
  expect(made).toBeTruthy();

  // The new Variant is a stop; its call's layout reference is laid over it.
  await page.getByTestId("queue-open").click();
  await expect(page.getByTestId("queue-type")).toHaveText("Variant");
  await expect(page.getByTestId("variant-review")).toBeVisible();
  await expect(page.getByTestId("vr-full-overlay")).toBeVisible();
  await expect(page.getByTestId("vr-full-overlay")).toHaveCSS("opacity", "0.4");
  await page.getByTestId("vr-opacity").fill("70");
  await expect(page.getByTestId("vr-full-overlay")).toHaveCSS("opacity", "0.7");
  await expect(page.getByTestId("vr-call")).toContainText("fake");
  await page.screenshot({ path: "shots/variant-review-reference.png" });
});

test("Reject deletes a pending call and sends nothing", async ({ page, segmentingStudio: studio }) => {
  studio.kiripix("new", "prop", "bench");
  pendingCall(studio);
  await page.goto(studio.home);
  await page.getByTestId("calls-open").click();
  await expect(page.getByTestId("pending-call")).toHaveCount(1);
  await page.getByTestId("call-reject").click();
  await expect(page.getByTestId("pending-call")).toHaveCount(0);
  await expect(page.getByText("No Provider call waits for you.")).toBeVisible();
  expect(shown(studio, "prop.bench").variants).toHaveLength(0);
});
