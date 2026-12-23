import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import type { Schemas } from "../../../api/client";
import { server } from "../../../mocks/server";
import { EventsPanel } from "./EventsPanel";
import { eventErrors } from "./rcaFormat";
import { renderWithModel } from "./rcaTestUtils";

type Event = Schemas["RcaEventItem"];

function event(extra: Partial<Event> = {}): Event {
  return {
    id: "00000000-0000-0000-0000-0000000000e1",
    name: "Diwali",
    kind: "festival",
    start_date: "2026-11-01",
    end_date: "2026-11-05",
    scope: [{ field_id: "00000000-0000-0000-0000-000000000501", field_name: "Zone", member: "North" }],
    expected_effect: "increase",
    status: "proposed",
    source: "web",
    confidence: 0.8,
    web_finding_id: null,
    ...extra,
  };
}

function serve(initial: Event[]) {
  let items = [...initial];
  const created: unknown[] = [];
  const decided: string[] = [];
  server.use(
    http.get("*/api/model/events", () => HttpResponse.json({ items, total: items.length, offset: 0, limit: 500 })),
    http.post("*/api/model/events", async ({ request }) => {
      const body = (await request.json()) as Schemas["RcaEventDraft"];
      created.push(body);
      const added = event({ ...body, id: "00000000-0000-0000-0000-0000000000e2", scope: [], status: "approved", source: "user" });
      items = [...items, added];
      return HttpResponse.json(added);
    }),
    http.post("*/api/model/events/:id/:decision", ({ params }) => {
      const decision = String(params.decision);
      decided.push(decision);
      items = items.map((e) => (e.id === params.id ? { ...e, status: decision === "approve" ? "approved" : "rejected" } : e));
      return HttpResponse.json(items[0]);
    }),
  );
  return { created, decided };
}

describe("eventErrors", () => {
  it("refuses an end before the start", () => {
    const errors = eventErrors({ name: "x", kind: "other", start_date: "2026-05-02", end_date: "2026-05-01", expected_effect: "either" });
    expect(errors.end_date).toBe("The end date can't be before the start date.");
  });
});

describe("EventsPanel", () => {
  it("lists events with kind, dates, scope and status", async () => {
    serve([event()]);
    renderWithModel(<EventsPanel />);
    const row = await screen.findByRole("article", { name: "Diwali" });
    expect(row).toHaveTextContent("Festival · 2026-11-01 to 2026-11-05 · Pushes numbers up");
    expect(row).toHaveTextContent("Where: Zone: North");
  });

  it("shows an inline error when the end is before the start, and saves a valid event", async () => {
    const { created } = serve([]);
    const { user } = renderWithModel(<EventsPanel />);
    await user.click(await screen.findByRole("button", { name: "Add event" }));
    const form = screen.getByRole("form", { name: "Add an event" });
    await user.type(within(form).getByLabelText("Event name"), "Price rise");
    await user.type(within(form).getByLabelText("Starts"), "2026-04-10");
    await user.type(within(form).getByLabelText("Ends"), "2026-04-01");
    expect(within(form).getByRole("alert")).toHaveTextContent("The end date can't be before the start date.");
    await user.click(within(form).getByRole("button", { name: "Save event" }));
    expect(created).toEqual([]);

    await user.clear(within(form).getByLabelText("Ends"));
    await user.type(within(form).getByLabelText("Ends"), "2026-04-30");
    await user.click(within(form).getByRole("button", { name: "Save event" }));
    await waitFor(() => {
      expect(created).toEqual([
        { name: "Price rise", kind: "festival", start_date: "2026-04-10", end_date: "2026-04-30", expected_effect: "increase", scope: [] },
      ]);
    });
    expect(await screen.findByRole("article", { name: "Price rise" })).toBeInTheDocument();
  });

  it("approves an event", async () => {
    const { decided } = serve([event()]);
    const { user } = renderWithModel(<EventsPanel />);
    await user.click(await screen.findByRole("button", { name: "Approve Diwali" }));
    await waitFor(() => {
      expect(decided).toEqual(["approve"]);
    });
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: "Approve Diwali" })).not.toBeInTheDocument();
    });
  });

  it("is read-only for people who can't review", async () => {
    serve([event()]);
    renderWithModel(<EventsPanel />, { canReview: false });
    await screen.findByRole("article", { name: "Diwali" });
    expect(screen.queryByRole("button", { name: "Add event" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve Diwali" })).not.toBeInTheDocument();
  });
});
