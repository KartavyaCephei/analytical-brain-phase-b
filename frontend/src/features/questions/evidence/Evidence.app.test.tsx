import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, it } from "vitest";
import { server } from "../../../mocks/server";
import { renderApp } from "../../../test/render";

function count(path: string) {
  const seen: string[] = [];
  server.events.on("request:start", ({ request }) => {
    if (new URL(request.url).pathname.includes(path)) seen.push(new URL(request.url).pathname);
  });
  return seen;
}

it("step 12: loads the evidence only when it is opened, and of the chosen answer", async () => {
  const seen = count("/evidence");
  const { user } = renderApp("#ask");
  await user.type(await screen.findByLabelText("Your question"), "Net sales over time{Enter}");
  await screen.findByRole("heading", { level: 1, name: "Net sales by month" });
  await user.type(screen.getByLabelText("Your question"), "How many orders were there in November?{Enter}");
  await screen.findByRole("heading", { name: /There were/ });
  expect(seen).toEqual([]);
  await user.click(screen.getByRole("button", { name: "Evidence" }));
  const sheet = await screen.findByRole("dialog", { name: "Evidence" });
  expect(await within(sheet).findByText("Interpret the question")).toBeVisible();
  expect(seen).toHaveLength(1);
  const choice = within(sheet).getByRole("combobox", { name: "Choose the answer" });
  expect(choice).toHaveDisplayValue("How many orders were there in November?");
  await user.selectOptions(choice, "Net sales over time");
  await waitFor(() => { expect(seen).toHaveLength(2); });
  expect(new Set(seen).size).toBe(2);
});

it("step 12: an error has a sentence and a new try", async () => {
  let calls = 0;
  server.use(http.get("/api/turns/:id/evidence", () => (++calls === 1 ? HttpResponse.json({ detail: "not_found" }, { status: 404 }) : undefined)));
  const { user } = renderApp("#ask");
  await user.type(await screen.findByLabelText("Your question"), "Net sales over time{Enter}");
  await screen.findByRole("heading", { level: 1, name: "Net sales by month" });
  await user.click(screen.getByRole("button", { name: "Evidence" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("This was not found.");
  await user.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByText("Interpret the question")).toBeVisible();
});
