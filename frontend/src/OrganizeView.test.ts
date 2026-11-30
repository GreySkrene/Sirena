import { describe, expect, it } from "vitest";
import { batchProgress, hasAnnotationChanges, localCalendarDate, splitTags, updateFromDraft, type AnnotationDraft } from "./OrganizeView";
import type { OrganizeBatch, Track } from "./types";

const track: Track = {
  id: "generation-1",
  title: "Night drive",
  sunoUrl: null,
  durationSeconds: 120,
  artist: null,
  availability: "online",
  personalRating: 3,
  types: [1],
  seededTypes: [],
  annotationRevision: 4,
  backgroundToStunner: null,
  notes: null,
  styles: ["Synth Pop"],
  inheritedStyles: [],
  effectiveStyles: ["Synth Pop"],
  primaryStyle: "Synth Pop",
  moods: ["Bright"],
  issues: [],
  sourcePlaylistIds: [],
  sourcePlaylistNames: [],
  version: null,
  versionSource: null,
  versionConfidence: null,
  versionExplanation: null,
};

const matchingDraft: AnnotationDraft = {
  personalRating: 3,
  types: [1],
  backgroundToStunner: null,
  version: "",
  notes: "",
  styles: "Synth Pop",
  primaryStyle: "synth pop",
  moods: "Bright",
  issues: "",
};

describe("Organize annotation helpers", () => {
  it("normalizes a draft into the complete autosave payload", () => {
    expect(updateFromDraft({ ...matchingDraft, styles: "Synth Pop, synth pop, Cinematic", primaryStyle: "cinematic", notes: "  memorable  " })).toEqual({
      expectedRevision: 0,
      personalRating: 3,
      types: [1],
      backgroundToStunner: null,
      version: null,
      notes: "memorable",
      styles: ["Synth Pop", "Cinematic"],
      primaryStyle: "Cinematic",
      moods: ["Bright"],
      issues: [],
    });
    expect(splitTags("Bright, bright, Driving, ")).toEqual(["Bright", "Driving"]);
  });

  it("does not mark a canonical draft dirty, but catches a value awaiting autosave", () => {
    expect(hasAnnotationChanges(track, matchingDraft)).toBe(false);
    expect(hasAnnotationChanges(track, { ...matchingDraft, notes: "Keep this one" })).toBe(true);
  });

  it("reports pending, completed, and skipped work from batch item state", () => {
    const batch = {
      id: "batch-1", mode: "balanced", size: 5, filters: null, status: "active", createdAt: null, completedAt: null,
      items: [
        { position: 0, state: "pending", generation: track },
        { position: 1, state: "completed", generation: track },
        { position: 2, state: "skipped", generation: track },
      ],
    } satisfies OrganizeBatch;
    expect(batchProgress(batch)).toEqual({ pending: 1, completed: 1, skipped: 1 });
  });

  it("uses the browser's local calendar date for the stable daily batch", () => {
    expect(localCalendarDate(new Date("2026-10-29T01:15:00.000Z"))).toMatch(/^2026-10-(28|29)$/);
  });
});
