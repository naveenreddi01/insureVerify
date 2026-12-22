import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { RecommendationBadge, RiskMeter } from "@/components/status-badges";

describe("badges", () => {
  it("labels recommendations in words, not colour alone", () => {
    render(<RecommendationBadge value="manual_investigation_required" />);
    expect(screen.getByText("Manual Investigation Required")).toBeInTheDocument();
  });
  it("shows not assessed when there is no recommendation", () => {
    render(<RecommendationBadge value={null} />);
    expect(screen.getByText("Not assessed")).toBeInTheDocument();
  });
  it("renders risk as a percentage", () => {
    render(<RiskMeter value={0.52} />);
    expect(screen.getByText("52%")).toBeInTheDocument();
  });
});
