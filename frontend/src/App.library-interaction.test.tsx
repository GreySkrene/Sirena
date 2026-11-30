// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { App } from "./App";
import type { Track } from "./types";

const testData = vi.hoisted(() => ({ tracks: [
  {
    id: "track-one",
    title: "First Light",
    sunoUrl: null,
    durationSeconds: 152,
    artist: "Sirena",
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
  },
  {
    id: "track-two",
    title: "Second Horizon",
    sunoUrl: "https://suno.com/song/158cbce0-307d-44b7-a103-fc4f0a5bf61b",
    durationSeconds: 188,
    artist: "Sirena",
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
  },
] as Track[], playlists: [{ id: "playlist-1", name: "Big songs", trackCount: 2, localFolder: "big-songs", sunoUrl: null, styles: [], styleAssignments: [], styleRevision: 0 }], getGenerations: vi.fn(), getSourcePlaylists: vi.fn(), updateGeneration: vi.fn(), updateSourcePlaylistStyles: vi.fn() }));

vi.mock("./AuthGate", () => ({
  AuthGate: ({ children }: { children: (props: { onLogout: () => Promise<void>; lanAuthenticationEnabled: boolean }) => unknown }) => children({
    onLogout: async () => {},
    lanAuthenticationEnabled: false,
  }),
}));

vi.mock("./api", () => ({
  ApiError: class ApiError extends Error {
    constructor(message: string, readonly status: number) {
      super(message);
    }
  },
  createDurabilitySnapshot: vi.fn(),
  getDurability: vi.fn().mockResolvedValue({ backupRetentionCount: 0, latestBackup: null, latestExport: null }),
  getGenerations: testData.getGenerations,
  getHealth: vi.fn().mockResolvedValue(true),
  getSourcePlaylists: testData.getSourcePlaylists,
  normalizeTrack: (track: Track) => track,
  streamUrl: (id: string) => `/api/generations/${id}/stream`,
  updateGeneration: testData.updateGeneration,
  updateSourcePlaylistStyles: testData.updateSourcePlaylistStyles,
}));

vi.mock("./OrganizeView", () => ({ OrganizeView: () => null }));
vi.mock("./CollectionsView", () => ({ CollectionsView: () => null }));
vi.mock("./ExploreView", () => ({
  ExploreView: () => null,
  STARTER_STYLES: ["Epic", "Rock", "Sweet / Melodic", "EDM", "Calm / Ambient", "Funny / Novelty"],
  EXPLORE_STYLE_TAGS: {
    Epic: ["Epic", "Cinematic", "Orchestral", "Soundtrack"],
    Rock: ["Rock", "Hard Rock", "Soft Rock", "Pop Rock", "Alternative Rock"],
    "Sweet / Melodic": ["Sweet", "Melodic"],
    EDM: ["EDM", "Electronic", "Dance", "House", "Techno", "Trance", "Dubstep"],
    "Calm / Ambient": ["Calm", "Ambient", "Relaxing", "Meditation"],
    "Funny / Novelty": ["Funny", "Novelty", "Comedy", "Parody"],
  },
}));

describe("Library interactions", () => {
  const load = vi.fn();
  const play = vi.fn<() => Promise<void>>().mockResolvedValue();
  const scrollIntoView = vi.fn();

  beforeEach(() => {
    localStorage.clear();
    testData.getGenerations.mockReset().mockResolvedValue({ items: testData.tracks, total: 202, page: 1, pageSize: 100, pages: 3 });
    testData.getSourcePlaylists.mockReset().mockResolvedValue({ items: testData.playlists, total: 144, page: 1, pageSize: 100, pages: 2 });
    testData.updateGeneration.mockReset().mockImplementation(async (_id, update) => ({
      ...testData.tracks[1],
      annotationRevision: 1,
      ...(update.version !== undefined ? {
        version: update.version,
        versionSource: "manual",
        versionConfidence: "confirmed",
      } : {}),
      ...(update.backgroundToStunner !== undefined ? { backgroundToStunner: update.backgroundToStunner } : {}),
      ...(update.types !== undefined ? { types: update.types } : {}),
      ...(update.personalRating !== undefined ? { personalRating: update.personalRating } : {}),
      ...(update.styles !== undefined ? { styles: update.styles, effectiveStyles: update.styles } : {}),
    }));
    testData.updateSourcePlaylistStyles.mockReset().mockResolvedValue({ id: "playlist-1", styles: ["Epic", "Rock"], styleAssignments: [], styleRevision: 1 });
    vi.spyOn(HTMLMediaElement.prototype, "load").mockImplementation(load);
    vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(play);
    scrollIntoView.mockReset();
    Object.defineProperty(HTMLTableRowElement.prototype, "scrollIntoView", {
      configurable: true,
      value: scrollIntoView,
    });
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    delete (HTMLTableRowElement.prototype as { scrollIntoView?: () => void }).scrollIntoView;
  });

  it("offers Daily 10 as a separate workspace tab", async () => {
    render(<App />);
    const daily = await screen.findByRole("button", { name: "Daily 10" });
    fireEvent.click(daily);
    expect(daily.getAttribute("aria-current")).toBe("page");
  });

  it("remembers the selected workspace tab across a refresh", async () => {
    const first = render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Explore" }));
    await waitFor(() => expect(localStorage.getItem("sirena.workspace-view.v1")).toBe("explore"));

    first.unmount();
    render(<App />);
    expect((await screen.findByRole("button", { name: "Explore" })).getAttribute("aria-current")).toBe("page");
  });

  it("pages playlists and tracks on the server and remembers the editable page size", async () => {
    render(<App />);

    await waitFor(() => {
      expect(testData.getSourcePlaylists).toHaveBeenCalledWith({ page: 1, pageSize: 100, search: undefined });
      expect(testData.getGenerations).toHaveBeenCalledWith(expect.objectContaining({ page: 1, pageSize: 100 }));
    });
    expect(screen.getByText("Showing 2 of 202 generations")).toBeTruthy();

    fireEvent.click(within(screen.getByRole("group", { name: "Library track pages" })).getByRole("button", { name: "Next" }));
    await waitFor(() => expect(testData.getGenerations).toHaveBeenCalledWith(expect.objectContaining({ page: 2, pageSize: 100 })));

    fireEvent.change(screen.getByLabelText("Library rows per page"), { target: { value: "200" } });
    await waitFor(() => {
      expect(localStorage.getItem("sirena.library.page-size.v1")).toBe("200");
      expect(testData.getSourcePlaylists).toHaveBeenCalledWith(expect.objectContaining({ page: 1, pageSize: 200 }));
      expect(testData.getGenerations).toHaveBeenCalledWith(expect.objectContaining({ page: 1, pageSize: 200 }));
    });
  });

  it("marks the selected track as current and presents it as now playing", async () => {
    render(<App />);

    const playTrack = await screen.findByRole("button", { name: "Play Second Horizon" });
    const row = playTrack.closest("tr");
    if (!row) throw new Error("Expected the selected track to be in a library row.");
    expect(row.getAttribute("aria-current")).toBeNull();

    fireEvent.click(playTrack);

    await waitFor(() => {
      expect(row.getAttribute("aria-current")).toBe("true");
      expect(row.classList.contains("library-now-playing")).toBe(true);
      expect(within(row).getByText("Now playing")).toBeTruthy();
      expect(play).toHaveBeenCalledTimes(1);
    });
    expect(document.querySelector("audio")?.getAttribute("src")).toBe("/api/generations/track-two/stream");
    expect(document.querySelector("footer.player")?.textContent).toContain("Second Horizon");
    expect(load).toHaveBeenCalledTimes(1);
  });

  it("shows a visible Suno action in the player for the selected track's canonical URL", async () => {
    render(<App />);

    fireEvent.click(await screen.findByRole("button", { name: "Play Second Horizon" }));

    const link = await screen.findByRole("link", { name: "Open Second Horizon in Suno" });
    expect(link.textContent).toContain("Suno");
    expect(link.getAttribute("href")).toBe("https://suno.com/song/158cbce0-307d-44b7-a103-fc4f0a5bf61b");
    expect(link.getAttribute("target")).toBe("_blank");
  });

  it("centers the playing row with clearance for the fixed player", async () => {
    render(<App />);

    fireEvent.click(await screen.findByRole("button", { name: "Play Second Horizon" }));

    await waitFor(() => {
      expect(scrollIntoView).toHaveBeenCalledWith({ behavior: "smooth", block: "center", inline: "nearest" });
    });
  });

  it("saves a Suno version selection with the track revision and shows the canonical result", async () => {
    render(<App />);

    const versionSelect = await screen.findByLabelText("Suno version for Second Horizon");
    fireEvent.change(versionSelect, { target: { value: "v5" } });

    const row = versionSelect.closest("tr");
    if (!row) throw new Error("Expected the version control to be in a library row.");
    await waitFor(() => {
      expect(testData.updateGeneration).toHaveBeenCalledWith("track-two", { expectedRevision: 0, version: "v5" });
      expect((versionSelect as HTMLSelectElement).value).toBe("v5");
      expect(within(row).getByText("Saved")).toBeTruthy();
    });
  });

  it("saves a Background-to-Stunner selection with the track revision and shows the canonical result", async () => {
    render(<App />);

    const scoreSelect = await screen.findByLabelText("Background-to-Stunner for Second Horizon");
    fireEvent.change(scoreSelect, { target: { value: "7" } });

    const row = scoreSelect.closest("tr");
    if (!row) throw new Error("Expected the Background-to-Stunner control to be in a library row.");
    await waitFor(() => {
      expect(testData.updateGeneration).toHaveBeenCalledWith("track-two", { expectedRevision: 0, backgroundToStunner: 7 });
      expect((scoreSelect as HTMLSelectElement).value).toBe("7");
      expect(within(row).getByText("Saved")).toBeTruthy();
    });
  });

  it("saves a type classification with the track revision and shows the canonical result", async () => {
    render(<App />);

    const trackTitle = await screen.findByRole("button", { name: "Play Second Horizon" });
    const row = trackTitle.closest("tr");
    if (!row) throw new Error("Expected the type control to be in a library row.");
    const typeControl = within(row).getByRole("button", { name: "T3" });
    expect(typeControl.getAttribute("aria-pressed")).toBe("false");

    fireEvent.click(typeControl);

    await waitFor(() => {
      expect(testData.updateGeneration).toHaveBeenCalledWith("track-two", { expectedRevision: 0, types: [3] });
      expect(typeControl.getAttribute("aria-pressed")).toBe("true");
      const saved = within(row).getByText("Saved");
      const ready = within(row).getByText("Ready");
      // Feedback belongs beside the final availability value, so it never alters
      // the height or alignment of the compact type controls.
      expect(saved.closest("td")).toBe(ready.closest("td"));
      expect(saved.closest("td")).not.toBe(typeControl.closest("td"));
    });
  });

  it("keeps the style input and wheel dropdown together in a contained library cell", async () => {
    render(<App />);

    const styles = await screen.findByLabelText("Styles for Second Horizon");
    const table = styles.closest("table");
    const controls = styles.parentElement;
    expect(table?.classList.contains("track-table")).toBe(true);
    expect(table?.parentElement?.classList.contains("track-table-wrap")).toBe(true);
    expect(controls?.classList.contains("direct-style-controls")).toBe(true);
    expect(controls?.parentElement?.classList.contains("style-cell")).toBe(true);
    // Both controls remain inside the explicitly sized Styles cell; the table
    // grows horizontally rather than allowing either control into Types.
    expect(within(controls as HTMLElement).getByRole("combobox", { name: "Add an Explore wheel style to Second Horizon" })).toBeTruthy();
  });

  it("saves a personal rating with the track revision and shows the canonical result", async () => {
    render(<App />);

    const trackTitle = await screen.findByRole("button", { name: "Play Second Horizon" });
    const row = trackTitle.closest("tr");
    if (!row) throw new Error("Expected the rating control to be in a library row.");
    const ratingControl = within(row).getByRole("button", { name: "4 stars" });
    expect(ratingControl.getAttribute("aria-pressed")).toBe("false");

    fireEvent.click(ratingControl);

    await waitFor(() => {
      expect(testData.updateGeneration).toHaveBeenCalledWith("track-two", { expectedRevision: 0, personalRating: 4 });
      expect(ratingControl.getAttribute("aria-pressed")).toBe("true");
      expect(within(row).getByText("Saved")).toBeTruthy();
    });
  });

  it("saves direct song styles while leaving inherited playlist styles visible as provenance", async () => {
    testData.tracks[1] = {
      ...testData.tracks[1],
      inheritedStyles: [{ value: "Epic", sourcePlaylistId: "playlist-1", sourcePlaylistName: "Big songs", source: "manual", provenance: "Assigned to source playlist." }],
      effectiveStyles: ["Epic"],
    };
    render(<App />);

    const styles = await screen.findByLabelText("Styles for Second Horizon");
    expect(screen.getByLabelText("Inherited styles for Second Horizon").textContent).toContain("Epic");
    fireEvent.change(styles, { target: { value: "Synth Pop, Epic" } });
    fireEvent.blur(styles);

    await waitFor(() => {
      expect(testData.updateGeneration).toHaveBeenCalledWith("track-two", { expectedRevision: 0, styles: ["Synth Pop", "Epic"] });
    });
  });

  it("adds a canonical Explore wheel tag from the compact dropdown without duplicating it", async () => {
    render(<App />);

    const styles = await screen.findByLabelText("Styles for Second Horizon");
    const row = styles.closest("tr");
    if (!row) throw new Error("Expected the styles control to be in a library row.");
    const quickAdd = within(row).getByRole("combobox", { name: "Add an Explore wheel style to Second Horizon" });
    expect(quickAdd.getAttribute("title")).toContain("Sweet / Melodic: Sweet, Melodic");

    fireEvent.change(quickAdd, { target: { value: "Sweet" } });

    await waitFor(() => {
      expect(testData.updateGeneration).toHaveBeenCalledWith("track-two", { expectedRevision: 0, styles: ["Sweet"] });
      expect((styles as HTMLInputElement).value).toBe("Sweet");
      expect((quickAdd as HTMLSelectElement).value).toBe("");
      expect((within(quickAdd).getByRole("option", { name: "Sweet / Melodic" }) as HTMLOptionElement).disabled).toBe(true);
    });
  });

  it("does not race a pending text blur against selecting a wheel style", async () => {
    render(<App />);

    const styles = await screen.findByLabelText("Styles for Second Horizon");
    const select = screen.getByRole("combobox", { name: "Add an Explore wheel style to Second Horizon" });
    fireEvent.change(styles, { target: { value: "Epic" } });
    fireEvent.blur(styles, { relatedTarget: select });
    expect(testData.updateGeneration).not.toHaveBeenCalled();

    fireEvent.change(select, { target: { value: "Rock" } });

    await waitFor(() => {
      expect(testData.updateGeneration).toHaveBeenCalledTimes(1);
      expect(testData.updateGeneration).toHaveBeenCalledWith("track-two", { expectedRevision: 0, styles: ["Epic", "Rock"] });
    });
  });

  it("saves selected source-playlist default styles with its style revision", async () => {
    render(<App />);

    fireEvent.click(await screen.findByRole("button", { name: /Big songs/ }));
    const defaults = await screen.findByLabelText(/Default styles/);
    fireEvent.change(defaults, { target: { value: "Epic, Rock" } });
    fireEvent.keyDown(defaults, { key: "Enter" });

    await waitFor(() => {
      expect(testData.updateSourcePlaylistStyles).toHaveBeenCalledWith("playlist-1", { expectedRevision: 0, styles: ["Epic", "Rock"] });
      expect(screen.getByText("Saved")).toBeTruthy();
    });
  });

  it("adds an Explore wheel tag to selected playlist defaults from the compact dropdown", async () => {
    render(<App />);

    fireEvent.click(await screen.findByRole("button", { name: /Big songs/ }));
    const defaults = await screen.findByLabelText(/Default styles/);
    const quickAdd = screen.getByRole("combobox", { name: "Add an Explore wheel style to Big songs" });
    testData.updateSourcePlaylistStyles.mockResolvedValueOnce({ id: "playlist-1", styles: ["Calm"], styleAssignments: [], styleRevision: 1 });

    fireEvent.change(quickAdd, { target: { value: "Calm" } });

    await waitFor(() => {
      expect(testData.updateSourcePlaylistStyles).toHaveBeenCalledWith("playlist-1", { expectedRevision: 0, styles: ["Calm"] });
      expect((defaults as HTMLInputElement).value).toBe("Calm");
      expect((quickAdd as HTMLSelectElement).value).toBe("");
      expect((within(quickAdd).getByRole("option", { name: "Calm / Ambient" }) as HTMLOptionElement).disabled).toBe(true);
    });
  });
});
