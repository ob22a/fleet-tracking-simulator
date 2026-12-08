import { describe, expect, it } from "vitest";
import { haversine, lineLength, pointAt, project, queueSpot, slice } from "./geo";
import type { LonLat } from "../api/types";

const line: LonLat[] = [[38.745, 9.015], [38.75, 9.015], [38.755, 9.015]];

describe("geo", () => {
  it("measures one degree of latitude", () => {
    expect(haversine([38, 9], [38, 10])).toBeCloseTo(111195, -2);
  });
  it("interpolates and projects consistently", () => {
    const p = pointAt(line, 0.3);
    const [f, d] = project(line, p);
    expect(f).toBeCloseTo(0.3, 4);
    expect(d).toBeLessThan(0.5);
  });
  it("slices a sub-line", () => {
    const s = slice(line, 0.25, 0.75);
    expect(lineLength(s)).toBeCloseTo(lineLength(line) / 2, 0);
  });
  it("lines waiting buses up behind the start", () => {
    const q1 = queueSpot(line, "outbound", 1);
    expect(q1[0]).toBeLessThan(line[0][0]);
    const q2 = queueSpot(line, "inbound", 2);
    expect(q2[0]).toBeGreaterThan(line[2][0]);
    expect(haversine(line[2], q2)).toBeCloseTo(56, 0);
  });
});

