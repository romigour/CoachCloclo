import { expect, test } from "vitest";
import type { Shoe, ShoeActivity } from "../api";
import { addDays } from "../dates";
import { alertText, estimateText, lifetimeMonths, shoeState, shoesInsight, visibleAlerts } from "./shoes";

const TODAY = "2026-12-06";

function pair(over: Partial<Shoe>): Shoe {
  return {
    uuid: "a", name: "Hoka Speedgoat", status: "active", first_use: "2026-08-25",
    distance_m: 0, max_distance_m: 700_000, alert_hidden_level: 0, alert_hidden_max_m: null, activities: [],
    ...over,
  };
}

/** `n` sorties de `km` km, une tous les deux jours en remontant depuis aujourd'hui. */
function every2days(n: number, km: number): ShoeActivity[] {
  return Array.from({ length: n }, (_, i) => ({ date: addDays(TODAY, -2 * i), distance_m: km * 1000 })).reverse();
}

test("seuil par défaut quand Garmin n'en donne pas", () => {
  const s = shoeState(pair({ max_distance_m: null, distance_m: 100_000 }), TODAY);
  expect(s).toMatchObject({ thresholdM: 700_000, defaultThreshold: true });
  expect(shoeState(pair({ distance_m: 100_000 }), TODAY).defaultThreshold).toBe(false);
});

test("niveaux : 90 % inclus, 100 % inclus", () => {
  expect(shoeState(pair({ distance_m: 629_900 }), TODAY).level).toBe(0);
  expect(shoeState(pair({ distance_m: 630_000 }), TODAY).level).toBe(1);
  expect(shoeState(pair({ distance_m: 700_000 }), TODAY).level).toBe(2);
});

test("date estimée sur 8 semaines : 35 km/sem., 70 km restants", () => {
  const s = shoeState(pair({ distance_m: 630_000, activities: every2days(28, 10) }), TODAY);
  expect(s.rateKmWeek).toBeCloseTo(35);
  expect(s.runs).toBe(28);
  expect(s.estimate).toEqual({ kind: "date", date: "2026-12-20" });
  expect(estimateText(s.estimate)).toBe("À changer vers le 20 décembre");
});

test("échéance lointaine : en mois", () => {
  const s = shoeState(pair({ distance_m: 100_000, activities: every2days(28, 10) }), TODAY);
  expect(s.estimate).toEqual({ kind: "months", months: 4 });
  expect(estimateText(s.estimate)).toBe("Encore ~4 mois à ce rythme");
});

test("paire neuve : fenêtre de 14 jours au moins, pas assez de sorties", () => {
  const s = shoeState(pair({ first_use: "2026-12-04", distance_m: 17_088.6,
    activities: [{ date: "2026-12-06", distance_m: 17_088.6 }] }), TODAY);
  expect(s.rateKmWeek).toBeCloseTo(17.0886 / 2);
  expect(s.estimate).toEqual({ kind: "few" });
  expect(estimateText(s.estimate)).toBe("Pas assez de sorties récentes");
});

test("fenêtre de 14 jours au moins : le rythme d'une paire de 3 jours n'est pas gonflé", () => {
  const acts = [0, 1, 2].map((i) => ({ date: addDays(TODAY, -i), distance_m: 10_000 }));
  const s = shoeState(pair({ first_use: addDays(TODAY, -2), distance_m: 30_000, activities: acts }), TODAY);
  expect(s.rateKmWeek).toBeCloseTo(15);
});

test("pas utilisée depuis plus de 8 semaines", () => {
  const s = shoeState(pair({ distance_m: 300_000, activities: [{ date: "2026-10-01", distance_m: 10_000 }] }), TODAY);
  expect(s).toMatchObject({ rateKmWeek: null, estimate: { kind: "idle" } });
  expect(estimateText(s.estimate)).toBe("Pas utilisée récemment");
});

test("seuil dépassé", () => {
  const s = shoeState(pair({ distance_m: 712_000 }), TODAY);
  expect(s.estimate).toEqual({ kind: "over", overKm: 12 });
  expect(estimateText(s.estimate)).toBe("Seuil dépassé de 12 km");
});

test("alertes visibles : masquage, seuil changé, paire retirée, ordre", () => {
  const shown = visibleAlerts([
    pair({ uuid: "low", distance_m: 100_000 }),
    pair({ uuid: "masked", distance_m: 650_000, alert_hidden_level: 1, alert_hidden_max_m: 700_000 }),
    pair({ uuid: "next", distance_m: 710_000, alert_hidden_level: 1, alert_hidden_max_m: 700_000 }),
    pair({ uuid: "moved", distance_m: 640_000, alert_hidden_level: 1, alert_hidden_max_m: 600_000 }),
    pair({ uuid: "old", status: "retired", distance_m: 900_000 }),
  ], TODAY);
  expect(shown.map((a) => a.shoe.uuid)).toEqual(["next", "moved"]);
});

test("masquage sans seuil Garmin : deux seuils absents comptent comme égaux", () => {
  const masked = pair({ max_distance_m: null, distance_m: 650_000, alert_hidden_level: 1, alert_hidden_max_m: null });
  expect(visibleAlerts([masked], TODAY)).toEqual([]);
});

test("textes du bandeau", () => {
  const one = pair({ name: "Nike Pegasus 41", distance_m: 630_000, activities: every2days(28, 10) });
  expect(alertText(one, shoeState(one, TODAY)))
    .toBe("Tes Nike Pegasus 41 : 630 / 700 km. À ce rythme, à changer vers le 20 décembre.");
  const few = pair({ name: "Nike Pegasus 41", distance_m: 640_000 });
  expect(alertText(few, shoeState(few, TODAY))).toBe("Tes Nike Pegasus 41 : 640 / 700 km.");
  const over = pair({ name: "Nike Pegasus 41", distance_m: 712_000 });
  expect(alertText(over, shoeState(over, TODAY))).toBe(
    "Tes Nike Pegasus 41 ont dépassé leur seuil : 712 / 700 km. Pense à les changer, puis à les retirer dans Garmin Connect.");
});

test("durée de vie d'une paire retirée", () => {
  expect(lifetimeMonths(pair({ status: "retired", first_use: "2025-01-10",
    activities: [{ date: "2025-10-10", distance_m: 1 }] }))).toBe(9);
  expect(lifetimeMonths(pair({ status: "retired", first_use: null,
    activities: [{ date: "2025-01-10", distance_m: 1 }, { date: "2025-10-10", distance_m: 1 }] }))).toBe(9);
  expect(lifetimeMonths(pair({ status: "retired", first_use: null, activities: [] }))).toBeNull();
});

test("phrase d'interprétation", () => {
  const worn = pair({ name: "Nike Pegasus 41", distance_m: 630_000, activities: every2days(28, 10) });
  const fine = pair({ uuid: "b", distance_m: 100_000 });
  const over = pair({ uuid: "c", name: "Hoka Speedgoat", distance_m: 712_000 });
  const st = (p: Shoe) => ({ shoe: p, state: shoeState(p, TODAY) });
  expect(shoesInsight([st(fine), st(worn)])).toBe("Tes Nike Pegasus 41 arrivent en fin de vie : à changer vers le 20 décembre.");
  expect(shoesInsight([st(worn), st(over)])).toBe("Tes Hoka Speedgoat ont dépassé leur seuil : pense à les changer.");
  expect(shoesInsight([st(pair({ distance_m: 640_000 }))])).toBe("Tes Hoka Speedgoat arrivent en fin de vie.");
  expect(shoesInsight([st(fine)])).toBe("Aucune paire n'approche de son seuil.");
  expect(shoesInsight([])).toBeNull();
});
