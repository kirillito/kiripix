// The flow of ticket 0417 (spec §6.1): a Marker's Remove button on the place screen records one `remove` Decision, the
// Marker leaves the list, and Ctrl+Z brings it back.

import { art, expect, test } from "./harness";

const ROOM = "room.rm";

test("Remove records one remove Decision, the Marker leaves the list, and undo brings it back", async ({ page, studio }) => {
  studio.kiripix("new", "room", "rm", "--view", "top");
  studio.kiripix("set", ROOM, "brief", "width=48", "height=32");
  studio.kiripix("set", ROOM, "fit", "scale=2");
  studio.kiripix("pick", ROOM, studio.importVariant(ROOM, "a.png", art(24)));
  studio.run(ROOM);
  for (const id of ["light.a", "light.b"]) {
    const marker = { id, type: "light", x: 10, y: 10, colour: "#FFFFFF", radius: 8, energy: 1 };
    studio.kiripix("decide", ROOM, "place", "--decision", JSON.stringify({ decision: "marker", data: marker }));
  }

  await page.goto(studio.home);
  await page.getByTestId(`asset-${ROOM}`).click();
  await page.getByTestId("stage-place").click();
  await expect(page.getByTestId("canvas")).toHaveAttribute("data-loaded", "48x32");
  await expect(page.getByTestId("marker-light.a")).toBeVisible();

  await page.getByTestId("marker-remove-light.a").click();

  await expect(page.getByTestId("decision-count")).toHaveText("3 Decision(s)");
  await expect(page.getByTestId("marker-light.a")).toHaveCount(0);
  await expect(page.getByTestId("marker-light.b")).toBeVisible();
  const stages = studio.json("show", ROOM).data.stages as { stage: string; decisions: { name: string; data: Record<string, unknown> }[] }[];
  expect(stages.find((entry) => entry.stage === "place")!.decisions.at(-1)).toMatchObject({ name: "remove", data: { id: "light.a" } });

  await page.getByTestId("stage-title").click(); // off the canvas and out of any field, so the key is the undo
  await page.keyboard.press("Control+z");
  await expect(page.getByTestId("marker-light.a")).toBeVisible();
});
