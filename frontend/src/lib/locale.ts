/**
 * Country and currency choices for Screen 1, from the browser's built-in Intl data
 * (no extra package). Pre-filled from the browser language; the user can change them.
 */
import type { SelectOption } from "../components/Select";

const EURO = ["AT", "BE", "CY", "DE", "EE", "ES", "FI", "FR", "GR", "HR", "IE", "IT", "LT", "LU", "LV", "MT", "NL", "PT", "SI", "SK"];

const CURRENCY_OF: Record<string, string> = {
  ...Object.fromEntries(EURO.map((code) => [code, "EUR"])),
  AE: "AED", AU: "AUD", BD: "BDT", BR: "BRL", CA: "CAD", CH: "CHF", CN: "CNY", DK: "DKK",
  EG: "EGP", GB: "GBP", HK: "HKD", ID: "IDR", IL: "ILS", IN: "INR", JP: "JPY", KE: "KES",
  KR: "KRW", LK: "LKR", MX: "MXN", MY: "MYR", NG: "NGN", NO: "NOK", NP: "NPR", NZ: "NZD",
  PH: "PHP", PK: "PKR", PL: "PLN", QA: "QAR", SA: "SAR", SE: "SEK", SG: "SGD", TH: "THB",
  TR: "TRY", US: "USD", VN: "VND", ZA: "ZAR",
};

/** Region codes Intl names that are not countries (EU, UN, "Unknown region", test codes). */
const NOT_COUNTRIES = new Set(["EU", "EZ", "UN", "QO", "XA", "XB", "ZZ"]);
const LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ";

let countries: SelectOption[] | null = null;
let currencies: SelectOption[] | null = null;

export function countryOptions(): SelectOption[] {
  if (countries === null) {
    const names = new Intl.DisplayNames(["en"], { type: "region", fallback: "none" });
    const found: SelectOption[] = [];
    for (const a of LETTERS) {
      for (const b of LETTERS) {
        const code = a + b;
        const name = NOT_COUNTRIES.has(code) ? undefined : names.of(code);
        if (name !== undefined && name !== code) found.push({ value: code, label: name });
      }
    }
    countries = found.sort((x, y) => x.label.localeCompare(y.label));
  }
  return countries;
}

export function currencyOptions(): SelectOption[] {
  if (currencies === null) {
    const names = new Intl.DisplayNames(["en"], { type: "currency", fallback: "none" });
    currencies = Intl.supportedValuesOf("currency").map((code) => ({
      value: code,
      label: `${code} · ${names.of(code) ?? code}`,
    }));
  }
  return currencies;
}

/** The country of the browser's language, e.g. "en-IN" -> "IN" (null if unknown). */
export function browserCountry(language: string = navigator.language): string | null {
  try {
    const region = new Intl.Locale(language).maximize().region;
    return region !== undefined && countryOptions().some((c) => c.value === region) ? region : null;
  } catch {
    return null;
  }
}

export function currencyForCountry(country: string | null): string | null {
  return country === null ? null : (CURRENCY_OF[country] ?? null);
}
