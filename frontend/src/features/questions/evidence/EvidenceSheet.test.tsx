import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { evidence } from "../../../mocks/evidence";
import { EvidenceSheet } from "./EvidenceSheet";

describe("EvidenceSheet", () => {
  it("is empty without evidence", () => {
    const { container } = render(<EvidenceSheet />);
    expect(container).toBeEmptyDOMElement();
  });

  it("EVI-3, EVI-5: shows the sent times, costs and models, SQL as code", () => {
    const { container } = render(<EvidenceSheet evidence={evidence} />);
    expect(screen.getByText("€0.0031")).toBeInTheDocument();
    expect(screen.getByText("3.10 s")).toBeInTheDocument();
    expect(screen.getAllByText("No AI")).toHaveLength(4);
    expect(container.querySelectorAll("pre")).toHaveLength(2);
  });

  it("CNV-9: a hidden turn shows only the sentence", () => {
    const { container } = render(<EvidenceSheet evidence={{ turn_id: "T-1", question: "A question", state: "hidden" }} />);
    expect(container).toHaveTextContent("You no longer have access to this answer.");
    expect(container).not.toHaveTextContent("A question");
  });
});
