// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { OrganizeView, TEXT_AUTOSAVE_IDLE_MS } from "./OrganizeView";
import type { OrganizeBatch, Track } from "./types";

const track: Track = {
  id: "daily-track",
  title: "Daily light",
  sunoUrl: null,
  durationSeconds: 120,
  artist: null,
  availability: "online",
  personalRating: null,
  types: [],
  seededTypes: [],
  annotationRevision: 0,
  backgroundToStunner: null,
  notes: null,
  styles: [],
  inheritedStyles: [],
  effectiveStyles: [],
  primaryStyle: null,
  moods: [],
  issues: [],
  sourcePlaylistIds: [],
  sourcePlaylistNames: [],
  version: null,
  versionSource: null,
  versionConfidence: null,
  versionExplanation: null,
};

const batch: OrganizeBatch = {
  id: "daily-batch",
  mode: "balanced",
  size: 10,
  filters: { },
  status: "active",
  createdAt: null,
  completedAt: null,
  items: [{ position: 0, state: "pending", generation: track }],
};

const api = vi.hoisted(() => ({
  createOrganizeBatch: vi.fn(),
  getAnnotationHistory: vi.fn().mockResolvedValue([]),
  getDailyTen: vi.fn(),
  getOrganizeBatch: vi.fn(),
  undoLatestAnnotation: vi.fn(),
  updateGeneration: vi.fn(),
  updateOrganizeBatchItem: vi.fn(),
}));

vi.mock("./api", () => ({
  ApiError: class ApiError extends Error { constructor(message: string, readonly status: number) { super(message); } },
  ...api,
}));

function renderDaily() {
  return render(<OrganizeView active variant="daily" onPlay={vi.fn()} onTrackUpdated={vi.fn()} />);
}

describe("Organize annotation save timing", () => {
  beforeEach(() => {
    api.getDailyTen.mockReset().mockResolvedValue(batch);
    api.updateGeneration.mockReset().mockImplementation(async (_id: string, update: Record<string, unknown>) => ({
      ...track,
      annotationRevision: 1,
      personalRating: update.personalRating ?? track.personalRating,
      backgroundToStunner: update.backgroundToStunner ?? track.backgroundToStunner,
      version: update.version ?? track.version,
      notes: update.notes ?? track.notes,
      styles: update.styles ?? track.styles,
      primaryStyle: update.primaryStyle ?? track.primaryStyle,
      moods: update.moods ?? track.moods,
      issues: update.issues ?? track.issues,
      types: update.types ?? track.types,
    }));
  });

  afterEach(() => {
    vi.useRealTimers();
    cleanup();
  });

  it("waits for text entry to become idle and saves only the final styles value", async () => {
    renderDaily();
    const styles = await screen.findByPlaceholderText("e.g. Synth Pop, Cinematic");
    vi.useFakeTimers();

    fireEvent.change(styles, { target: { value: "Synth" } });
    await act(async () => { await vi.advanceTimersByTimeAsync(TEXT_AUTOSAVE_IDLE_MS - 1); });
    expect(api.updateGeneration).not.toHaveBeenCalled();

    fireEvent.change(styles, { target: { value: "Synth Pop, Cinematic" } });
    await act(async () => { await vi.advanceTimersByTimeAsync(TEXT_AUTOSAVE_IDLE_MS - 1); });
    expect(api.updateGeneration).not.toHaveBeenCalled();

    await act(async () => { await vi.advanceTimersByTimeAsync(1); });
    expect(api.updateGeneration).toHaveBeenCalledTimes(1);
    expect(api.updateGeneration).toHaveBeenCalledWith("daily-track", expect.objectContaining({
      expectedRevision: 0,
      styles: ["Synth Pop", "Cinematic"],
    }));
  });

  it("saves a discrete Background-to-Stunner selection immediately", async () => {
    renderDaily();
    const stunner = await screen.findByRole("combobox", { name: "Background-to-Stunner" });

    fireEvent.change(stunner, { target: { value: "5" } });
    await waitFor(() => expect(api.updateGeneration).toHaveBeenCalledWith("daily-track", expect.objectContaining({
      expectedRevision: 0,
      backgroundToStunner: 5,
    })));
  });

  it("saves a Suno version selection immediately", async () => {
    renderDaily();
    const version = await screen.findByRole("combobox", { name: "Suno version" });

    fireEvent.change(version, { target: { value: "v5.5" } });
    await waitFor(() => expect(api.updateGeneration).toHaveBeenCalledWith("daily-track", expect.objectContaining({
      expectedRevision: 0,
      version: "v5.5",
    })));
  });
});
