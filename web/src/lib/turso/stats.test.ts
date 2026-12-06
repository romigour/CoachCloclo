import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it, vi } from "vitest";
import { toApiError, type Db } from "./db";
import { loadFixtureDb } from "./testing";
import { statsActivities, statsRecords, statsShoes } from "./stats";

const expected = JSON.parse(
  readFileSync(resolve(process.cwd(), "src/lib/turso/__fixtures__/expected.json"), "utf8"),
) as Record<string, any>;

describe.each(["active", "between"] as const)("statistiques (%s)", (s) => {
  it("activités", async () => {
    expect(await statsActivities(await loadFixtureDb(s))).toEqual(expected[s].stats_activities);
  });
  it("records", async () => {
    expect(await statsRecords(await loadFixtureDb(s))).toEqual(expected[s].stats_records);
  });
  it("chaussures", async () => {
    expect(await statsShoes(await loadFixtureDb(s))).toEqual(expected[s].stats_shoes);
  });
});

it("chaussures : base sans tables (schéma 6), liste vide sans erreur", async () => {
  const raw = await loadFixtureDb("active");
  await raw.execute("DROP TABLE shoeactivity");
  await raw.execute("DROP TABLE shoe");
  // erreurs converties comme dans `openDb` (« no such table » → schema_outdated)
  const db: Db = {
    async execute(stmt) {
      try {
        return await raw.execute(stmt);
      } catch (e) {
        throw toApiError(e);
      }
    },
  };
  expect(await statsShoes(db)).toEqual({ shoes: [] });
});

describe("statsActivities, JSON brut hostile", () => {
  it("raw_json invalide : champs extraits à null, la requête réussit", async () => {
    const { activities } = await statsActivities(await loadFixtureDb("active"));
    const a = activities.find((x) => x.garmin_id === 9003)!;
    expect(a).toMatchObject({ start: null, name: null, max_hr: null, vo2max: null, hr_zones_s: null });
  });
  it("maxHR booléen et vO2MaxValue chaîne : null", async () => {
    const { activities } = await statsActivities(await loadFixtureDb("active"));
    const a = activities.find((x) => x.garmin_id === 9004)!;
    expect(a.max_hr).toBeNull();
    expect(a.vo2max).toBeNull();
  });
  it("calories : totales et actives (sans le métabolisme de base)", async () => {
    const { activities } = await statsActivities(await loadFixtureDb("active"));
    expect(activities.find((x) => x.garmin_id === 9001)).toMatchObject({ calories: 520, active_calories: 440 });
    expect(activities.find((x) => x.garmin_id === 9002)).toMatchObject({ calories: 300, active_calories: null });
    expect(activities.find((x) => x.garmin_id === 9004)).toMatchObject({ calories: null, active_calories: null });
  });
  it("ne lit jamais raw_json entier", async () => {
    const db = await loadFixtureDb("active");
    const spy = vi.spyOn(db, "execute");
    await statsActivities(db);
    expect(spy).toHaveBeenCalledTimes(1);
    const arg = spy.mock.calls[0][0];
    const sql = typeof arg === "string" ? arg : arg.sql;
    expect(sql).not.toMatch(/SELECT\s+\*/i);
    for (const r of (await spy.mock.results[0].value).rows) expect(r).not.toHaveProperty("raw_json");
  });
});
