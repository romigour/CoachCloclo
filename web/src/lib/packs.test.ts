import { describe, expect, it } from "vitest";
import type { PackView } from "./api";
import { byTab, fmtCentre, fmtTaille, slugNom, STATUS_LABEL, tailleEstimee } from "./packs";

const pack = (id: string, status: PackView["status"]): PackView => ({
  id, nom: id, bbox: [0, 0, 1, 1], centre: [0.5, 0.5], cote_km: 30, taille: 1, cree_le: "2026-01-01", status, refuse: false, installe: true,
});

describe("slugNom", () => {
  it("retire accents et tirets", () => {
    expect(slugNom("Saint-Dié-des-Vosges")).toBe("saint-die-des-vosges");
    expect(slugNom("Épinal (88)")).toBe("epinal-88");
  });
  it("limite à 40 caractères", () => {
    expect(slugNom("a".repeat(60)).length).toBe(40);
  });
});

describe("formats", () => {
  it("fmtTaille", () => expect(fmtTaille(23765536)).toBe("23,8 Mo"));
  it("fmtCentre", () => {
    expect(fmtCentre([48.6921, 6.1844])).toBe("48,69° N · 6,18° E");
    expect(fmtCentre([-33.9, -70.6])).toBe("33,90° S · 70,60° O");
  });
  it("tailleEstimee", () => {
    expect(tailleEstimee(20)).toBe("≈ 11 Mo");
    expect(tailleEstimee(30)).toBe("≈ 24 Mo");
    expect(tailleEstimee(40)).toBe("≈ 42 Mo");
  });
  it("STATUS_LABEL", () => {
    expect(STATUS_LABEL.installed).toBe("À jour");
    expect(STATUS_LABEL.local).toBe("Local · non publié");
  });
});

describe("byTab", () => {
  it("répartit chaque statut", () => {
    const t = byTab([pack("a", "installed"), pack("b", "update"), pack("c", "available"), pack("d", "local"), pack("e", "published")]);
    expect(t.installes.map((p) => p.id)).toEqual(["a", "b"]);
    expect(t.disponibles.map((p) => p.id)).toEqual(["c"]);
    expect(t.mesPacks.map((p) => p.id)).toEqual(["d", "e"]);
  });
  it("shows installed packs when catalogue is empty", () => {
    const t = byTab([pack("a", "installed"), pack("b", "update")]);
    expect(t.disponibles).toEqual([]);
    expect(t.installes).toHaveLength(2);
  });
});
