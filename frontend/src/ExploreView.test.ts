import { describe, expect, it } from "vitest";
import { centeredRotationForStyle, EXPLORE_STYLE_TAGS, filtersForExplore, freshExploreSeed, holdVelocity, normalizeSpectrumRange, STARTER_STYLES, styleIndexAtPointer } from "./ExploreView";

describe("Explore helpers", () => {
  it("keeps Any music genuinely unfiltered", () => {
    expect(filtersForExplore({ style: "", ratingFloor: "", minimum: "", maximum: "", types: [], sourcePlaylistId: "", collectionId: "" })).toBeUndefined();
  });

  it("serializes only supported, complete hard filters", () => {
    expect(filtersForExplore({ style: "Epic", ratingFloor: "4", minimum: "3", maximum: "7", types: [2, 5], sourcePlaylistId: "source-1", collectionId: "collection-1" })).toEqual({
      styles: ["Epic", "Cinematic", "Orchestral", "Soundtrack"], personalRatingFloor: 4, backgroundToStunner: { min: 3, max: 7 }, types: [2, 5], sourcePlaylistId: "source-1", collectionId: "collection-1",
    });
    expect(STARTER_STYLES).toContain("Calm / Ambient");
  });

  it("maps every displayed wheel category to its canonical tag aliases without changing custom styles", () => {
    expect(filtersForExplore({ style: "Sweet / Melodic", ratingFloor: "", minimum: "", maximum: "", types: [], sourcePlaylistId: "", collectionId: "" }))
      .toEqual({ styles: ["Sweet", "Melodic"] });
    expect(filtersForExplore({ style: "Calm / Ambient", ratingFloor: "", minimum: "", maximum: "", types: [], sourcePlaylistId: "", collectionId: "" }))
      .toEqual({ styles: ["Calm", "Ambient", "Relaxing", "Meditation"] });
    expect(filtersForExplore({ style: "Custom style", ratingFloor: "", minimum: "", maximum: "", types: [], sourcePlaylistId: "", collectionId: "" }))
      .toEqual({ styles: ["Custom style"] });
    expect(Object.keys(EXPLORE_STYLE_TAGS)).toEqual([...STARTER_STYLES]);
  });

  it("makes a repeatable seed from an explicit clock value", () => {
    expect(freshExploreSeed(12345)).toBe("spin-9ix");
  });

  it("maps the fixed top pointer to the correct clockwise rotor wedge", () => {
    expect(styleIndexAtPointer(0)).toBe(0);
    expect(styleIndexAtPointer(-59.9)).toBe(0);
    expect(styleIndexAtPointer(-60)).toBe(1);
    expect(styleIndexAtPointer(60)).toBe(5);
    STARTER_STYLES.forEach((_style, index) => expect(styleIndexAtPointer(centeredRotationForStyle(index))).toBe(index));
  });

  it("builds and caps hold velocity predictably", () => {
    expect(holdVelocity(0)).toBe(90);
    expect(holdVelocity(1000)).toBeGreaterThan(holdVelocity(250));
    expect(holdVelocity(100000)).toBe(1080);
  });

  it("clamps slider ranges and moves the crossed boundary with the dragged handle", () => {
    expect(normalizeSpectrumRange(0, 9, "minimum")).toEqual({ minimum: 1, maximum: 7 });
    expect(normalizeSpectrumRange(6, 3, "minimum")).toEqual({ minimum: 6, maximum: 6 });
    expect(normalizeSpectrumRange(6, 3, "maximum")).toEqual({ minimum: 3, maximum: 3 });
  });
});
