import { render, screen, waitFor, fireEvent } from "@testing-library/svelte";
import { beforeEach, expect, test, vi } from "vitest";
import ExportDialog from "./ExportDialog.svelte";
import type { Session } from "../lib/api";

const session: Session = {
  id: 7, order: 1, type: "seuil", title: "Seuil 3x10", description: "", target_kind: "pace",
  status: "todo", suggested_day: "jeudi", sport: "run", scheduled_date: null, chaining_note: null, steps: [], sync_error: null,
};

const calls: { url: string; method: string; body?: string; headers?: Record<string, string> }[] = [];

function mockApi(routes: Record<string, unknown>) {
  calls.length = 0;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, method: init?.method ?? "GET", body: init?.body as string, headers: init?.headers as Record<string, string> });
    const key = Object.keys(routes).find((k) => url.includes(k));
    return new Response(JSON.stringify(key ? routes[key] : {}), { status: 200, headers: { "content-type": "application/json" } });
  }));
}

beforeEach(() => vi.unstubAllGlobals());

test("ExportDialog shows warning but keeps button enabled", async () => {
  mockApi({ "export-check": { warnings: ["Séance dure à moins de 48 h"] } });
  render(ExportDialog, { session, weekMonday: "2026-11-09", today: "2026-11-04" });
  expect(await screen.findByText(/48 h/)).toBeVisible();
  expect(screen.getByRole("button", { name: "Envoyer" })).toBeEnabled();
});

test("ExportDialog offers only the 7 days of the week, suggested day preselected", async () => {
  mockApi({ "export-check": { warnings: [] } });
  render(ExportDialog, { session, weekMonday: "2026-11-09", today: "2026-11-04" });
  const select = screen.getByRole("combobox") as HTMLSelectElement;
  expect(Array.from(select.options).map((o) => o.value)).toEqual([
    "2026-11-09", "2026-11-10", "2026-11-11", "2026-11-12", "2026-11-13", "2026-11-14", "2026-11-15",
  ]);
  expect(select.value).toBe("2026-11-12");
  await waitFor(() => expect(calls.some((c) => c.url.includes("date=2026-11-12"))).toBe(true));
});

test("ExportDialog re-checks on change then exports with CSRF header", async () => {
  mockApi({ "export-check": { warnings: [] }, "/export": { warnings: [] } });
  const ondone = vi.fn();
  render(ExportDialog, { session, weekMonday: "2026-11-09", today: "2026-11-04", ondone });
  await fireEvent.change(screen.getByRole("combobox"), { target: { value: "2026-11-14" } });
  await waitFor(() => expect(calls.some((c) => c.url.includes("date=2026-11-14"))).toBe(true));
  await fireEvent.click(screen.getByRole("button", { name: "Envoyer" }));
  await waitFor(() => expect(ondone).toHaveBeenCalled());
  const post = calls.find((c) => c.method === "POST")!;
  expect(post.url).toBe("/api/sessions/7/export");
  expect(JSON.parse(post.body!)).toEqual({ date: "2026-11-14", lap_manual: false });
  expect(post.headers?.["X-Coach"]).toBe("1");
});

test("a missed session preselects the suggested day, not its past scheduled date", () => {
  mockApi({ "export-check": { warnings: [] } });
  render(ExportDialog, { session: { ...session, status: "missed", scheduled_date: "2026-11-10" }, weekMonday: "2026-11-09", today: "2026-11-04" });
  expect((screen.getByRole("combobox") as HTMLSelectElement).value).toBe("2026-11-12");
});

test("ExportDialog never offers a day before today", async () => {
  mockApi({ "export-check": { warnings: [] } });
  render(ExportDialog, { session: { ...session, suggested_day: "mardi" }, weekMonday: "2026-11-09", today: "2026-11-12" });
  const select = screen.getByRole("combobox") as HTMLSelectElement;
  expect(Array.from(select.options).map((o) => o.value)).toEqual([
    "2026-11-12", "2026-11-13", "2026-11-14", "2026-11-15",
  ]);
  expect(select.value).toBe("2026-11-12");
});

test("ExportDialog on a past week offers no day and disables the action", () => {
  mockApi({ "export-check": { warnings: [] } });
  render(ExportDialog, { session, weekMonday: "2026-11-09", today: "2026-11-20", mode: "move" });
  expect(screen.queryByRole("combobox")).toBeNull();
  expect(screen.getByText(/semaine est passée/)).toBeVisible();
  expect(screen.getByRole("button", { name: "Déplacer" })).toBeDisabled();
});

const hills: Session = {
  ...session, type: "côtes", title: "Côtes courtes 10 × 45 s",
  steps: [
    { kind: "warmup", duration_s: 900, zone: "Z2" },
    { repeat: 10, steps: [{ kind: "active", duration_s: 45, zone: "Z5" }, { kind: "recovery", duration_s: 75, zone: "Z1" }] },
  ],
} as Session;
const LAP = "Lap manuel : échauffement et récups se terminent au bouton Lap";

test("ExportDialog offers lap manuel for a session with repeats", async () => {
  mockApi({ "export-check": { warnings: [] }, "/export": { warnings: [] } });
  const ondone = vi.fn();
  render(ExportDialog, { session: hills, weekMonday: "2026-11-09", today: "2026-11-04", ondone });
  const box = screen.getByRole("checkbox", { name: LAP }) as HTMLInputElement;
  expect(box.checked).toBe(false);
  await fireEvent.click(box);
  await fireEvent.click(screen.getByRole("button", { name: "Envoyer" }));
  await waitFor(() => expect(ondone).toHaveBeenCalled());
  const post = calls.find((c) => c.method === "POST")!;
  expect(JSON.parse(post.body!)).toEqual({ date: "2026-11-12", lap_manual: true });
});

test("ExportDialog hides lap manuel without repeats", () => {
  mockApi({ "export-check": { warnings: [] } });
  render(ExportDialog, { session, weekMonday: "2026-11-09", today: "2026-11-04" });
  expect(screen.queryByRole("checkbox")).toBeNull();
});

test("ExportDialog hides lap manuel when moving", () => {
  mockApi({ "export-check": { warnings: [] } });
  render(ExportDialog, { session: { ...hills, status: "exported" }, weekMonday: "2026-11-09", today: "2026-11-04", mode: "move" });
  expect(screen.queryByRole("checkbox")).toBeNull();
});

const failing = (status: number, body: object) =>
  vi.stubGlobal("fetch", vi.fn(async (_: string, init?: RequestInit) =>
    init?.method === "POST"
      ? new Response(JSON.stringify(body), { status })
      : new Response(JSON.stringify({ warnings: [] }), { status: 200 }),
  ));

test("l'échec de l'envoi s'affiche dans la fenêtre, et s'efface quand on change de jour", async () => {
  failing(409, { code: "watch_busy", detail: "Un envoi vers la montre est déjà en cours" });
  const onerror = vi.fn();
  render(ExportDialog, { session, weekMonday: "2026-11-09", today: "2026-11-04", onerror });
  await fireEvent.click(screen.getByRole("button", { name: "Envoyer" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Un envoi vers la montre est déjà en cours");
  expect(onerror).not.toHaveBeenCalled(); // pas de second bandeau derrière la fenêtre
  await fireEvent.change(screen.getByRole("combobox"), { target: { value: "2026-11-14" } });
  await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
});

test.each(["garmin_auth", "pin_required"])("%s : confié à l'application, qui demande la connexion", async (code) => {
  failing(401, { code, detail: "x" });
  const onerror = vi.fn();
  render(ExportDialog, { session, weekMonday: "2026-11-09", today: "2026-11-04", onerror });
  await fireEvent.click(screen.getByRole("button", { name: "Envoyer" }));
  await waitFor(() => expect(onerror).toHaveBeenCalledWith(expect.objectContaining({ code })));
});
