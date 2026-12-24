import { screen, waitFor } from "@testing-library/react";
import { delay, http, HttpResponse } from "msw";
import { expect, it } from "vitest";
import { me } from "../mocks/me";
import { server } from "../mocks/server";
import { resetAuth, useAuth } from "../state/auth";
import { renderApp } from "../test/render";
import { tokenOf } from "../test/token";
import { api, ApiError } from "./client";

/** A server that knows one good token. */
function guarded() {
  const seen: (string | null)[] = [];
  server.use(
    http.get("/api/me", ({ request }) => {
      const sent = request.headers.get("Authorization");
      seen.push(sent);
      return sent === "Bearer good" ? HttpResponse.json(me) : HttpResponse.json({ detail: "unauthorized" }, { status: 401 });
    }),
  );
  return seen;
}

it("BLD-7: a 401 opens the token screen, and the page goes on with the new token", async () => {
  const seen = guarded();
  resetAuth("old");
  const { user } = renderApp("#ask");
  expect(await screen.findByRole("dialog", { name: "Paste your access token" })).toHaveTextContent("not accepted or has ended");
  await user.type(screen.getByLabelText("Access token"), "good");
  await user.click(screen.getByRole("button", { name: "Continue" }));
  expect(await screen.findByRole("heading", { name: "What would you like to know?" })).toBeVisible();
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(seen).toEqual(["Bearer old", "Bearer good"]);
});

it("BLD-7: without a token it asks for one, and a wrong one is refused", async () => {
  guarded();
  resetAuth(null);
  const { user } = renderApp("#ask");
  expect(await screen.findByRole("dialog")).toHaveTextContent("You need an access token");
  expect(screen.getByLabelText("Access token")).toHaveAttribute("type", "password");
  await user.type(screen.getByLabelText("Access token"), "wrong{Enter}");
  await waitFor(() => { expect(screen.getByRole("dialog")).toHaveTextContent("not accepted"); });
});

it("two requests that wait get the same new token", async () => {
  const good = tokenOf("user_1");
  const seen: (string | null)[] = [];
  server.use(
    http.get("/api/me", ({ request }) => {
      seen.push(request.headers.get("Authorization"));
      return seen.at(-1) === "Bearer " + good ? HttpResponse.json(me) : HttpResponse.json({ detail: "unauthorized" }, { status: 401 });
    }),
  );
  resetAuth(tokenOf("user_1", "tenant_a", { exp: 1 }));
  const both = Promise.all([api.me(), api.me()]);
  await waitFor(() => { expect(useAuth.getState().needed).toBe(true); });
  await delay(20);
  useAuth.getState().setToken(good);
  expect(await both).toEqual([me, me]);
  expect(seen.filter((s) => s === "Bearer " + good)).toHaveLength(2);
});

const kept = (s: Storage) => Array.from({ length: s.length }, (_, i) => s.getItem(s.key(i) ?? "")).join();
it("UI-7: the token is in sessionStorage and never in localStorage", () => {
  useAuth.getState().setToken("secret-token");
  expect(kept(sessionStorage)).toContain("secret-token");
  expect(kept(localStorage)).not.toContain("secret-token");
});

it("reads the code of {detail: code}, and copes with a body that is not JSON", async () => {
  server.use(http.get("/api/me", () => HttpResponse.json({ detail: "no_access" }, { status: 403 })));
  await expect(api.me()).rejects.toMatchObject({ status: 403, code: "no_access" });
  server.use(http.get("/api/me", () => new HttpResponse("<html>", { status: 502 })));
  await expect(api.me()).rejects.toMatchObject({ status: 502, code: "internal_error" });
  server.use(http.get("/api/me", () => HttpResponse.error()));
  await expect(api.me()).rejects.toEqual(new ApiError(0, "network"));
});

it("UI-6: shows one fixed sentence when /me is refused", async () => {
  server.use(http.get("/api/me", () => HttpResponse.json({ detail: "no_access" }, { status: 403 })));
  renderApp("#ask");
  expect(await screen.findByRole("alert")).toHaveTextContent("You have no access to any data. Ask your administrator.");
});
