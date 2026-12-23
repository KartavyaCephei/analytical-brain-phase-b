import { within } from "@testing-library/react";
import type { UserEvent } from "@testing-library/user-event";

/** Opens a dropdown and returns its list of choices. */
export async function openChoices(user: UserEvent, box: Element): Promise<HTMLElement> {
  await user.click(box);
  const list = document.getElementById(box.getAttribute("aria-controls") ?? "");
  if (list === null) throw new Error("This control has no list of choices");
  return list;
}

/** Opens a dropdown and picks the choice with this value or visible text. */
export async function choose(user: UserEvent, box: Element, wanted: string): Promise<void> {
  const list = await openChoices(user, box);
  const option = within(list)
    .getAllByRole("option")
    .find((o) => o.dataset.value === wanted || o.textContent === wanted);
  if (option === undefined) throw new Error(`No choice "${wanted}" in the list`);
  await user.click(option);
}
