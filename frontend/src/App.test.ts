import { afterEach, describe, expect, it, vi } from "vitest";
import { appendStyleValue, clampPlaybackPosition, distinctTrackCount, findPlayableQueueIndex, readSnapshot, readWorkspaceView, refreshKnownTracks } from "./App";
import type { Track } from "./types";

const storageKey = "amadeus.player.v1";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("readSnapshot", () => {
  it("rejects malformed tracks and clamps persisted player state", () => {
    const getItem = vi.fn().mockReturnValue(JSON.stringify({
      queue: [{
        id: "valid",
        title: "Valid",
        availability: "online",
        durationSeconds: 125.5,
        personalRating: 4,
        backgroundToStunner: 6,
        sourcePlaylistIds: ["playlist-1"],
        sourcePlaylistNames: ["Favorites"],
      }, { title: "missing id" }],
      history: [{ id: "history", available: false }, null],
      currentIndex: 8,
      volume: 5,
      repeat: "one",
      shuffle: "true",
    }));
    vi.stubGlobal("localStorage", { getItem });

    expect(readSnapshot()).toEqual(expect.objectContaining({
      queue: [expect.objectContaining({
        id: "valid",
        availability: "online",
        durationSeconds: 125.5,
        personalRating: 4,
        backgroundToStunner: 6,
        sourcePlaylistIds: ["playlist-1"],
        sourcePlaylistNames: ["Favorites"],
      })],
      history: [expect.objectContaining({ id: "history", availability: "offline" })],
      currentIndex: -1,
      position: 0,
      volume: 1,
      repeat: "one",
      shuffle: false,
    }));
    expect(getItem).toHaveBeenCalledWith(storageKey);
  });

  it("restores the current position without allowing an immediate end-of-track seek", () => {
    vi.stubGlobal("localStorage", { getItem: vi.fn().mockReturnValue(JSON.stringify({
      queue: [{ id: "valid", durationSeconds: 120, available: true }],
      currentIndex: 0,
      position: 999,
    })) });

    expect(readSnapshot()).toMatchObject({ currentIndex: 0, position: 119.9 });
    expect(clampPlaybackPosition(-4, 120)).toBe(0);
    expect(clampPlaybackPosition(44, null)).toBe(44);
  });
});

describe("readWorkspaceView", () => {
  it("restores only known workspace tabs and otherwise falls back to Library", () => {
    const getItem = vi.fn().mockReturnValueOnce("daily").mockReturnValueOnce("settings").mockReturnValueOnce("unknown").mockImplementationOnce(() => { throw new Error("storage blocked"); });
    vi.stubGlobal("localStorage", { getItem });

    expect(readWorkspaceView()).toBe("daily");
    expect(readWorkspaceView()).toBe("settings");
    expect(readWorkspaceView()).toBe("library");
    expect(readWorkspaceView()).toBe("library");
  });
});

function track(id: string, availability: Track["availability"]): Track {
  return {
    id,
    title: id,
    sunoUrl: null,
    durationSeconds: 100,
    artist: null,
    availability,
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
}

describe("playable queue navigation", () => {
  it("refreshes restored queue metadata from the current catalog", () => {
    const restored = track("one", "online");
    const catalog = { ...restored, sunoUrl: "https://suno.com/song/158cbce0-307d-44b7-a103-fc4f0a5bf61b" };
    expect(refreshKnownTracks([restored], [catalog])).toEqual([catalog]);
  });

  it("uses distinct generations for the library total instead of playlist memberships", () => {
    expect(distinctTrackCount([track("one", "online"), track("one", "online"), track("two", "online")])).toBe(2);
  });

  it("skips offline tracks in sequential, wrapped, and shuffled navigation", () => {
    const queue = [track("offline", "offline"), track("ready", "online"), track("missing", "missing"), track("other", "online")];
    expect(findPlayableQueueIndex(queue, 1, 1, "off", false)).toBe(3);
    expect(findPlayableQueueIndex(queue, 3, 1, "all", false)).toBe(1);
    expect(findPlayableQueueIndex(queue, 1, -1, "all", false)).toBe(3);
    expect(findPlayableQueueIndex(queue, 1, 1, "off", true, () => 0)).toBe(3);
  });

  it("stops rather than selecting an offline track when no playable next item exists", () => {
    const queue = [track("ready", "online"), track("offline", "offline")];
    expect(findPlayableQueueIndex(queue, 0, 1, "off", false)).toBe(-1);
  });
});

describe("style quick add", () => {
  it("keeps the first spelling of a style when a quick-add value differs only by case", () => {
    expect(appendStyleValue(["Epic", "rock"], "ROCK")).toEqual(["Epic", "rock"]);
  });
});
