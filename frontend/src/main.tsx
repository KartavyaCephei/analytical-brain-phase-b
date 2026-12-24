import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
// First: it sets the order of the CSS layers. A later place lets the reset win over boxes and buttons.
import "./styles/index.css";
import { App } from "./App";
import { startTheme } from "./styles/theme";

const root = document.getElementById("root");
if (root === null) throw new Error("The page has no #root element.");
const place = root;

function render() {
  startTheme();
  createRoot(place).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
}

// Mock mode (`npm run dev:mocks`, Playwright): MSW answers the API. A normal build has no mocks in it.
if (import.meta.env.MODE === "mocks") {
  void import("./mocks/browser").then(({ startMocks }) => startMocks()).then(render);
} else {
  render();
}
