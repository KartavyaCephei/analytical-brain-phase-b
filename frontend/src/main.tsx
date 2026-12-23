import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { AppProviders } from "./AppProviders";
import "./styles/index.css";

const rootElement = document.getElementById("root");
if (rootElement === null) {
  throw new Error("The page has no #root element.");
}
const root = rootElement;

function render() {
  createRoot(root).render(
    <StrictMode>
      <AppProviders>
        <App />
      </AppProviders>
    </StrictMode>,
  );
}

// Mock mode (`npm run dev:mocks`, Playwright): MSW answers the API with realistic data.
// The constant check lets production builds drop the mocks entirely.
if (import.meta.env.MODE === "mocks") {
  void import("./mocks/browser").then(({ startMocks }) => startMocks()).then(render);
} else {
  render();
}
