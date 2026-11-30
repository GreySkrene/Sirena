import { describe, expect, it } from "vitest";
import { collectionAliases } from "./CollectionsView";

describe("collection editor helpers", () => {
  it("keeps useful aliases while removing blank and case-insensitive duplicates", () => {
    expect(collectionAliases(" Night drive, headphones, night DRIVE, ,  ")).toEqual(["Night drive", "headphones"]);
  });
});
