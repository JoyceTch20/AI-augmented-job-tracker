import { describe, expect, it } from "vitest";

import {
  FACT_FIELDS,
  factSummary,
  fromFormState,
  locationsToText,
  PREFERENCE_FIELDS,
  PROFILE_FIELDS,
  splitList,
  textToLocations,
  toFormState,
} from "./forms";

describe("form state conversions", () => {
  it("round-trips a profile, with empty fields sent as null", () => {
    const profile = {
      first_name: "Grace",
      city: "Paris",
      willing_to_relocate: false,
      relocation_regions: ["Bretagne", "Occitanie"],
      work_authorized_countries: [],
    };
    const state = toFormState(profile, PROFILE_FIELDS);
    expect(state.relocation_regions).toBe("Bretagne\nOccitanie");
    expect(state.willing_to_relocate).toBe("no");
    expect(state.headline).toBe("");

    const back = fromFormState({ ...state, headline: "  " }, PROFILE_FIELDS);
    expect(back).toMatchObject({ ...profile, headline: null, last_name: null });
  });

  it("parses numbers, multi-choices and an unanswered yes/no", () => {
    const state = toFormState({ seniority: ["senior"], salary_min: 55000 }, PREFERENCE_FIELDS);
    expect(state.salary_min).toBe("55000");
    const out = fromFormState({ ...state, salary_min: "abc", seniority: ["senior", "lead"] }, PREFERENCE_FIELDS);
    expect(out.salary_min).toBeNull();
    expect(out.seniority).toEqual(["senior", "lead"]);
    expect(fromFormState(toFormState({}, PROFILE_FIELDS), PROFILE_FIELDS).willing_to_relocate).toBeNull();
  });

  it("splits lists on lines and commas, trimmed and without duplicates", () => {
    expect(splitList(" Acme, Globex\n\nAcme \nInitech ")).toEqual(["Acme", "Globex", "Initech"]);
  });

  it("reads locations with an optional radius", () => {
    expect(textToLocations("Paris, 30\nLyon\n  \nRemote from Nantes, 15 km")).toEqual([
      { label: "Paris", radius_km: 30 },
      { label: "Lyon", radius_km: null },
      { label: "Remote from Nantes", radius_km: 15 },
    ]);
    expect(locationsToText([{ label: "Paris", radius_km: 30 }, { label: "Lyon" }])).toBe("Paris, 30\nLyon");
  });

  it("has a required field for every kind of fact", () => {
    for (const specs of Object.values(FACT_FIELDS)) expect(specs.some((s) => s.required)).toBe(true);
  });
});

describe("factSummary", () => {
  it("describes facts in one line", () => {
    expect(factSummary("experience", { title: "Engineer", company: "Acme", start_ym: "2021-01", end_ym: null })).toEqual({
      title: "Engineer — Acme",
      detail: "2021-01 – present",
    });
    expect(factSummary("language", { language: "fr", level: "C1" })).toEqual({ title: "French", detail: "C1 – advanced" });
    expect(factSummary("skill", { name: "SQL", proficiency: 4, years: 6 }).detail).toBe("level 4/5 · 6 yrs");
  });
});
