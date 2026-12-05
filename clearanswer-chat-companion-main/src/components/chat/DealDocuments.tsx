import { Eye, Loader2, Lock, LockOpen, Trash2, Upload } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { IconAction } from "@/components/chat/IconAction";
import { StatusBadge } from "@/components/documents/StatusBadge";
import {
  deleteDocument,
  documentViewUrl,
  findDeal,
  listDealDocuments,
  setDocumentLock,
  uploadDealDocument,
} from "@/lib/documents-api";
import { DocumentsApiError, type DealRef, type DocumentItem } from "@/lib/documents-types";
import { cn } from "@/lib/utils";

const MAX_BYTES = 20 * 1024 * 1024;
const POLL_MS = 3000;

function message(error: unknown): string {
  return error instanceof DocumentsApiError ? error.message : "Something went wrong. Try again.";
}

function shortDate(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? ""
    : d.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

/**
 * "Documents" in a deal's row card: the deal's PDFs with their status, an eye to open one (a link that works for a few
 * minutes), the padlock (locked = only people who can see the deal; unlocked = everyone in the deal's region) and
 * delete. Shown only when the row names exactly one deal this user can see; otherwise renders nothing.
 */
export function DealDocuments({ dealName }: { dealName: string }) {
  const [deal, setDeal] = useState<DealRef | null | undefined>(undefined);
  const [docs, setDocs] = useState<DocumentItem[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState<{ name: string; percent: number } | null>(null);
  const [confirm, setConfirm] = useState<{ kind: "unlock" | "delete"; doc: DocumentItem } | null>(
    null,
  );
  const fileRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    let live = true;
    findDeal(dealName)
      .then((found) => live && setDeal(found))
      .catch(() => live && setDeal(null));
    return () => {
      live = false;
    };
  }, [dealName]);

  const reload = useCallback(async (dealId: string) => {
    try {
      setDocs(await listDealDocuments(dealId));
    } catch (e) {
      setError(message(e));
    }
  }, []);

  useEffect(() => {
    if (deal) void reload(deal.deal_id);
  }, [deal, reload]);

  // While a document is still being read, check again every few seconds.
  const processing = docs.some((d) => d.status === "processing");
  useEffect(() => {
    if (!deal || !processing) return;
    const timer = window.setInterval(() => void reload(deal.deal_id), POLL_MS);
    return () => window.clearInterval(timer);
  }, [deal, processing, reload]);

  if (!deal) return null;

  const onFile = async (file: File | undefined) => {
    if (!file) return;
    setError(null);
    if (!file.name.toLowerCase().endsWith(".pdf")) return setError("Only PDF files are supported.");
    if (file.size > MAX_BYTES) return setError("That file is too large. The limit is 20 MB.");
    setUploading({ name: file.name, percent: 0 });
    try {
      const doc = await uploadDealDocument(deal.deal_id, file, (percent) =>
        setUploading({ name: file.name, percent }),
      );
      setDocs((prev) => [doc, ...prev.filter((d) => d.doc_id !== doc.doc_id)]);
    } catch (e) {
      setError(message(e));
    } finally {
      setUploading(null);
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  const view = async (doc: DocumentItem) => {
    setError(null);
    // Open the tab now (still inside the click, so it is not blocked), then send it to the PDF.
    const tab = window.open("", "_blank");
    try {
      const url = await documentViewUrl(doc.doc_id);
      if (tab) {
        tab.opener = null;
        tab.location.href = url;
      } else {
        window.open(url, "_blank", "noopener");
      }
    } catch (e) {
      tab?.close();
      setError(message(e));
    }
  };

  const setLock = async (doc: DocumentItem, locked: boolean) => {
    setError(null);
    setConfirm(null);
    try {
      const updated = await setDocumentLock(doc.doc_id, locked);
      setDocs((prev) => prev.map((d) => (d.doc_id === doc.doc_id ? updated : d)));
    } catch (e) {
      setError(message(e));
    }
  };

  const remove = async (doc: DocumentItem) => {
    setError(null);
    setConfirm(null);
    try {
      await deleteDocument(doc.doc_id);
      setDocs((prev) => prev.filter((d) => d.doc_id !== doc.doc_id));
    } catch (e) {
      setError(message(e));
    }
  };

  return (
    <section aria-label={`Documents of ${deal.deal_name}`} className="space-y-2 py-3">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">
          Documents <span className="font-normal text-muted-foreground">({docs.length})</span>
        </h3>
        <button
          type="button"
          onClick={() => fileRef.current?.click()}
          disabled={uploading !== null}
          className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-primary px-2.5 text-xs font-semibold text-primary transition-colors hover:bg-primary/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50"
        >
          <Upload className="size-3.5" aria-hidden="true" />
          Upload PDF
        </button>
        <input
          ref={fileRef}
          type="file"
          accept="application/pdf,.pdf"
          className="sr-only"
          tabIndex={-1}
          aria-label="Choose a PDF for this deal"
          onChange={(e) => void onFile(e.target.files?.[0])}
        />
      </div>

      {uploading ? (
        <p className="flex items-center gap-1.5 text-xs text-muted-foreground" role="status">
          <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
          Uploading {uploading.name} · {uploading.percent}%
        </p>
      ) : null}
      {error ? (
        <p className="text-xs text-destructive" role="alert">
          {error}
        </p>
      ) : null}
      {docs.length === 0 && !uploading ? (
        <p className="text-xs text-muted-foreground">
          No documents yet. New uploads are locked: only people who can see this deal see them.
        </p>
      ) : null}

      <ul className="space-y-1.5">
        {docs.map((doc) => (
          <li
            key={doc.doc_id}
            className="flex items-center gap-1.5 rounded-lg border border-border px-2.5 py-1.5"
          >
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm" title={doc.filename}>
                {doc.filename}
              </p>
              <p className="truncate text-[11px] text-muted-foreground">
                {doc.owner_name} · {shortDate(doc.uploaded_at)}
                {doc.locked === false ? ` · shared with ${doc.region}` : ""}
              </p>
            </div>
            {doc.status !== "ready" ? <StatusBadge status={doc.status} /> : null}
            {doc.status === "ready" ? (
              <IconAction label={`Open ${doc.filename}`} onClick={() => void view(doc)}>
                <Eye aria-hidden="true" />
              </IconAction>
            ) : null}
            {doc.locked !== null ? (
              doc.can_lock ? (
                <IconAction
                  label={
                    doc.locked
                      ? "Locked: only people who can see this deal. Click to share with the region"
                      : `Unlocked: everyone in ${doc.region} can see it. Click to lock`
                  }
                  onClick={() =>
                    doc.locked ? setConfirm({ kind: "unlock", doc }) : void setLock(doc, true)
                  }
                  pressed={doc.locked}
                  tooltipSide="left"
                >
                  {doc.locked ? <Lock aria-hidden="true" /> : <LockOpen aria-hidden="true" />}
                </IconAction>
              ) : (
                <span
                  className={cn(
                    "inline-flex size-7 items-center justify-center [&_svg]:size-4",
                    doc.locked ? "text-primary" : "text-muted-foreground",
                  )}
                  title={
                    doc.locked
                      ? "Locked: only people who can see this deal"
                      : `Shared with ${doc.region}`
                  }
                >
                  {doc.locked ? (
                    <Lock aria-label="Locked" />
                  ) : (
                    <LockOpen aria-label="Shared with the region" />
                  )}
                </span>
              )
            ) : null}
            {doc.can_delete ? (
              <IconAction
                label={`Delete ${doc.filename}`}
                onClick={() => setConfirm({ kind: "delete", doc })}
                tooltipSide="left"
              >
                <Trash2 aria-hidden="true" />
              </IconAction>
            ) : null}
          </li>
        ))}
      </ul>

      {confirm ? (
        <div
          role="alertdialog"
          aria-label={confirm.kind === "unlock" ? "Share with the region" : "Delete document"}
          className="space-y-2 rounded-xl border border-brand-orange/40 bg-brand-orange/5 p-3 text-xs"
        >
          <p className="font-semibold text-sm">
            {confirm.kind === "unlock"
              ? `Share ${confirm.doc.filename} with ${confirm.doc.region}?`
              : `Delete ${confirm.doc.filename}?`}
          </p>
          <p className="leading-relaxed text-muted-foreground">
            {confirm.kind === "unlock"
              ? `Everyone in ${confirm.doc.region} will be able to see this file, also people who can't see this deal. They see only the file name, never the deal.`
              : "It is removed for everyone, and Cleo stops using it."}
          </p>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setConfirm(null)}
              className="h-8 rounded-lg border border-border bg-background px-3 text-xs focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              {confirm.kind === "unlock" ? "Keep locked" : "Cancel"}
            </button>
            <button
              type="button"
              onClick={() =>
                confirm.kind === "unlock"
                  ? void setLock(confirm.doc, false)
                  : void remove(confirm.doc)
              }
              className="h-8 rounded-lg bg-[#b5540f] px-3 text-xs font-semibold text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              {confirm.kind === "unlock" ? `Share with ${confirm.doc.region}` : "Delete"}
            </button>
          </div>
        </div>
      ) : null}
    </section>
  );
}
