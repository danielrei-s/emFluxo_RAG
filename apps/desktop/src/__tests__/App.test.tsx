import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { App } from "../App";

describe("App (smoke)", () => {
  it("mostra o título e o estado do motor", () => {
    render(<App />);
    expect(screen.getByRole("heading", { name: /emFluxo/i })).toBeTruthy();
    expect(screen.getByText(/motor local/i)).toBeTruthy();
  });
});
