import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const styles = readFileSync(new URL("./styles.css", import.meta.url), "utf8");

describe("Explore responsive layout", () => {
  it("stacks the rating panel when Explore changes to its single-column workspace", () => {
    // jsdom does not perform media-query layout, so verify the exact CSS
    // contract shipped to the browser instead of asserting a computed style.
    expect(styles).toMatch(/@media\s*\(max-width:\s*1050px\)\s*\{\s*\.explore-annotation-panel\s*\{[^}]*grid-template-columns:\s*1fr;/s);
  });
});
