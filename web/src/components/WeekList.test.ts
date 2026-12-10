import { fireEvent, render, screen, within } from "@testing-library/svelte";
import { expect, test, vi } from "vitest";
import WeekList from "./WeekList.svelte";
import type { Goal, Session, Week } from "../lib/api";

const s = (id: number, title: string, suggested_day: Session["suggested_day"], status: Session["status"], type = "seuil"): Session => ({
  id, order: id, type, title, description: "", target_kind: "pace", status, suggested_day,
  sport: "run", scheduled_date: null, chaining_note: null, sync_error: null,
  steps: [{ kind: "active", duration_s: 1800, zone: "seuil" }],
});

const weeks: Week[] = [
  { week_index: 1, week_monday: "2026-10-26", sessions: [s(1, "Endurance 50 min", "lundi", "done", "EF")] },
  { week_index: 2, week_monday: "2026-11-02", sessions: [s(2, "VMA 6 × 1 min", "mardi", "todo", "VMA"), s(3, "Sortie longue", "dimanche", "todo", "sortie_longue")] },
  { week_index: 3, week_monday: "2026-11-09", sessions: [] },
];
const race = { id: 1, race_date: "2026-11-15" } as Goal;

test("la semaine en cours est dépliée, les autres résumées", () => {
  render(WeekList, { weeks, today: "2026-11-03", races: [race] });
  const current = screen.getByRole("region", { name: "Semaine 2" });
  expect(within(current).getByText("En cours")).toBeInTheDocument();
  expect(within(current).getByText("2 séances · 1 h 00")).toBeInTheDocument();
  expect(within(current).getByRole("button", { name: /VMA 6 × 1 min/ })).toBeInTheDocument();
  expect(within(screen.getByRole("region", { name: "Semaine 3" })).getByText("Course")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Endurance 50 min/ })).toBeNull();
});

test("toucher une semaine la déplie et replie la précédente ; une séance s'ouvre", async () => {
  const onselect = vi.fn();
  render(WeekList, { weeks, today: "2026-11-03", onselect });
  await fireEvent.click(within(screen.getByRole("region", { name: "Semaine 1" })).getByRole("button", { expanded: false }));
  expect(screen.queryByRole("button", { name: /VMA 6 × 1 min/ })).toBeNull();
  await fireEvent.click(screen.getByRole("button", { name: /Endurance 50 min/ }));
  expect(onselect).toHaveBeenCalledWith(1);
});
