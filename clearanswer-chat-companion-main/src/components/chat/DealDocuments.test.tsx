import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/documents-api", () => ({
  findDeal: vi.fn(),
  listDealDocuments: vi.fn(),
  uploadDealDocument: vi.fn(),
  setDocumentLock: vi.fn(),
  documentViewUrl: vi.fn(),
  deleteDocument: vi.fn(),
}));

import { DealDocuments } from "@/components/chat/DealDocuments";
import { dealNameOf } from "@/components/chat/RowCard";
import * as api from "@/lib/documents-api";
import type { DocumentItem } from "@/lib/documents-types";

const findDeal = vi.mocked(api.findDeal);
const list = vi.mocked(api.listDealDocuments);
const setLock = vi.mocked(api.setDocumentLock);
const viewUrl = vi.mocked(api.documentViewUrl);
const upload = vi.mocked(api.uploadDealDocument);

function doc(over: Partial<DocumentItem> = {}): DocumentItem {
  return {
    doc_id: "d1",
    filename: "Proposal.pdf",
    region: "Indore",
    owner_id: "seed-u-5",
    owner_name: "Priya Sharma",
    size: 10,
    uploaded_at: "2026-12-03T10:00:00Z",
    status: "ready",
    status_detail: null,
    can_delete: true,
    deal_id: "deal-1",
    deal_name: "ZARA - Deal",
    locked: true,
    can_lock: true,
    ...over,
  };
}

const field = (label: string, text: string) => ({ label, value: text, text, empty: !text });

describe("dealNameOf", () => {
  it("finds the deal name column, never a letter or another column", () => {
    expect(dealNameOf([field("Stage", "Lead"), field("Deal name", "ZARA - Deal")])).toBe(
      "ZARA - Deal",
    );
    expect(dealNameOf([field("Deal", "A"), field("Amount", "5")])).toBeNull();
    expect(dealNameOf([field("Contact", "Varun")])).toBeNull();
  });
});

describe("DealDocuments", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("shows nothing when the row is not one visible deal", async () => {
    findDeal.mockResolvedValueOnce(null);
    const { container } = render(<DealDocuments dealName="Unknown" />);
    await waitFor(() => expect(findDeal).toHaveBeenCalledWith("Unknown"));
    expect(container).toBeEmptyDOMElement();
    expect(list).not.toHaveBeenCalled();
  });

  it("lists the deal's documents; unlocking asks first, then shares with the region", async () => {
    findDeal.mockResolvedValueOnce({ deal_id: "deal-1", deal_name: "ZARA - Deal" });
    list.mockResolvedValueOnce([doc()]);
    setLock.mockResolvedValueOnce(doc({ locked: false }));
    render(<DealDocuments dealName="ZARA - Deal" />);
    expect(await screen.findByText("Proposal.pdf")).toBeInTheDocument();
    expect(list).toHaveBeenCalledWith("deal-1");

    fireEvent.click(
      screen.getByRole("button", { name: /Locked: only people who can see this deal/ }),
    );
    expect(screen.getByRole("alertdialog", { name: "Share with the region" })).toBeInTheDocument();
    expect(setLock).not.toHaveBeenCalled(); // nothing changes before the user confirms
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Share with Indore" }));
    });
    expect(setLock).toHaveBeenCalledWith("d1", false);
    expect(await screen.findByText(/shared with Indore/)).toBeInTheDocument();
  });

  it("without the right to switch it, the padlock is only shown, not a button", async () => {
    findDeal.mockResolvedValueOnce({ deal_id: "deal-1", deal_name: "ZARA - Deal" });
    list.mockResolvedValueOnce([doc({ can_lock: false, can_delete: false })]);
    render(<DealDocuments dealName="ZARA - Deal" />);
    await screen.findByText("Proposal.pdf");
    expect(screen.queryByRole("button", { name: /Locked/ })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Locked")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Delete/ })).not.toBeInTheDocument();
  });

  it("the eye opens the PDF through a short-lived link", async () => {
    findDeal.mockResolvedValueOnce({ deal_id: "deal-1", deal_name: "ZARA - Deal" });
    list.mockResolvedValueOnce([doc()]);
    viewUrl.mockResolvedValueOnce("https://s3.example/doc.pdf?sig=1");
    const tab = { opener: {}, location: { href: "" }, close: vi.fn() };
    const open = vi.spyOn(window, "open").mockReturnValue(tab as unknown as Window);
    render(<DealDocuments dealName="ZARA - Deal" />);
    await screen.findByText("Proposal.pdf");
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Open Proposal.pdf" }));
    });
    expect(viewUrl).toHaveBeenCalledWith("d1");
    expect(tab.location.href).toBe("https://s3.example/doc.pdf?sig=1");
    expect(tab.opener).toBeNull();
    open.mockRestore();
  });

  it("only PDFs are uploaded", async () => {
    findDeal.mockResolvedValueOnce({ deal_id: "deal-1", deal_name: "ZARA - Deal" });
    list.mockResolvedValueOnce([]);
    render(<DealDocuments dealName="ZARA - Deal" />);
    await screen.findByText(/No documents yet/);
    const input = screen.getByLabelText("Choose a PDF for this deal");
    fireEvent.change(input, { target: { files: [new File(["x"], "notes.txt")] } });
    expect(await screen.findByRole("alert")).toHaveTextContent("Only PDF files are supported.");
    expect(upload).not.toHaveBeenCalled();
  });
});
