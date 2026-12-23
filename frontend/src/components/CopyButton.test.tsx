import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { CopyButton } from "./CopyButton";

describe("CopyButton", () => {
  it("copies the text and confirms", async () => {
    const user = userEvent.setup(); // provides a working test clipboard
    render(<CopyButton text={"20.204.118.10\n20.204.118.11"} label="Copy IP addresses" />);

    await user.click(screen.getByRole("button", { name: "Copy IP addresses" }));

    expect(await screen.findByText("Copied")).toBeInTheDocument();
    expect(await navigator.clipboard.readText()).toBe("20.204.118.10\n20.204.118.11");
  });
});
