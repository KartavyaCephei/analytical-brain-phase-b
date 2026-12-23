import { choose, openChoices } from "../../../../test/choose";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";
import { BUILDER_FIELD } from "../../../../mocks/builderData";
import { resetBuilderMocks } from "../../../../mocks/builderHandlers";
import { errorBody } from "../../../../mocks/data";
import { DATASET, RULE_IDS } from "../../../../mocks/modelData";
import { server } from "../../../../mocks/server";
import { RuleBuilder } from "./RuleBuilder";

afterEach(() => {
  resetBuilderMocks();
});

const SLOW = { timeout: 3000 };

function renderRule(ruleId?: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const onClose = vi.fn();
  const onSaved = vi.fn();
  const user = userEvent.setup();
  render(
    <QueryClientProvider client={queryClient}>
      <RuleBuilder {...(ruleId === undefined ? {} : { ruleId })} onClose={onClose} onSaved={onSaved} />
    </QueryClientProvider>,
  );
  return { user, onClose, onSaved };
}

/** Bodies sent to an endpoint (read without changing the mock's answer). */
function capture(method: string, path: RegExp) {
  const bodies: unknown[] = [];
  server.events.on("request:start", ({ request }) => {
    if (request.method === method && path.test(new URL(request.url).pathname)) {
      void request.clone().json().then((b: unknown) => bodies.push(b));
    }
  });
  return bodies;
}

async function ready() {
  return screen.findByRole("combobox", { name: "Column" }, SLOW);
}

function row(n: number) {
  return screen.getByRole("group", { name: `Condition ${String(n)}` });
}

async function fillGarbageFlag(user: ReturnType<typeof userEvent.setup>, value: string) {
  const first = row(1);
  await choose(user, within(first).getByRole("combobox", { name: "Column" }), "Garbage Flag");
  await choose(user, within(first).getByRole("combobox", { name: "Comparison" }), "is");
  const box = within(first).getByRole("combobox", { name: "Value" });
  await user.clear(box);
  await user.type(box, value);
}

describe("RuleBuilder", () => {
  it("opens as a large panel with the rule type in plain words and never shows technical words", async () => {
    renderRule();
    await ready();
    const dialog = screen.getByRole("dialog", { name: "Create a business rule" });
    const kinds = within(dialog).getByRole("radiogroup", { name: "What does this rule do?" });
    expect(within(kinds).getByRole("radio", { name: /Decide which records count/ })).toBeChecked();
    expect(within(kinds).getByRole("radio", { name: /Put records into groups/ })).toBeInTheDocument();
    expect(within(kinds).getByRole("radio", { name: /Define a term/ })).toBeInTheDocument();
    expect(within(dialog).getByRole("combobox", { name: "Table" })).toHaveDisplayValue("Tertiary Scans");
    expect(dialog).not.toHaveTextContent(/\b(SQL|filter|predicate|AST|measure|aggregation)\b/i);
  });

  it("keeps the first view simple: advanced choices stay hidden until asked for", async () => {
    const { user } = renderRule();
    await ready();
    expect(screen.queryByRole("combobox", { name: "For each" })).not.toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "Per" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Add group/ })).not.toBeInTheDocument();
    expect(within(row(1)).getByRole("combobox", { name: "Calculation" })).toBeInTheDocument();
    const advanced = screen.getByRole("button", { name: "Advanced" });
    expect(advanced).toHaveAttribute("aria-expanded", "false");
    await user.click(advanced);
    expect(advanced).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("combobox", { name: "For each" })).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Per" })).toBeInTheDocument();
  });

  it("says the rule in one plain sentence as it is built", async () => {
    const { user } = renderRule();
    await ready();
    const words = screen.getByRole("region", { name: "This rule in plain words" });
    expect(words).toHaveTextContent("Pick a column to see the rule in plain words.");
    await fillGarbageFlag(user, "Y");
    expect(words).toHaveTextContent("Leave out Tertiary Scans where Garbage Flag is 'Y'.");
  });

  it("builds a 'total per' condition: choosing a calculation asks what to total it for", async () => {
    const { user, onSaved } = renderRule();
    const bodies = capture("POST", /\/rules$/);
    await ready();
    await user.type(screen.getByRole("textbox", { name: /Rule name/ }), "Big retailers");
    await choose(user, within(row(1)).getByRole("combobox", { name: "Calculation" }), "Total of");
    await choose(user, screen.getByRole("combobox", { name: "For each" }), "Retailer");
    await choose(user, within(row(1)).getByRole("combobox", { name: "Column" }), "Coils");
    await choose(user, within(row(1)).getByRole("combobox", { name: "Comparison" }), "gt");
    await user.type(within(row(1)).getByRole("textbox", { name: "Value" }), "100");
    expect(screen.getByRole("region", { name: "This rule in plain words" })).toHaveTextContent(
      "Leave out Tertiary Scans where the total of Coils per Retailer is more than 100.",
    );
    await user.click(screen.getByRole("button", { name: "Save rule" }));
    await waitFor(() => {
      expect(onSaved).toHaveBeenCalled();
    }, SLOW);
    expect(bodies[0]).toMatchObject({
      condition: {
        entity_field_id: BUILDER_FIELD.retailerRef,
        where: { all: [{ field_id: BUILDER_FIELD.coils, op: "gt", value: 100, agg: "sum" }] },
      },
    });
  });

  it("offers comparisons that fit each column's type", async () => {
    const { user } = renderRule();
    await ready();
    const column = within(row(1)).getByRole("combobox", { name: "Column" });
    const comparisons = async () => {
      const box = within(row(1)).getByRole("combobox", { name: "Comparison" });
      const texts = within(await openChoices(user, box))
        .getAllByRole("option")
        .map((o) => o.textContent);
      await user.keyboard("{Escape}");
      return texts;
    };

    await choose(user, column, "Data Source");
    expect(await comparisons()).toEqual(["is", "is not", "is one of", "contains", "is empty"]);
    await choose(user, column, "Coils");
    expect(await comparisons()).toEqual([
      "is (=)",
      "is not (≠)",
      "is more than (>)",
      "is at least (≥)",
      "is less than (<)",
      "is at most (≤)",
      "is between",
    ]);
    await choose(user, column, "Scan Date");
    expect(await comparisons()).toEqual(["is before", "is after", "is between", "is in the last … days"]);
    await choose(user, column, "Verified");
    expect(await comparisons()).toEqual(["is", "is not", "is empty"]);
    await choose(user, within(row(1)).getByRole("combobox", { name: "Comparison" }), "is");
    expect(within(row(1)).getByRole("combobox", { name: "Value" })).toHaveAttribute("data-value", "");
  });

  it("offers real values from the data, and says when they are hidden as personal data", async () => {
    const { user } = renderRule();
    await ready();
    await choose(user, within(row(1)).getByRole("combobox", { name: "Column" }), "Data Source");
    await choose(user, within(row(1)).getByRole("combobox", { name: "Comparison" }), "is one of");
    const values = within(row(1)).getByRole("combobox", { name: "Values" });
    await user.click(values);
    const list = within(row(1)).getByRole("listbox", { name: "Values" });
    const options = await within(list).findAllByRole("option", {}, SLOW);
    expect(options[0]).toHaveTextContent("transaction");
    expect(options.map((o) => o.textContent).join(" ")).toMatch(/manual.*rows/);
    await user.keyboard("{ArrowDown}{Enter}");
    expect(within(row(1)).getByRole("button", { name: "Remove transaction" })).toBeInTheDocument();

    await choose(user, within(row(1)).getByRole("combobox", { name: "Column" }), "Electrician Phone");
    await choose(user, within(row(1)).getByRole("combobox", { name: "Comparison" }), "is");
    expect(await within(row(1)).findByText(/hidden because this column holds personal data/, {}, SLOW)).toBeInTheDocument();
  });

  it("previews how many records match, and the count changes with the value", async () => {
    const { user } = renderRule();
    await ready();
    await fillGarbageFlag(user, "Y");
    const preview = screen.getByRole("region", { name: "Preview" });
    const first = await within(preview).findByText(/^Excludes [\d,]+ of 4,800 rows in Tertiary Scans \([\d.]+%\)$/, {}, SLOW);
    const before = first.textContent;
    expect(within(preview).getByText(/Affects:/)).toHaveTextContent(/Tertiary Volume/);

    const box = within(row(1)).getByRole("combobox", { name: "Value" });
    await user.clear(box);
    await user.type(box, "N");
    await waitFor(() => {
      expect(within(preview).getByText(/^Excludes/).textContent).not.toBe(before);
    }, SLOW);
    expect(preview).not.toHaveTextContent(/select|where/i);
  });

  it("validates: name required, at least one condition, values of the right type, incomplete rows highlighted", async () => {
    const { user, onSaved } = renderRule();
    await ready();
    await user.click(screen.getByRole("button", { name: "Save rule" }));
    expect(screen.getByRole("textbox", { name: /Rule name/ })).toHaveAccessibleDescription("Enter a name for this rule.");
    expect(row(1)).toHaveAttribute("data-invalid", "true");
    expect(within(row(1)).getByText("Choose a column.")).toBeInTheDocument();

    await choose(user, within(row(1)).getByRole("combobox", { name: "Column" }), "Coils");
    await choose(user, within(row(1)).getByRole("combobox", { name: "Comparison" }), "is at least (≥)");
    await user.type(within(row(1)).getByRole("textbox", { name: "Value" }), "abc");
    expect(within(row(1)).getByText("Enter a number.")).toBeInTheDocument();

    await user.click(within(row(1)).getByRole("button", { name: "Remove condition 1" }));
    await user.type(screen.getByRole("textbox", { name: /Rule name/ }), "Big scans");
    await user.click(screen.getByRole("button", { name: "Save rule" }));
    expect(screen.getByText("Add at least one condition.")).toBeInTheDocument();
    expect(onSaved).not.toHaveBeenCalled();
  });

  it("saves a new rule as a C5 rule and hands it back", async () => {
    const { user, onSaved } = renderRule();
    const bodies = capture("POST", /\/rules$/);
    await ready();
    await user.type(screen.getByRole("textbox", { name: /Rule name/ }), "Ignore junk scans");
    await fillGarbageFlag(user, "Y");
    await user.click(screen.getByRole("button", { name: "Save rule" }));
    await waitFor(() => {
      expect(onSaved).toHaveBeenCalledWith(expect.objectContaining({ name: "Ignore junk scans", review_state: "confirmed" }));
    }, SLOW);
    expect(bodies[0]).toEqual({
      name: "Ignore junk scans",
      description: null,
      rule_type: "exclusion",
      dataset_id: DATASET.scans.id,
      time_scope: "none",
      output: null,
      condition: {
        version: 1,
        dataset_id: DATASET.scans.id,
        rule_type: "exclusion",
        per: null,
        entity_field_id: null,
        date_field_id: null,
        where: { all: [{ field_id: BUILDER_FIELD.garbageFlag, op: "eq", value: "Y" }] },
      },
    });
  });

  it("builds per-month calculations, groups and result labels", async () => {
    const { user, onSaved } = renderRule();
    const bodies = capture("POST", /\/rules$/);
    await ready();
    await user.type(screen.getByRole("textbox", { name: /Rule name/ }), "Busy retailer");
    await user.click(screen.getByRole("radio", { name: /Put records into groups/ }));
    await user.click(screen.getByRole("button", { name: "Advanced" }));
    await choose(user, screen.getByRole("combobox", { name: "For each" }), "Retailer");
    await choose(user, screen.getByRole("combobox", { name: "Per" }), "Month");
    expect(screen.getByRole("combobox", { name: "Date column" })).toHaveDisplayValue("Scan Date");

    await choose(user, within(row(1)).getByRole("combobox", { name: "Calculation" }), "Number of");
    await choose(user, within(row(1)).getByRole("combobox", { name: "Column" }), "Scan Code");
    await choose(user, within(row(1)).getByRole("combobox", { name: "Comparison" }), "is at least (≥)");
    await user.type(within(row(1)).getByRole("textbox", { name: "Value" }), "20");

    await user.click(screen.getByRole("button", { name: /^Add group/ }));
    const group = screen.getByRole("group", { name: "Group 1" });
    expect(within(group).queryByRole("button", { name: /Add group/ })).not.toBeInTheDocument();
    expect(within(group).queryByRole("combobox", { name: "Calculation" })).not.toBeInTheDocument();
    const inner = within(group).getByRole("group", { name: "Condition 1 in group 1" });
    await choose(user, within(inner).getByRole("combobox", { name: "Column" }), "Verified");
    await choose(user, within(inner).getByRole("combobox", { name: "Comparison" }), "is");
    await choose(user, within(inner).getByRole("combobox", { name: "Value" }), "Yes");

    await user.clear(screen.getByRole("textbox", { name: /^Matching records are/ }));
    await user.type(screen.getByRole("textbox", { name: /^Matching records are/ }), "Busy");
    await user.clear(screen.getByRole("textbox", { name: "Others are" }));
    await user.type(screen.getByRole("textbox", { name: "Others are" }), "Quiet");

    const preview = screen.getByRole("region", { name: "Preview" });
    expect(await within(preview).findByText(/^[\d,]+ of [\d,]+ retailers are Busy \([\d.]+%\)$/, {}, SLOW)).toBeInTheDocument();
    expect(within(preview).getByText(/latest complete month/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Save rule" }));
    await waitFor(() => {
      expect(onSaved).toHaveBeenCalled();
    }, SLOW);
    expect(bodies[0]).toMatchObject({
      rule_type: "classification",
      time_scope: "per_month",
      output: { match: "Busy", else: "Quiet" },
      condition: {
        rule_type: "classification",
        per: "month",
        entity_field_id: BUILDER_FIELD.retailerRef,
        date_field_id: BUILDER_FIELD.scanDate,
        where: {
          all: [
            { field_id: BUILDER_FIELD.scanCode, op: "ge", value: 20, agg: "count" },
            { any: [{ field_id: BUILDER_FIELD.verified, op: "eq", value: "true" }] },
          ],
        },
      },
    });
  });

  it("opens an existing rule and saves the edit with PUT", async () => {
    const { user, onSaved } = renderRule(RULE_IDS.junkScans);
    const bodies = capture("PUT", /\/rules\//);
    await ready();
    expect(screen.getByRole("dialog", { name: "Edit business rule" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: /Rule name/ })).toHaveValue("Exclude junk scans");
    expect(within(row(1)).getByRole("combobox", { name: "Column" })).toHaveDisplayValue("Garbage Flag");
    expect(within(row(1)).getByRole("combobox", { name: "Value" })).toHaveValue("Y");
    await user.type(screen.getByRole("textbox", { name: "Description" }), " Checked with sales.");
    await user.click(screen.getByRole("button", { name: "Save rule" }));
    await waitFor(() => {
      expect(onSaved).toHaveBeenCalledWith(expect.objectContaining({ id: RULE_IDS.junkScans }));
    }, SLOW);
    expect(bodies[0]).toMatchObject({ name: "Exclude junk scans", description: "Ignore scans where Garbage flag = Y. Checked with sales." });
  });

  it("explains a taken name (409) next to the name", async () => {
    const { user, onSaved } = renderRule();
    await ready();
    await user.type(screen.getByRole("textbox", { name: /Rule name/ }), "Exclude cancelled orders");
    await fillGarbageFlag(user, "Y");
    await user.click(screen.getByRole("button", { name: "Save rule" }));
    await waitFor(() => {
      expect(screen.getByRole("textbox", { name: /Rule name/ })).toHaveAccessibleDescription(
        "A rule with this name already exists. Choose another name.",
      );
    }, SLOW);
    expect(onSaved).not.toHaveBeenCalled();
  });

  it("explains a refused rule (422) in plain words", async () => {
    server.use(
      http.post("*/api/rules", () =>
        HttpResponse.json(errorBody("validation_error", "This value does not fit a number column."), { status: 422 }),
      ),
    );
    const { user } = renderRule();
    await ready();
    await user.type(screen.getByRole("textbox", { name: /Rule name/ }), "Junk");
    await fillGarbageFlag(user, "Y");
    await user.click(screen.getByRole("button", { name: "Save rule" }));
    const alert = await screen.findByRole("alert", {}, SLOW);
    expect(alert).toHaveTextContent("We couldn't save this rule.");
    expect(alert).toHaveTextContent("This value does not fit a number column.");
  });

  it("asks before discarding changes; closes straight away when nothing changed", async () => {
    const first = renderRule();
    await ready();
    await first.user.keyboard("{Escape}");
    expect(first.onClose).toHaveBeenCalledTimes(1);
  });

  it("Discard changes? keeps editing or discards", async () => {
    const { user, onClose } = renderRule();
    await ready();
    await user.type(screen.getByRole("textbox", { name: /Rule name/ }), "Half done");
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    const ask = screen.getByRole("alertdialog", { name: "Discard changes?" });
    await user.click(within(ask).getByRole("button", { name: "Keep editing" }));
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByRole("textbox", { name: /Rule name/ })).toHaveValue("Half done");

    await user.keyboard("{Escape}");
    await user.click(within(screen.getByRole("alertdialog", { name: "Discard changes?" })).getByRole("button", { name: "Discard changes" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("works with the keyboard: pick a real value with arrows and Enter", async () => {
    const { user } = renderRule();
    await ready();
    await choose(user, within(row(1)).getByRole("combobox", { name: "Column" }), "Garbage Flag");
    await choose(user, within(row(1)).getByRole("combobox", { name: "Comparison" }), "is");
    const box = within(row(1)).getByRole("combobox", { name: "Value" });
    box.focus();
    await user.keyboard("{ArrowDown}");
    await within(within(row(1)).getByRole("listbox", { name: "Value" })).findAllByRole("option", {}, SLOW);
    await user.keyboard("{Escape}");
    expect(screen.getByRole("dialog", { name: "Create a business rule" })).toBeInTheDocument();
    await user.keyboard("{ArrowDown}{Enter}");
    expect(box).toHaveValue("N");
    await user.tab();
    expect(within(row(1)).getByRole("button", { name: "Remove condition 1" })).toHaveFocus();
  });
});
