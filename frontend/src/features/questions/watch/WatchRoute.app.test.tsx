import { screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { renderApp } from "../../../test/render";
import { features } from "../shell/features";

afterEach(() => {
  features.watch = true;
});

it("the menu opens the watchlist", async () => {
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
