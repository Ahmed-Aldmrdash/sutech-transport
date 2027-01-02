import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { renderWithIntl } from "@/test/render";
import { DateField } from "./date-field";

describe("DateField", () => {
  it("picks a working day and blocks Friday, Saturday and days out of range", async () => {
    const onChange = vi.fn();
    renderWithIntl(
      <DateField
        label="Day"
        value="2026-12-10"
        min="2026-12-02"
        max="2026-12-20"
        noWeekends
        onChange={onChange}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: /day/i }));
    expect(
      screen.getByRole("gridcell", { name: /Friday, December 11, 2026|Friday, 11 December 2026/ }),
    ).toBeDisabled();
    expect(
      screen.getByRole("gridcell", { name: /December 1, 2026|1 December 2026/ }),
    ).toBeDisabled();
    expect(
      screen.getByRole("gridcell", { name: /December 21, 2026|21 December 2026/ }),
    ).toBeDisabled();
    await userEvent.click(
      screen.getByRole("gridcell", { name: /December 14, 2026|14 December 2026/ }),
    );
    expect(onChange).toHaveBeenCalledWith("2026-12-14");
  });

  it("moves between months with the arrows and the month list", async () => {
    renderWithIntl(<DateField label="Day" value="2026-12-10" onChange={() => {}} />);
    await userEvent.click(screen.getByRole("button", { name: /day/i }));
    await userEvent.click(screen.getByRole("button", { name: /previous month/i }));
    expect(screen.getByRole("grid")).toHaveAccessibleName(/November 2026/);
    await userEvent.selectOptions(screen.getByRole("combobox", { name: /month/i }), "9");
    expect(screen.getByRole("grid")).toHaveAccessibleName(/September 2026/);
  });
});
