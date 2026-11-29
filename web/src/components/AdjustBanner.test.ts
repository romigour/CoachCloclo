import { fireEvent, render, screen, waitFor } from "@testing-library/svelte";
import { afterEach, expect, test, vi } from "vitest";
import AdjustBanner from "./AdjustBanner.svelte";
import type { Cycle } from "../lib/api";

afterEach(() => vi.unstubAllGlobals());

const pendingCycle: Cycle = {
  id: 1, status: "active", plan_start: "2026-11-02", end_date: "2027-02-07", sessions_per_week: 3,
  available_days: ["mardi", "jeudi", "samedi"], long_run_day: null, include_bike: false,
  plan_accepted: true, needs_generation: false, adjust_due: true, pending_done: 0,
};

function mock(status = 200, body: unknown = { proposal_id: 12 }) {
  let release!: () => void;
  const gate = new Promise<void>((r) => (release = r));
  const f = vi.fn(async (_url: string, _init?: RequestInit) => {
    await gate;
    return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  });
  vi.stubGlobal("fetch", f);
  return { f, release };
}

test("shown when goals changed on an accepted plan", () => {
  render(AdjustBanner, { cycle: pendingCycle });
  expect(screen.getByText("Tes objectifs ont changé")).toBeVisible();
  expect(screen.getByRole("button", { name: "Mettre à jour l'entraînement" })).toBeEnabled();
});

test.each([
  ["nothing pending", { adjust_due: false }],
  ["draft plan", { plan_accepted: false, pending_done: 2 }],
  ["plan to regenerate", { needs_generation: true, pending_done: 2 }],
])("hidden when %s", (_label, over) => {
  render(AdjustBanner, { cycle: { ...pendingCycle, ...over } });
  expect(screen.queryByLabelText("Plan à mettre à jour")).toBeNull();
});

test("hidden without a cycle", () => {
  render(AdjustBanner, { cycle: null });
  expect(screen.queryByText("Tes objectifs ont changé")).toBeNull();
});

test("the button requests one adjustment and hands over the proposal", async () => {
  const { f, release } = mock();
  const onproposal = vi.fn();
  render(AdjustBanner, { cycle: pendingCycle, onproposal });
  await fireEvent.click(screen.getByRole("button", { name: "Mettre à jour l'entraînement" }));
  expect(screen.getByText("Claude ajuste ton plan… (cela peut prendre une minute)")).toBeVisible();
  expect(screen.getByRole("button", { name: "Mettre à jour l'entraînement" })).toBeDisabled();
  release();
  await waitFor(() => expect(onproposal).toHaveBeenCalledWith(12));
  expect(f.mock.calls.map((c) => [c[0], c[1]?.method])).toEqual([["/api/cycle/adjust", "POST"]]);
});

test("an API error is shown and the button stays available", async () => {
  const { release } = mock(502, { error: "llm_unavailable", detail: "Claude indisponible" });
  const onproposal = vi.fn();
  render(AdjustBanner, { cycle: pendingCycle, onproposal });
  await fireEvent.click(screen.getByRole("button", { name: "Mettre à jour l'entraînement" }));
  release();
  await screen.findByText(/Claude indisponible/);
  expect(screen.getByRole("button", { name: "Mettre à jour l'entraînement" })).toBeEnabled();
  expect(onproposal).not.toHaveBeenCalled();
});

const doneOnly: Cycle = { ...pendingCycle, adjust_due: false, pending_done: 2 };

test("shown when attached sessions wait for analysis", () => {
  render(AdjustBanner, { cycle: doneOnly });
  expect(screen.getByText("2 séances réalisées à analyser")).toBeVisible();
  expect(screen.getByText("Lance l'analyse quand tu as fini tes rattachements.")).toBeVisible();
  expect(screen.getByRole("button", { name: "Analyser avec Claude" })).toBeEnabled();
});

test("singular for one session", () => {
  render(AdjustBanner, { cycle: { ...doneOnly, pending_done: 1 } });
  expect(screen.getByText("1 séance réalisée à analyser")).toBeVisible();
});

test("goals and sessions together: one banner, one button", () => {
  render(AdjustBanner, { cycle: { ...pendingCycle, pending_done: 1 } });
  expect(screen.getByText("Tes objectifs ont changé et 1 séance est à analyser")).toBeVisible();
  expect(screen.getByText("Lance la mise à jour quand tu as fini tes modifications.")).toBeVisible();
  expect(screen.getAllByRole("button")).toHaveLength(1);
  expect(screen.getByRole("button", { name: "Mettre à jour l'entraînement" })).toBeEnabled();
});

test("plural with goals changed", () => {
  render(AdjustBanner, { cycle: { ...pendingCycle, pending_done: 3 } });
  expect(screen.getByText("Tes objectifs ont changé et 3 séances sont à analyser")).toBeVisible();
});

test("the analyse button requests one adjustment", async () => {
  const { f, release } = mock();
  const onproposal = vi.fn();
  render(AdjustBanner, { cycle: doneOnly, onproposal });
  await fireEvent.click(screen.getByRole("button", { name: "Analyser avec Claude" }));
  release();
  await waitFor(() => expect(onproposal).toHaveBeenCalledWith(12));
  expect(f.mock.calls.map((c) => [c[0], c[1]?.method])).toEqual([["/api/cycle/adjust", "POST"]]);
});
