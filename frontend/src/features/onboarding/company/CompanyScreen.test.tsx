import { choose } from "../../../test/choose";
import { screen, waitFor } from "@testing-library/react";
import { delay, http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import type { Schemas } from "../../../api/client";
import { errorBody } from "../../../mocks/data";
import { mockState } from "../../../mocks/handlers";
import { server } from "../../../mocks/server";
import { renderApp } from "../../../test/render";

const PATH = "/onboarding/company";

async function fill(user: ReturnType<typeof renderApp>["user"], name: string, website: string) {
  await user.type(await screen.findByLabelText(/Company name/), name);
  await user.type(screen.getByLabelText(/Company website/), website);
}

describe("Screen 1 · Company", () => {
  it("keeps setup focused on the company fields", async () => {
    renderApp(PATH);

    expect(
      await screen.findByRole("heading", { level: 1, name: "Set up your analytics" }),
    ).toBeInTheDocument();
    expect(screen.getByLabelText(/Company name/)).toBeEnabled();
    expect(screen.queryByText("What you'll need")).not.toBeInTheDocument();
    expect(screen.queryByText("How it works")).not.toBeInTheDocument();
    expect(screen.queryByText(/We read your public website/)).not.toBeInTheDocument();
    expect(screen.queryByText(/of your time left/)).not.toBeInTheDocument();
  });

  it("pre-fills country and currency from the browser, and both can be changed", async () => {
    const { user } = renderApp(PATH);

    const country = await screen.findByLabelText("Country");
    const currency = screen.getByLabelText("Currency");
    expect(country).toHaveAttribute("data-value", "US"); // jsdom's browser language is en-US
    expect(currency).toHaveAttribute("data-value", "USD");

    await choose(user, country, "IN");
    await choose(user, currency, "INR");
    expect(country).toHaveAttribute("data-value", "IN");
    expect(currency).toHaveAttribute("data-value", "INR");
  });

  it("explains missing or invalid fields next to them", async () => {
    const { user } = renderApp(PATH);

    await user.click(await screen.findByRole("button", { name: "Continue" }));

    expect(screen.getByLabelText(/Company name/)).toHaveAccessibleDescription(
      /Enter your company name/,
    );
    expect(screen.getByLabelText(/Company website/)).toHaveAccessibleDescription(
      /Enter your company website/,
    );
    expect(screen.getByLabelText(/Company name/)).toHaveAttribute("aria-invalid", "true");

    await fill(user, "A", "acme");
    await user.click(screen.getByRole("button", { name: "Continue" }));

    expect(screen.getByText("Use 2 to 100 characters.")).toBeInTheDocument();
    expect(screen.getByText("Enter a web address like acme.com.")).toBeInTheDocument();
    expect(mockState.stage).toBe("company"); // nothing was sent
  });

  it("saves the company and goes straight to Screen 2", async () => {
    let sent: Schemas["SaveCompanyRequest"] | null = null;
    server.events.on("request:start", ({ request }) => {
      if (request.method === "PUT") {
        void request
          .clone()
          .json()
          .then((body: unknown) => {
            sent = body as Schemas["SaveCompanyRequest"];
          });
      }
    });
    const { user } = renderApp(PATH);

    await fill(user, "  Acme Cables ", "acme-cables.example");
    await choose(user, screen.getByLabelText("Country"), "IN");
    await choose(user, screen.getByLabelText("Currency"), "INR");
    await user.click(screen.getByRole("button", { name: "Continue" }));

    expect(
      await screen.findByRole("heading", { level: 1, name: "Connect your database" }),
    ).toBeInTheDocument();
    expect(sent).toEqual({
      name: "Acme Cables",
      website: "acme-cables.example",
      country: "IN",
      currency: "INR",
    });
    expect(await screen.findByText("Acme Cables")).toBeInTheDocument(); // top bar
  });

  it("shows the server's website error next to the field", async () => {
    server.use(
      http.put("*/api/onboarding/company", () =>
        HttpResponse.json(errorBody("website_invalid", "Enter a web address like acme.com."), {
          status: 422,
        }),
      ),
    );
    const { user } = renderApp(PATH);

    await fill(user, "Acme Cables", "acme.example");
    await user.click(screen.getByRole("button", { name: "Continue" }));

    expect(await screen.findByLabelText(/Company website/)).toHaveAccessibleDescription(
      /Enter a web address like acme.com/,
    );
  });

  it("disables the form and shows progress while saving", async () => {
    server.use(
      http.put("*/api/onboarding/company", async () => {
        await delay("infinite");
        return HttpResponse.json({});
      }),
    );
    const { user } = renderApp(PATH);

    await fill(user, "Acme Cables", "acme.example");
    await user.click(screen.getByRole("button", { name: "Continue" }));

    const button = await screen.findByRole("button", { name: /Saving/ });
    expect(button).toBeDisabled();
    expect(screen.getByLabelText(/Company name/)).toBeDisabled();
    expect(screen.getByLabelText(/Company website/)).toBeDisabled();
  });

  it("says what went wrong when saving fails, and Retry tries again", async () => {
    server.use(http.put("*/api/onboarding/company", () => HttpResponse.error(), { once: true }));
    const { user } = renderApp(PATH);

    await fill(user, "Acme Cables", "acme.example");
    await user.click(screen.getByRole("button", { name: "Continue" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("We couldn't save this. Check your connection and try again.");
    await user.click(screen.getByRole("button", { name: "Retry" }));

    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 1, name: "Connect your database" })).toBeInTheDocument();
    });
  });
});
