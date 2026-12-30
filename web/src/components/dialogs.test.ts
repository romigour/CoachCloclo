import { fireEvent, render, screen, waitFor } from "@testing-library/svelte";
import type { Component } from "svelte";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import EventDialog from "./EventDialog.svelte";
import ExportDialog from "./ExportDialog.svelte";
import GoalEditDialog from "./GoalEditDialog.svelte";
import PlanSettingsDialog from "./PlanSettingsDialog.svelte";

/** Comportement commun des fenêtres du plan (voir `lib/dialog.ts`). */

const cycle = {
  id: 1, status: "active", plan_start: "2026-11-02", end_date: "2027-03-01", sessions_per_week: 4,
  available_days: ["lundi", "mercredi", "samedi", "dimanche"], long_run_day: null, include_bike: false,
  plan_accepted: true, needs_generation: false, adjust_due: false,
};
const goal = {
  id: 3, type: "route", distance_km: 21.1, d_plus_m: 0, race_date: "2027-02-14", priority: "principal",
  target_time_s: 6000, target_source: "user", notes: null, status: "active",
};
const session = {
  id: 7, order: 1, type: "seuil", title: "Seuil 3x10", description: "", target_kind: "pace", status: "todo",
  suggested_day: "jeudi", sport: "run", scheduled_date: null, chaining_note: null, steps: [], sync_error: null,
};
const today = "2026-11-04";

const DIALOGS: [string, Component<any>, object][] = [
  ["Signaler un imprévu", EventDialog, { cycle, weeks: [], sessions: [], today }],
  ["Modifier l'objectif", GoalEditDialog, { goal, today }],
  ["Réglages du plan", PlanSettingsDialog, { cycle }],
  ["Envoyer la séance sur la montre", ExportDialog, { session, weekMonday: "2026-11-09", today }],
];

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ warnings: [] }), { status: 200 })));
});
afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
});

test.each(DIALOGS)("%s : fenêtre modale qui prend le focus, se ferme avec Échap et le rend", async (name, component, props) => {
  const opener = document.body.appendChild(document.createElement("button"));
  opener.focus();
  const onclose = vi.fn();
  const { unmount } = render(component, { ...props, onclose });
  const box = screen.getByRole("dialog", { name });
  expect(box).toHaveAttribute("aria-modal", "true");
  expect(box).toHaveFocus();
  await fireEvent.keyDown(box, { key: "Escape" });
  expect(onclose).toHaveBeenCalledTimes(1);
  unmount();
  expect(opener).toHaveFocus();
});

test("Échap ne ferme pas la fenêtre pendant l'envoi vers la montre", async () => {
  vi.stubGlobal("fetch", vi.fn((_: string, init?: RequestInit) =>
    init?.method === "POST"
      ? new Promise(() => {})
      : Promise.resolve(new Response(JSON.stringify({ warnings: [] }), { status: 200 })),
  ));
  const onclose = vi.fn();
  render(ExportDialog, { session: session as never, weekMonday: "2026-11-09", today, onclose });
  await fireEvent.click(screen.getByRole("button", { name: "Envoyer" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "Annuler" })).toBeDisabled());
  await fireEvent.keyDown(document.body, { key: "Escape" });
  expect(onclose).not.toHaveBeenCalled();
});
