import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { Schemas } from "../../../api/client";
import { ItemActions } from "./ItemActions";
import { ModelContext, type FullModelContext } from "./modelContext";

type Card = Schemas["ReviewCard"];

function setup(status: Card["status"] | null, onEdit?: () => void) {
  const act = vi.fn();
  const card = status === null ? undefined : ({ id: "card-1", status, section: "levels" } as unknown as Card);
  const context: FullModelContext = {
    showTechnical: false,
    canEditMetrics: false,
    canEditRules: false,
    canReview: true,
    notAvailable: () => undefined,
    cardFor: () => card,
    stateOf: (item) => item.review_state,
    canActOn: () => true,
    act,
  };
  render(
    <ModelContext.Provider value={context}>
      <ItemActions item={{ id: "item-1", card_id: "card-1", review_state: "auto_approved" }} name="Sales team" look="row" onEdit={onEdit} />
    </ModelContext.Provider>,
  );
  return { act, user: userEvent.setup() };
}

describe("ItemActions", () => {
  it("offers Confirm and Edit for an auto-approved item", async () => {
    const onEdit = vi.fn();
    const { act, user } = setup("auto_approved", onEdit);
    await user.click(screen.getByRole("button", { name: "Confirm Sales team" }));
    expect(act).toHaveBeenCalledWith("card-1", { action: "confirm" });
    await user.click(screen.getByRole("button", { name: "Edit Sales team" }));
    expect(onEdit).toHaveBeenCalled();
  });

  it("offers Undo and Edit for a confirmed item", () => {
    setup("confirmed", vi.fn());
    expect(screen.getByRole("button", { name: "Undo Sales team" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Edit Sales team" })).toBeInTheDocument();
  });

  it("offers Edit for an item the user added (no card)", () => {
    setup(null, vi.fn());
    expect(screen.getAllByRole("button").map((b) => b.textContent)).toEqual(["Edit"]);
  });

  it("shows no Edit when the panel gives none", () => {
    setup("confirmed");
    expect(screen.queryByRole("button", { name: "Edit Sales team" })).not.toBeInTheDocument();
  });
});
