import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, expect, it } from "vitest";
import { me } from "../../../mocks/me";
import { server } from "../../../mocks/server";
import { renderApp } from "../../../test/render";
import { features } from "../shell/features";

const { home } = features;
afterEach(() => {
  features.watch = true;
  features.home = home;
});

it("without Home the menu opens the watchlist", async () => {
  features.home = false;
  const { user } = renderApp("#ask");
  await user.click(await screen.findByRole("button", { name: "Watchlist" }));
  expect(await screen.findByRole("heading", { name: "Watchlist" })).toBeVisible();
  expect(screen.getByRole("button", { name: "Watchlist" })).toHaveAttribute("aria-current", "page");
});

it("closed switch: no menu entry, and the address opens the Ask page", async () => {
  features.watch = false;
  renderApp("#watch");
  expect(await screen.findByRole("heading", { name: "What would you like to know?" })).toBeVisible();
  expect(screen.queryByRole("button", { name: "Watchlist" })).toBeNull();
});

it("names the area of a measure whose name is there twice", async () => {
  const measure = { area: "sales", measure: "m.orders", label: "Orders", unit_label: "" };
  server.use(
    http.get("/api/me", () => HttpResponse.json({ ...me, areas: [{ name: "sales", label: "Sales" }, { name: "stock", label: "Stock" }] })),
    http.get("/api/watch-rules", () =>
      HttpResponse.json({ rules: [], options: { measures: [measure, { ...measure, area: "stock" }, { ...measure, measure: "m.units", label: "Units" }], areas: [] } }),
    ),
  );
  const { user } = renderApp("#watch");
  await user.click((await screen.findAllByRole("button", { name: "New rule" }))[0] as HTMLElement);
  expect(within(screen.getByLabelText("Measure")).getAllByRole("option").map((o) => o.textContent)).toEqual(["Orders · Sales", "Orders · Stock", "Units"]);
});
