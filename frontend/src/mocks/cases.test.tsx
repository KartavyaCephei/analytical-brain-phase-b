import { screen, waitFor, within } from "@testing-library/react";
import { expect, it } from "vitest";
import { renderApp } from "../test/render";
import { cases } from "./answers";
import { pages } from "./pages";

/** A sentence that must stand on the screen of each case (section 8). */
const says: Record<string, string> = {
  "question-back": "Which sales number do you mean?",
  "cannot-answer": "I cannot forecast future values.",
  "no-data": "This does not mean that the value is zero.",
  partial: "Not found: store visitors.",
  error: "Reference for support: T-4821",
  "no-access": "I cannot answer this with your access.",
  "several-answers": "Parts that were not answered",
  "text-left-out": "The text was left out because a number did not match.",
  notes: "This is not the same as zero.",
  "old-data": "The newest data is from 30 November 2026",
  feedback: "Is this answer right?",
  blocks: "Sales by region could not be loaded",
  "no-number": "You can ask about",
  "data-problem": "Data problem (serious): the total may be too low",
  target: "Better than target. For net sales, higher is better.",
  "no-target": "No better or worse is shown.",
  rules: "Cancelled orders are not counted.",
  masked: "Names are masked.",
  "small-groups": "fewer than 5",
  "level-down": "Look inside:",
  notice: "New delivery partner started",
};

it("has 21 cases with the numbers of the design", () => {
  expect(cases.map((c) => c.no)).toEqual(Array.from({ length: 21 }, (_, i) => i + 1));
  expect(Object.keys(says)).toEqual(cases.map((c) => c.id));
});

it.each(cases.map((c) => [c.no, c.title, c.id] as const))("case %i: %s", async (_no, title, id) => {
  renderApp("#case/" + id);
  expect(await screen.findByRole("heading", { level: 1, name: title }, { timeout: 5000 })).toBeVisible();
  await waitFor(() => { expect(document.body).toHaveTextContent(says[id] ?? "?"); });
  expect(document.body).not.toHaveTextContent(/undefined|\bnull\b|NaN|\[object/);
});

it.each(pages.map((p) => [p.title, p.id] as const))("preview page: %s", async (_title, id) => {
  renderApp("#preview/" + id);
  expect(await screen.findByText("Preview with sample data", {}, { timeout: 5000 })).toBeVisible();
  expect(screen.queryByText(/This preview screen does not exist/)).toBeNull();
  expect(document.body).not.toHaveTextContent(/undefined|\bnull\b|NaN|\[object/);
});

it("a clarified question gets its answer in the same chat, and its buttons are closed", async () => {
  const { user } = renderApp("#case/question-back");
  await user.click(await screen.findByRole("button", { name: "Gross sales (before returns)" }));
  expect(await screen.findByRole("heading", { name: "Gross sales for North were €431,500 in November." })).toBeVisible();
  expect(screen.getByRole("button", { name: "Units sold" })).toBeDisabled();
});

it("Explore lists the cases and opens one", async () => {
  const { user } = renderApp("#ask");
  await user.click(await screen.findByRole("button", { name: "Explore" }));
  const list = await screen.findByRole("dialog", { name: "Explore the workspace" });
  await user.click(await within(list).findByRole("button", { name: /Masked values/ }));
  expect(await screen.findByRole("heading", { level: 1, name: "Masked values" })).toBeVisible();
  expect(location.hash).toBe("#case/masked");
});
