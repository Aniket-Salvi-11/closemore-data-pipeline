import {
  act,
  createEvent,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { ResultTable } from "@/components/chat/ResultTable";
import { RowCardArea, RowCardSource } from "@/components/chat/RowCard";
import { cardHeadingColumn, rowCardText } from "@/lib/row-card";
import { setRowNumberMode } from "@/lib/row-number-pref";

const contacts = {
  columns: ["Contact_ID", "Created", "Organization", "Contact Type", "Value"],
  rows: [
    ["c-1", "2026-08-05", "Stark Industries", "Lead", 300],
    ["c-2", "2026-08-05", "Massive Dynamic", "Customer", 100],
    ["c-3", "2026-09-25", "ZARA", "Lead", 400],
    ["c-4", "2026-09-25", "H&M", "Lead", 200],
    ["c-5", "2026-10-01", "Orion Labs", "Customer", 50],
    ["c-6", "2026-10-02", "Zenith", "Lead", 75],
  ],
  truncated: false,
};

afterEach(() => act(() => setRowNumberMode("position")));

function bodyRow(name: string) {
  return screen.getByRole("cell", { name }).closest("tr") as HTMLTableRowElement;
}
const card = () => screen.queryByRole("dialog", { name: /^Row details/ });
function cardTitle() {
  return within(card() as HTMLElement).getByRole("heading").textContent;
}
function cardValue(label: string) {
  const dl = (card() as HTMLElement).querySelector("dl") as HTMLElement;
  const dt = within(dl).getByText(label, { selector: "dt" });
  return dt.nextElementSibling?.textContent;
}

describe("row detail card: helpers", () => {
  it("heading: pinned column, else first text column that is not an id, else none", () => {
    expect(cardHeadingColumn(contacts, null)).toBe(2); // Contact_ID is an id, Created is a date
    expect(cardHeadingColumn(contacts, 3)).toBe(3);
    expect(
      cardHeadingColumn({ columns: ["Amount"], rows: [[5]], truncated: false }, null),
    ).toBeNull();
  });

  it("copy text is one 'Column: value' line per field", () => {
    expect(
      rowCardText([
        { label: "Organization", text: "ZARA" },
        { label: "Value", text: "400" },
      ]),
    ).toBe("Organization: ZARA\nValue: 400");
  });
});

describe("row detail card: opening and moving", () => {
  it("a click on a row opens the card with every column; the heading is the first name column", () => {
    render(<ResultTable table={contacts} />);
    fireEvent.click(bodyRow("ZARA"));
    expect(card()).toBeInTheDocument();
    expect(cardTitle()).toBe("ZARA");
    expect(cardValue("Contact_ID")).toBe("c-3");
    expect(cardValue("Created")).toBe("2026-09-25");
    expect(cardValue("Value")).toBe("400");
    expect(screen.getByText("Row 3 of 6")).toBeInTheDocument();
    expect(bodyRow("ZARA")).toHaveAttribute("data-selected");
  });

  it("does not open after a swipe / drag (pointer moved), or on Enter it does", () => {
    render(<ResultTable table={contacts} />);
    const row = bodyRow("H&M");
    // jsdom has no PointerEvent, so set the coordinates on the event by hand.
    const down = createEvent.pointerDown(row);
    Object.defineProperties(down, { clientX: { value: 10 }, clientY: { value: 10 } });
    fireEvent(row, down);
    fireEvent.click(row, { clientX: 60, clientY: 10 });
    expect(card()).toBeNull();
    fireEvent.keyDown(row, { key: "Enter" });
    expect(cardTitle()).toBe("H&M");
  });

  it("‹ › and the arrow keys move between rows; the ends are disabled", () => {
    render(<ResultTable table={contacts} />);
    fireEvent.click(bodyRow("Stark Industries"));
    expect(screen.getByRole("button", { name: "Previous row" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Next row" }));
    expect(cardTitle()).toBe("Massive Dynamic");
    fireEvent.keyDown(screen.getByRole("button", { name: "Next row" }), { key: "ArrowRight" });
    expect(cardTitle()).toBe("ZARA");
  });

  it("follows the sort on screen and keeps the same record open when re-sorted", () => {
    render(<ResultTable table={contacts} />);
    fireEvent.click(bodyRow("ZARA"));
    fireEvent.click(screen.getByRole("button", { name: "Value" })); // ascending: 50,75,100,200,300,400
    expect(cardTitle()).toBe("ZARA");
    expect(screen.getByText("Row 6 of 6")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next row" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Previous row" }));
    expect(cardTitle()).toBe("Stark Industries");
  });

  it("pinning a column makes it the heading at once", () => {
    render(<ResultTable table={contacts} />);
    fireEvent.click(bodyRow("ZARA"));
    fireEvent.click(screen.getByRole("button", { name: "Pin Contact Type" }));
    expect(cardTitle()).toBe("Lead");
  });

  it("search: moves only through matches, and closes when the open record is hidden", async () => {
    render(<ResultTable table={contacts} />);
    const search = screen.getByRole("searchbox", { name: "Search this table" });
    fireEvent.change(search, { target: { value: "lead" } });
    fireEvent.click(bodyRow("ZARA"));
    expect(screen.getByText("Row 2 of 4 (filtered)")).toBeInTheDocument();
    fireEvent.change(search, { target: { value: "customer" } });
    await waitFor(() => expect(card()).toBeNull());
  });

  it("Esc and ✕ close the card", async () => {
    render(<ResultTable table={contacts} />);
    fireEvent.click(bodyRow("ZARA"));
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(card()).toBeNull());
    fireEvent.click(bodyRow("H&M"));
    fireEvent.click(screen.getByRole("button", { name: "Close details" }));
    await waitFor(() => expect(card()).toBeNull());
  });
});

describe("row detail card: inside the chat", () => {
  it("one card at a time across tables, and it says which question the table answered", () => {
    const other = {
      columns: ["Deal Name", "Stage"],
      rows: [
        ["Alpha", "Lead"],
        ["Beta", "Won"],
      ],
      truncated: false,
    };
    render(
      <RowCardArea mode="sheet">
        <RowCardSource value={{ question: "Show contacts", time: "14:12" }}>
          <ResultTable table={contacts} />
        </RowCardSource>
        <RowCardSource value={{ question: "Show deals", time: "14:20" }}>
          <ResultTable table={other} />
        </RowCardSource>
      </RowCardArea>,
    );
    fireEvent.click(bodyRow("ZARA"));
    expect(screen.getByText("From: Show contacts · 14:12")).toBeInTheDocument();
    fireEvent.click(bodyRow("Beta"));
    expect(screen.getAllByRole("dialog", { name: /^Row details/ })).toHaveLength(1);
    expect(cardTitle()).toBe("Beta");
    expect(screen.getByText("From: Show deals · 14:20")).toBeInTheDocument();
    expect(bodyRow("ZARA")).not.toHaveAttribute("data-selected");
  });

  it("side mode moves the content aside while a card is open", () => {
    const { container } = render(
      <RowCardArea mode="side">
        <ResultTable table={contacts} />
      </RowCardArea>,
    );
    const content = container.querySelector("[data-row-card-content]") as HTMLElement;
    expect(content.className).not.toMatch(/mr-\[/);
    fireEvent.click(bodyRow("ZARA"));
    expect(content.className).toMatch(/mr-\[/);
  });
  it("full screen and the zoomed table use a wider side card (420 px)", () => {
    const { container } = render(
      <RowCardArea mode="side" wide>
        <ResultTable table={contacts} />
      </RowCardArea>,
    );
    fireEvent.click(bodyRow("ZARA"));
    const content = container.querySelector("[data-row-card-content]") as HTMLElement;
    expect(content.className).toContain("mr-[min(420px,88%)]");
    expect(card()?.className).toContain("w-[min(420px,88%)]");
  });
});
