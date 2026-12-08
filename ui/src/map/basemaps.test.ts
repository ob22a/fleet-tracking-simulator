import { describe, expect, it } from "vitest";
import { guardNumberComparisons } from "./basemaps";

describe("basemap style patch", () => {
  it("guards number comparisons on feature properties", () => {
    expect(guardNumberComparisons([">=", ["get", "rank"], 3])).toEqual(["all", ["==", ["typeof", ["get", "rank"]], "number"], [">=", ["get", "rank"], 3]]);
    expect(guardNumberComparisons(["all", ["==", ["get", "class"], "city"], ["<", 2, ["get", "x"]]])).toEqual(
      ["all", ["==", ["get", "class"], "city"], ["all", ["==", ["typeof", ["get", "x"]], "number"], ["<", 2, ["get", "x"]]]]);
  });
  it("leaves equality, legacy filters and negations alone", () => {
    for (const f of [["==", ["get", "rank"], 2], [">=", "rank", 3], ["!", [">", ["get", "rank"], 3]], [">", ["zoom"], 3]]) {
      expect(guardNumberComparisons(f)).toEqual(f);
    }
  });
});
