import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { MatchBreakdown } from "@/components/jobs/match-panel";
import { groupSkills, scoreText, scoreTone, type Match, type SkillMatch } from "@/lib/api/matching";

const skill = (over: Partial<SkillMatch>): SkillMatch => ({
  requirement: "Python",
  importance: "required",
  status: "matched",
  via: null,
  evidence_fact_ids: ["f1"],
  ...over,
});

const match = (over: Partial<Match>): Match => ({
  job_id: "j1",
  score: 78,
  confidence: 0.8,
  confidence_label: "high",
  preset: "balanced",
  explanation: "Strong skills match: 3 of 4 required skills.",
  strengths: [],
  weaknesses: [],
  not_counted: ["Industry"],
  dimensions: [
    { dimension: "skills", label: "Skills", value: 0.75, weight: 35, rationale: "3 of 4 required skills." },
    { dimension: "industry", label: "Industry", value: null, weight: 5, rationale: "Not known." },
  ],
  skills: [
    skill({ requirement: "Kafka", importance: "preferred", status: "missing", evidence_fact_ids: [] }),
    skill({ requirement: "SQL", status: "transferable", via: "PostgreSQL" }),
    skill({}),
  ],
  eligibility: [{ code: "language", severity: "warning", message: "The job asks for fluent German." }],
  requirements: {
    min_years: 3,
    degree_level: null,
    degree_mandatory: false,
    languages: [],
    work_permit_required: false,
    contract: null,
    seniority: null,
    country: "DE",
  },
  computed_at: "2026-12-08T10:00:00Z",
  ...over,
});

describe("score wording", () => {
  it("says compatible, flags low confidence and hides missing scores", () => {
    expect(scoreText(78.4, 0.9)).toBe("78% compatible");
    expect(scoreText(40, 0.3)).toBe("40% compatible (low confidence)");
    expect(scoreText(null, null)).toBeNull();
    expect([scoreTone(80), scoreTone(60), scoreTone(20), scoreTone(null)]).toEqual(["ok", "info", "warn", "neutral"]);
  });

  it("groups skills by importance, strongest first", () => {
    const groups = groupSkills(match({}).skills);
    expect(groups.required.map((s) => s.requirement)).toEqual(["Python", "SQL"]);
    expect(groups.preferred.map((s) => s.requirement)).toEqual(["Kafka"]);
  });
});

describe("MatchBreakdown", () => {
  it("shows the score, the checks, the skills and why", () => {
    render(<MatchBreakdown match={match({})} />);
    expect(screen.getByText("78%")).toBeInTheDocument();
    expect(screen.getByText(/compatible with your profile/)).toBeInTheDocument();
    expect(screen.getByText(/fluent German/)).toBeInTheDocument();
    expect(screen.getByText(/do not change the score/)).toBeInTheDocument();
    expect(screen.getByText(/SQL \(you have PostgreSQL\)/)).toBeInTheDocument();
    expect(screen.getByText("Nice to have")).toBeInTheDocument();
    expect(screen.getByText(/not a chance of being hired/)).toBeInTheDocument();
    expect(screen.getByText(/Not counted because it is unknown: Industry/)).toBeInTheDocument();
    expect(screen.getByRole("meter", { name: "Skills" })).toHaveAttribute("aria-valuenow", "75");
  });

  it("explains how to get a score when the profile is empty", () => {
    render(<MatchBreakdown match={match({ score: null, skills: [], dimensions: [], eligibility: [] })} />);
    expect(screen.getByText("Not scored yet")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "your profile" })).toHaveAttribute("href", "/profile");
    expect(screen.queryByText(/% compatible/)).not.toBeInTheDocument();
  });
});
