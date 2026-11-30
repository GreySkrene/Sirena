// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { EXPLORE_STYLE_TAGS, ExploreView } from "./ExploreView";
import type { ExploreQueue, Track } from "./types";

const testData = vi.hoisted(() => ({
  createExploreQueue: vi.fn(),
  getGenerations: vi.fn(),
  updateGeneration: vi.fn(),
}));

vi.mock("./api", () => ({
  ApiError: class ApiError extends Error { constructor(message: string, readonly status: number) { super(message); } },
  createCollection: vi.fn(),
  createExploreQueue: testData.createExploreQueue,
  getCollections: vi.fn().mockResolvedValue([]),
  getGenerations: testData.getGenerations,
  getSourcePlaylists: vi.fn().mockResolvedValue({ items: [], total: 0, page: 1, pageSize: 500, pages: 0 }),
  updateGeneration: testData.updateGeneration,
}));

const resultTrack: Track = {
  id: "wheel-result",
  title: "Wheel Result",
  sunoUrl: null,
  durationSeconds: 180,
  artist: "Sirena",
  availability: "online",
  personalRating: null,
  types: [],
  seededTypes: [],
  annotationRevision: 0,
  backgroundToStunner: null,
  notes: null,
  styles: ["Epic"],
  inheritedStyles: [],
  effectiveStyles: ["Epic"],
  primaryStyle: "Epic",
  moods: [],
  issues: [],
  sourcePlaylistIds: [],
  sourcePlaylistNames: ["Wheel test"],
  version: null,
  versionSource: null,
  versionConfidence: null,
  versionExplanation: null,
};

const queueResult: ExploreQueue = {
  seed: "wheel-test-seed",
  size: 12,
  filters: { styles: ["Epic"] },
  isAnyMusic: false,
  onlineCandidateCount: 1,
  matchedCount: 1,
  emptyReason: null,
  items: [{ position: 0, matchScore: 1, matchReasons: ["Epic"], generation: resultTrack }],
};

describe("Explore wheel", () => {
  let frameTime = 0;
  let pendingFrames: FrameRequestCallback[] = [];

  beforeEach(() => {
    frameTime = 0;
    pendingFrames = [];
    testData.createExploreQueue.mockReset().mockResolvedValue(queueResult);
    testData.getGenerations.mockReset().mockResolvedValue({ items: [resultTrack], total: 1, page: 1, pageSize: 1, pages: 1 });
    testData.updateGeneration.mockReset().mockImplementation(async (_id: string, update: { personalRating?: number; version?: string }) => ({
      ...resultTrack,
      annotationRevision: 1,
      personalRating: update.personalRating ?? resultTrack.personalRating,
      version: update.version ?? resultTrack.version,
    }));
    vi.stubGlobal("matchMedia", vi.fn().mockReturnValue({
      matches: false,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }));
    vi.stubGlobal("performance", { now: () => frameTime });
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
      pendingFrames.push(callback);
      return pendingFrames.length;
    });
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, value: vi.fn() });
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    delete (HTMLElement.prototype as { scrollIntoView?: () => void }).scrollIntoView;
  });

  it("spins from the explicit action, builds a queue after the wheel settles, and renders the result", async () => {
    render(<ExploreView active onPlay={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: "Spin the wheel" }));
    expect(testData.createExploreQueue).not.toHaveBeenCalled();

    for (let frame = 0; frame < 100 && !testData.createExploreQueue.mock.calls.length; frame += 1) {
      const callback = pendingFrames.shift();
      if (!callback) throw new Error("Expected the wheel to schedule an animation frame.");
      frameTime += 32;
      await act(async () => {
        callback(frameTime);
        await Promise.resolve();
      });
    }

    await waitFor(() => {
      expect(testData.createExploreQueue).toHaveBeenCalledWith(expect.objectContaining({
        seed: expect.any(String),
        size: 12,
        filters: expect.objectContaining({ styles: expect.arrayContaining([expect.any(String)]) }),
      }));
      const sentStyles = testData.createExploreQueue.mock.calls[0][0].filters.styles as string[];
      expect(Object.values(EXPLORE_STYLE_TAGS).some((aliases) => JSON.stringify(aliases) === JSON.stringify(sentStyles))).toBe(true);
      expect(screen.getByRole("heading", { name: "1-track queue" })).toBeTruthy();
      expect(screen.getByRole("button", { name: "Wheel Result" })).toBeTruthy();
    });
  });

  it("sends a selected Background-to-Stunner range when spinning from the explicit action", async () => {
    render(<ExploreView active onPlay={vi.fn()} />);

    const minimum = screen.getByLabelText("Background-to-Stunner range minimum");
    const maximum = screen.getByLabelText("Background-to-Stunner range maximum");
    fireEvent.change(minimum, { target: { value: "3" } });
    await waitFor(() => expect(minimum.getAttribute("aria-valuetext")).toBe("From 3"));
    fireEvent.change(maximum, { target: { value: "6" } });
    await waitFor(() => expect(maximum.getAttribute("aria-valuetext")).toBe("To 6"));

    fireEvent.click(screen.getByRole("button", { name: "Spin the wheel" }));
    for (let frame = 0; frame < 100 && !testData.createExploreQueue.mock.calls.length; frame += 1) {
      const callback = pendingFrames.shift();
      if (!callback) throw new Error("Expected the wheel to schedule an animation frame.");
      frameTime += 32;
      await act(async () => {
        callback(frameTime);
        await Promise.resolve();
      });
    }

    await waitFor(() => {
      expect(testData.createExploreQueue).toHaveBeenCalledWith(expect.objectContaining({
        seed: expect.any(String),
        size: 12,
        filters: expect.objectContaining({
          styles: expect.arrayContaining([expect.any(String)]),
          backgroundToStunner: { min: 3, max: 6 },
        }),
      }));
    });
  });

  it("builds a queue for a manually selected style without spinning or changing that selection", async () => {
    const { container } = render(<ExploreView active onPlay={vi.fn()} />);
    const rotor = container.querySelector(".wheel-rotor");
    expect(rotor?.getAttribute("transform")).toBe("rotate(0 50 50)");

    fireEvent.click(screen.getByRole("button", { name: "Sweet / Melodic" }));
    const selectedStyle = screen.getByRole("button", { name: "Sweet / Melodic" });
    expect(selectedStyle.getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("button", { name: "Generate Sweet / Melodic queue" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Generate Sweet / Melodic queue" }));

    await waitFor(() => {
      expect(testData.createExploreQueue).toHaveBeenCalledTimes(1);
      expect(testData.createExploreQueue).toHaveBeenCalledWith({
        seed: expect.any(String),
        size: 12,
        filters: { styles: ["Sweet", "Melodic"] },
      });
    });
    expect(selectedStyle.getAttribute("aria-pressed")).toBe("true");
    expect(rotor?.getAttribute("transform")).toBe("rotate(0 50 50)");
    expect(screen.getByRole("button", { name: "Spin the wheel" }).textContent).toBe("Spin the wheel");
  });

  it("builds a fresh, unfiltered Random 15 queue even when Tune controls are selected", async () => {
    render(<ExploreView active onPlay={vi.fn()} />);

    fireEvent.change(screen.getByLabelText("Replay seed"), { target: { value: "chosen-replay-seed" } });
    fireEvent.click(screen.getByRole("button", { name: "Rock" }));
    fireEvent.change(screen.getByLabelText("Rating floor"), { target: { value: "4" } });
    fireEvent.change(screen.getByLabelText("Background-to-Stunner range minimum"), { target: { value: "3" } });
    fireEvent.change(screen.getByLabelText("Background-to-Stunner range maximum"), { target: { value: "6" } });
    fireEvent.click(screen.getByRole("button", { name: "Type 2" }));

    fireEvent.click(screen.getByRole("button", { name: "Random 15" }));
    await waitFor(() => expect(testData.createExploreQueue).toHaveBeenCalledTimes(1));
    const firstRequest = testData.createExploreQueue.mock.calls[0][0];
    expect(firstRequest).toEqual({ seed: expect.any(String), size: 15 });
    expect(firstRequest.seed).not.toBe("chosen-replay-seed");
    expect(screen.getByText("Random 15 queue ready. Chosen from 1 online catalog tracks.")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Random 15" }));
    await waitFor(() => expect(testData.createExploreQueue).toHaveBeenCalledTimes(2));
    const secondRequest = testData.createExploreQueue.mock.calls[1][0];
    expect(secondRequest).toEqual({ seed: expect.any(String), size: 15 });
    expect(secondRequest.seed).not.toBe(firstRequest.seed);
  });

  it("opens grading from a queue row and keeps the saved result in sync", async () => {
    const onTrackUpdated = vi.fn();
    render(<ExploreView active onPlay={vi.fn()} onTrackUpdated={onTrackUpdated} />);

    fireEvent.click(screen.getByRole("button", { name: "Random 15" }));
    fireEvent.click(await screen.findByRole("button", { name: "Rate this song" }));
    const panel = screen.getByLabelText("Rate Wheel Result");
    fireEvent.click(within(panel).getByRole("button", { name: "4 stars" }));

    await waitFor(() => expect(testData.updateGeneration).toHaveBeenCalledWith("wheel-result", {
      expectedRevision: 0,
      personalRating: 4,
    }));
    await waitFor(() => expect(onTrackUpdated).toHaveBeenCalledWith(expect.objectContaining({
      id: "wheel-result",
      annotationRevision: 1,
      personalRating: 4,
    })));
    expect(within(panel).getByRole("button", { name: "4 stars" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("automatically exposes grading for the queue song that is currently playing", async () => {
    render(<ExploreView active currentTrackId="wheel-result" onPlay={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: "Random 15" }));
    expect(await screen.findByLabelText("Rate Wheel Result")).toBeTruthy();
    expect(screen.getByText("Listening now")).toBeTruthy();
  });

  it("supports keyboard hold and release on the wheel control before rendering its queue", async () => {
    render(<ExploreView active onPlay={vi.fn()} />);

    const wheelControl = screen.getByRole("button", { name: "Hold to build wheel speed, then release to choose a style" });
    wheelControl.focus();
    fireEvent.keyDown(wheelControl, { key: "Enter" });
    await waitFor(() => expect(wheelControl.textContent).toContain("Hold"));

    for (let frame = 0; frame < 5; frame += 1) {
      const callback = pendingFrames.shift();
      if (!callback) throw new Error("Expected holding the wheel to schedule an animation frame.");
      frameTime += 32;
      await act(async () => {
        callback(frameTime);
        await Promise.resolve();
      });
    }

    fireEvent.keyUp(wheelControl, { key: "Enter" });
    await waitFor(() => expect(wheelControl.textContent).toContain("Landing"));

    for (let frame = 0; frame < 100 && !testData.createExploreQueue.mock.calls.length; frame += 1) {
      const callback = pendingFrames.shift();
      if (!callback) throw new Error("Expected releasing the wheel to schedule coast and settle frames.");
      frameTime += 32;
      await act(async () => {
        callback(frameTime);
        await Promise.resolve();
      });
    }

    await waitFor(() => {
      expect(testData.createExploreQueue).toHaveBeenCalledWith(expect.objectContaining({
        seed: expect.any(String),
        size: 12,
        filters: expect.objectContaining({ styles: expect.arrayContaining([expect.any(String)]) }),
      }));
      expect(screen.getByRole("heading", { name: "1-track queue" })).toBeTruthy();
      expect(screen.getByRole("button", { name: "Wheel Result" })).toBeTruthy();
    });
  });
});
