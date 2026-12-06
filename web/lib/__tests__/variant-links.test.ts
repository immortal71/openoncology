import { describe, expect, it } from "vitest";
import { clinvarUrl, cosmicUrl, formatDepth, formatVaf } from "../variant-links";

describe("clinvarUrl", () => {
  it("links a numeric id to its variation page", () => {
    expect(clinvarUrl("12347")).toBe("https://www.ncbi.nlm.nih.gov/clinvar/variation/12347/");
  });

  it("reads a VCV accession as a variation id", () => {
    expect(clinvarUrl("VCV000012347")).toBe("https://www.ncbi.nlm.nih.gov/clinvar/variation/12347/");
    expect(clinvarUrl("vcv000012347.5")).toBe("https://www.ncbi.nlm.nih.gov/clinvar/variation/12347/");
  });

  it("links an RCV accession to its record page", () => {
    expect(clinvarUrl("RCV000013961")).toBe("https://www.ncbi.nlm.nih.gov/clinvar/RCV000013961/");
    expect(clinvarUrl("rcv000013961.3")).toBe("https://www.ncbi.nlm.nih.gov/clinvar/RCV000013961/");
  });

  it("falls back to a search for any other format", () => {
    expect(clinvarUrl("rs121913529")).toBe("https://www.ncbi.nlm.nih.gov/clinvar/?term=rs121913529");
  });

  it("returns null when no id is recorded", () => {
    expect(clinvarUrl(null)).toBeNull();
    expect(clinvarUrl(undefined)).toBeNull();
    expect(clinvarUrl("  ")).toBeNull();
  });
});

describe("cosmicUrl", () => {
  it("searches COSMIC for the id", () => {
    expect(cosmicUrl("COSM476")).toBe("https://cancer.sanger.ac.uk/cosmic/search?q=COSM476");
  });

  it("returns null when no id is recorded", () => {
    expect(cosmicUrl(null)).toBeNull();
    expect(cosmicUrl("")).toBeNull();
  });
});

describe("formatVaf and formatDepth", () => {
  it("shows VAF as a percentage", () => {
    expect(formatVaf(0.31)).toBe("31.0%");
  });

  it("keeps zero as a value", () => {
    expect(formatVaf(0)).toBe("0.0%");
    expect(formatDepth(0)).toBe("0 reads");
  });

  it("returns null when nothing is recorded", () => {
    expect(formatVaf(null)).toBeNull();
    expect(formatVaf(undefined)).toBeNull();
    expect(formatDepth(null)).toBeNull();
  });

  it("formats depth with grouping", () => {
    expect(formatDepth(1250)).toBe("1,250 reads");
  });
});
