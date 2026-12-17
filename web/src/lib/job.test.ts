import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { JobState } from "./api";
import { JobTracker } from "./job.svelte";

type Req = { km: number };
type Res = { name: string };

const state = (id: string, status: JobState["status"], result: Res | null = null): JobState<Res> => ({
  id, status, stage: null, detail: null, error: null, result, ways: false,
});
const running = (id: string) => state(id, "running");
const done = (id: string, name = id) => state(id, "done", { name });

/** Réponses successives de chaque tâche (la dernière est répétée) ; un nombre = statut d'erreur HTTP. */
let replies: Record<string, (JobState<Res> | number | Promise<JobState<Res>>)[]>;
let asked: string[];
let started: Req[];
let ids: string[];

beforeEach(() => {
  vi.useFakeTimers();
  sessionStorage.clear();
  replies = {};
  asked = [];
  started = [];
  ids = ["j1", "j2", "j3"];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const id = url.split("/").at(-1)!;
    asked.push(id);
    const list = replies[id] ?? [404];
    const next = await (list.length > 1 ? list.shift()! : list[0]);
    if (typeof next === "number") return new Response(JSON.stringify({ code: "x", detail: "panne" }), { status: next });
    return new Response(JSON.stringify(next));
  }));
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const flush = () => vi.advanceTimersByTimeAsync(0);
const second = () => vi.advanceTimersByTimeAsync(1000);
function tracker(key = "parcours", ondone?: (job: JobState<Res>) => void) {
  const start = async (req: Req) => {
    started.push(req);
    return { id: ids.shift()! };
  };
  return new JobTracker<Req, Res>({ key, start, ondone });
}

test("suit une tâche jusqu'à son résultat", async () => {
  replies.j1 = [running("j1"), running("j1"), done("j1")];
  const ended = vi.fn();
  const t = tracker("parcours", ended);
  void t.launch({ km: 8 });
  expect(t.running).toBe(true);
  expect(t.request).toEqual({ km: 8 });
  await flush();
  expect(t.job?.status).toBe("running");
  await second();
  expect(ended).not.toHaveBeenCalled();
  await second();
  expect(t.running).toBe(false);
  expect(t.job?.result).toEqual({ name: "j1" });
  expect(ended).toHaveBeenCalledOnce();
  await second();
  expect(asked).toEqual(["j1", "j1", "j1"]); // plus rien à demander
});

test("deux suivis gardent chacun leur tâche et leur demande", async () => {
  replies = { j1: [done("j1")], j2: [done("j2")] };
  await tracker("parcours").launch({ km: 8 });
  await tracker("parcours.climbs").launch({ km: 5 });
  expect(sessionStorage.getItem("parcours.job")).toBe("j1");
  expect(sessionStorage.getItem("parcours.climbs.job")).toBe("j2");
  const [loops, climbs] = [tracker("parcours"), tracker("parcours.climbs")];
  loops.resume();
  climbs.resume();
  await flush();
  expect([loops.job?.id, loops.request]).toEqual(["j1", { km: 8 }]);
  expect([climbs.job?.id, climbs.request]).toEqual(["j2", { km: 5 }]);
  expect(started).toHaveLength(2); // reprises, pas relancées
});

test("rien de mémorisé : la reprise ne demande rien", async () => {
  const t = tracker();
  t.resume();
  await flush();
  expect(asked).toEqual([]);
  expect(t.running).toBe(false);
});

test("panne passagère : deux reprises, puis erreur", async () => {
  replies.j1 = [running("j1"), 502, 502, running("j1"), 502, 502, 502];
  const t = tracker();
  void t.launch({ km: 8 });
  await flush();
  await second();
  await second();
  await second();
  expect(t.job?.status).toBe("running");
  expect(t.error).toBeNull();
  await second();
  await second();
  expect(t.error).toBeNull();
  await second();
  expect(t.error).toBeInstanceOf(Error);
  expect(t.job).toBeNull();
  expect(sessionStorage.getItem("parcours.job")).toBe("j1"); // elle tourne peut-être encore
});

test("tâche inconnue à la reprise : oubliée sans message", async () => {
  sessionStorage.setItem("parcours.job", "parti");
  sessionStorage.setItem("parcours.request", JSON.stringify({ km: 8 }));
  const t = tracker();
  t.resume();
  await flush();
  expect([t.job, t.error]).toEqual([null, null]);
  expect(sessionStorage.length).toBe(0);
});

test("tâche inconnue pendant le suivi : signalée", async () => {
  replies.j1 = [running("j1"), 404];
  const t = tracker();
  void t.launch({ km: 8 });
  await flush();
  await second();
  expect(t.error).toBeInstanceOf(Error);
  expect(t.running).toBe(false);
});

test("tâche annulée par une autre recherche : le suivi s'arrête", async () => {
  replies.j1 = [running("j1"), state("j1", "cancelled")];
  const t = tracker();
  void t.launch({ km: 8 });
  await flush();
  await second();
  expect(t.job?.status).toBe("cancelled");
  expect(t.running).toBe(false);
  await second();
  expect(asked).toHaveLength(2);
});

test("réponse d'une tâche remplacée : ignorée", async () => {
  let late!: (s: JobState<Res>) => void;
  replies = { j1: [new Promise((r) => (late = r))], j2: [done("j2")] };
  const t = tracker();
  void t.launch({ km: 8 });
  await flush();
  void t.launch({ km: 12 });
  await flush();
  late(done("j1"));
  await flush();
  expect(t.job?.id).toBe("j2");
  expect(t.request).toEqual({ km: 12 });
});

test("lancement refusé : erreur, et la tâche précédente n'est plus suivie", async () => {
  const t = new JobTracker<Req, Res>({ key: "parcours", start: () => Promise.reject(new Error("refusé")) });
  await t.launch({ km: 8 });
  expect((t.error as Error).message).toBe("refusé");
  expect(t.running).toBe(false);
});

test("page fermée : plus de lecture", async () => {
  replies.j1 = [running("j1")];
  const t = tracker();
  void t.launch({ km: 8 });
  await flush();
  t.destroy();
  await second();
  expect(asked).toHaveLength(1);
});
