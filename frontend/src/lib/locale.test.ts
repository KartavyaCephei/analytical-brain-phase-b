import { describe, expect, it } from "vitest";
import { browserCountry, countryOptions, currencyForCountry, currencyOptions } from "./locale";

describe("locale", () => {
  it("reads the country from the browser language", () => {
    expect(browserCountry("en-IN")).toBe("IN");
    expect(browserCountry("de-DE")).toBe("DE");
    expect(browserCountry("en")).toBe("US"); // the likely region for plain English
    expect(browserCountry("not a language")).toBeNull();
  });

  it("suggests the country's currency", () => {
    expect(currencyForCountry("IN")).toBe("INR");
    expect(currencyForCountry("FR")).toBe("EUR");
    expect(currencyForCountry("AQ")).toBeNull();
    expect(currencyForCountry(null)).toBeNull();
  });

  it("lists real countries only, sorted by name", () => {
    const countries = countryOptions();
    const codes = countries.map((c) => c.value);
    expect(codes).toContain("IN");
    expect(codes).not.toContain("EU");
    expect(codes).not.toContain("ZZ");
    expect(countries.find((c) => c.value === "IN")?.label).toBe("India");
    const labels = countries.map((c) => c.label);
    expect(labels).toEqual([...labels].sort((a, b) => a.localeCompare(b)));
  });

  it("lists currencies with their names", () => {
    expect(currencyOptions().find((c) => c.value === "INR")?.label).toBe("INR · Indian Rupee");
  });
});
