import { render, screen, waitFor, within } from "@testing-library/svelte";
import { afterEach, expect, test, vi } from "vitest";
import Proposal from "./Proposal.svelte";
import type { Change, Session, SessionSpec } from "../lib/api";
import { handOffNotice } from "../lib/notice";

afterEach(() => vi.unstubAllGlobals());

const spec = (title: string, sport?: "run" | "bike"): SessionSpec => ({
  week_index: 2, order: 1, suggested_day: "mercredi", type: "EF", target_kind: "hr", title, description: "",
  sport, steps: [],
});
const change = (op: Change["op"], session: SessionSpec | null): Change => ({
  op, session_id: op === "add" ? null : 7, session, reason: "Pour varier",
});

function mock(changes: Change[], plan: object = {}) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      const json = (b: unknown) => new Response(JSON.stringify(b), { status: 200 });
      if (url === "/api/proposals/pending")
        return json({ id: 1, created_at: "2026-11-03T08:00:00", analysis: "Analyse", changes });
      if (url === "/api/plan") return json({ cycle: null, goals: [], horizon: [], weeks: [], open_injury: null, ...plan });
      return json({});
    }),
  );
}

test("a proposed bike session shows the bike chip", async () => {
  mock([change("add", spec("Sortie vélo douce", "bike")), change("modify", spec("Footing", "run"))]);
  render(Proposal);
  await screen.findByText("Sortie vélo douce");
  expect(screen.getAllByText("Vélo")).toHaveLength(1);
});

test("a removed session shows no bike chip", async () => {
  mock([change("remove", spec("Sortie vélo douce", "bike"))]);
  render(Proposal);
  await screen.findByText("Retirée");
  expect(screen.queryByText("Vélo")).toBeNull();
});

/** Plan commençant le lundi 2 novembre 2026, avec la séance 7 en semaine 2 (du 9 au 15). */
const planWith = (session: Partial<Session>) => ({
  cycle: { plan_start: "2026-11-02" },
  weeks: [
    {
      week_index: 2, week_monday: "2026-11-09",
      sessions: [{ id: 7, title: "Footing", status: "todo", suggested_day: "mardi", scheduled_date: null, ...session }],
    },
  ],
});
const side = async (label: "AVANT" | "APRÈS") => within((await screen.findByText(label)).parentElement!);

test("une séance déplacée montre sa date avant et après", async () => {
  mock([change("modify", { ...spec("Footing"), week_index: 3, suggested_day: "jeudi" })], planWith({}));
  render(Proposal);
  expect((await side("AVANT")).getByText("mardi 10 novembre · semaine 2")).toBeInTheDocument();
  expect((await side("APRÈS")).getByText("jeudi 19 novembre · semaine 3")).toBeInTheDocument();
});

test("une séance déjà sur la montre garde sa date, même si Claude suggère un autre jour", async () => {
  mock(
    [change("modify", { ...spec("Footing"), suggested_day: "jeudi" })],
    planWith({ status: "exported", scheduled_date: "2026-11-11" }),
  );
  render(Proposal);
  expect((await side("AVANT")).getByText("mercredi 11 novembre · semaine 2")).toBeInTheDocument();
  expect((await side("APRÈS")).getByText("mercredi 11 novembre · semaine 2")).toBeInTheDocument();
});

test("séances retirée et ajoutée : la date est affichée du bon côté", async () => {
  mock([change("remove", null)], planWith({}));
  const { unmount } = render(Proposal);
  expect((await side("AVANT")).getByText("mardi 10 novembre · semaine 2")).toBeInTheDocument();
  expect((await side("APRÈS")).queryByText(/novembre/)).toBeNull();
  unmount();
  mock([change("add", spec("Côtes"))], planWith({}));
  render(Proposal);
  await screen.findByText("Côtes");
  expect((await side("AVANT")).queryByText(/novembre/)).toBeNull();
  expect((await side("APRÈS")).getByText("mercredi 11 novembre · semaine 2")).toBeInTheDocument();
});

test("affiche une seule fois l'avertissement transmis par la page Objectifs", async () => {
  mock([change("modify", spec("Footing", "run"))]);
  handOffNotice("Semi et trail sont à moins de 14 jours : le trail sera affûté.");
  const first = render(Proposal);
  expect(await screen.findByText("Semi et trail sont à moins de 14 jours : le trail sera affûté.")).toHaveAttribute(
    "role",
    "status",
  );
  first.unmount();
  render(Proposal);
  await screen.findByText("Footing");
  expect(screen.queryByText(/moins de 14 jours/)).toBeNull();
});

test("retour sur la proposition : affichée sans attendre, décision possible une fois relue", async () => {
  mock([change("modify", spec("Footing", "run"))]);
  const first = render(Proposal);
  await screen.findByText("Footing");
  first.unmount();
  const waiting: (() => void)[] = [];
  const base = vi.mocked(fetch).getMockImplementation()!;
  vi.stubGlobal("fetch", vi.fn((url: string) => new Promise<Response>((r) => waiting.push(async () => r(await base(url))))));
  render(Proposal);
  await Promise.resolve();
  expect(screen.getByText("Footing")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Accepter les changements" })).toBeDisabled();
  expect(waiting).toHaveLength(2);
  waiting.forEach((go) => go());
  await waitFor(() => expect(screen.getByRole("button", { name: "Accepter les changements" })).toBeEnabled());
});
