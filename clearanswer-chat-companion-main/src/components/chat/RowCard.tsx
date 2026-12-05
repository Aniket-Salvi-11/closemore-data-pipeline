import { Check, ChevronLeft, ChevronRight, Copy, X } from "lucide-react";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { DealDocuments } from "@/components/chat/DealDocuments";
import { useCopied } from "@/hooks/use-copied";
import { rowCardText } from "@/lib/row-card";
import { cn } from "@/lib/utils";

/**
 * Where a row detail card opens:
 * - "sheet": slides up from the bottom over the chat (small panel, phones);
 * - "side":  slides in on the right, 340 px, and the chat moves aside so the table stays visible
 *            (wide / full screen, and the fullscreen table view on a desktop).
 */
export type RowCardMode = "sheet" | "side";

interface RowCardContextValue {
  mode: RowCardMode;
  /** Side mode with lots of room (full screen, zoomed table): a wider card, 420 px instead of 340 px. */
  wide: boolean;
  /** The element the card is drawn into (a layer over the area). */
  host: HTMLElement | null;
  /** The table whose card is open. Only one card at a time per area. */
  activeId: string | null;
  setActiveId: (id: string | null | ((current: string | null) => string | null)) => void;
}

const RowCardContext = createContext<RowCardContextValue | null>(null);

/** The card area around the tables (null outside one: the card then shows under its table). */
export function useRowCardArea(): RowCardContextValue | null {
  return useContext(RowCardContext);
}

/** True on a desktop-sized window (same breakpoint as the panel sizes). */
export function useDesktopWidth(): boolean {
  const [desktop, setDesktop] = useState(() =>
    typeof window === "undefined" || !window.matchMedia
      ? true
      : window.matchMedia("(min-width: 640px)").matches,
  );
  useEffect(() => {
    if (!window.matchMedia) return;
    const query = window.matchMedia("(min-width: 640px)");
    const update = () => setDesktop(query.matches);
    update();
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);
  return desktop;
}

/**
 * The area in which a table's row detail card opens (the chat, or the fullscreen table view).
 * In side mode the content gets a right margin while a card is open, so it sits next to the card.
 */
export function RowCardArea({
  mode,
  wide = false,
  className,
  contentClassName,
  children,
}: {
  mode: RowCardMode;
  /** A wider side card (420 px) for full screen and the zoomed table. */
  wide?: boolean;
  className?: string;
  contentClassName?: string;
  children: ReactNode;
}) {
  const [host, setHost] = useState<HTMLElement | null>(null);
  const [activeId, setActiveIdState] = useState<string | null>(null);
  const setActiveId = useCallback(
    (id: string | null | ((current: string | null) => string | null)) => setActiveIdState(id),
    [],
  );
  const value = useMemo(
    () => ({ mode, wide, host, activeId, setActiveId }),
    [mode, wide, host, activeId, setActiveId],
  );
  const sideOpen = mode === "side" && activeId !== null;
  return (
    <RowCardContext.Provider value={value}>
      <div className={cn("relative flex min-h-0 flex-1 flex-col overflow-hidden", className)}>
        <div
          data-row-card-content=""
          className={cn(
            "flex min-h-0 flex-1 flex-col motion-safe:transition-[margin] motion-safe:duration-200 motion-safe:ease-out",
            sideOpen && (wide ? "mr-[min(420px,88%)]" : "mr-[min(340px,88%)]"),
            contentClassName,
          )}
        >
          {children}
        </div>
        {/* The card is drawn here, above the content. Clicks pass through except on the card itself.
            Hidden while no card is open: an empty layer over the chat made the browser repaint
            the tables late when scrolling (blank header / rows for a moment). */}
        <div
          ref={setHost}
          className={cn("pointer-events-none absolute inset-0 z-20", activeId === null && "hidden")}
        />
      </div>
    </RowCardContext.Provider>
  );
}

/** Which question a table answered, shown in its card ("From: … · 14:12"). */
export interface RowCardSourceInfo {
  question?: string;
  time?: string;
}

const RowCardSourceContext = createContext<RowCardSourceInfo>({});

export function RowCardSource({
  value,
  children,
}: {
  value: RowCardSourceInfo;
  children: ReactNode;
}) {
  return <RowCardSourceContext.Provider value={value}>{children}</RowCardSourceContext.Provider>;
}

export function useRowCardSource(): RowCardSourceInfo {
  return useContext(RowCardSourceContext);
}

export interface RowCardField {
  label: string;
  /** What is shown (may be a badge). */
  value: ReactNode;
  /** Plain text, for "Copy details". */
  text: string;
  empty: boolean;
}

interface RowCardViewProps {
  /** "sheet" / "side" inside an area; "inline" under the table when there is no area. */
  mode: RowCardMode | "inline";
  /** Side mode only: 420 px instead of 340 px. */
  wide?: boolean;
  title: string;
  /** "Row 3 of 4", "Row 2 of 3 (filtered)". */
  position: string;
  source?: RowCardSourceInfo;
  fields: RowCardField[];
  onPrev?: (() => void) | undefined;
  onNext?: (() => void) | undefined;
  onClose: () => void;
  /** True while the closing slide plays. */
  leaving: boolean;
  /** The table that owns this card (for its keyboard handling). */
  ownerId: string;
}

/**
 * The row detail card: the row's heading, its position, which question it answered, then every column
 * as "label | value" top to bottom (long values wrap; never any sideways scrolling), and "Copy details".
 * ‹ › move to the previous / next row; ✕ closes (Esc and a click outside are handled by the table).
 */
export function RowCardView({
  mode,
  wide = false,
  title,
  position,
  source,
  fields,
  onPrev,
  onNext,
  onClose,
  leaving,
  ownerId,
}: RowCardViewProps) {
  const { copied, copy } = useCopied();
  const button =
    "inline-flex size-8 shrink-0 items-center justify-center rounded-lg border border-border bg-background text-foreground transition-colors hover:bg-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default disabled:opacity-40 disabled:hover:bg-background";
  // ‹ › get an orange hover (the brand's second colour); ✕ stays neutral.
  const navButton = cn(
    button,
    "hover:border-brand-orange hover:bg-background hover:text-brand-orange disabled:hover:border-border disabled:hover:text-foreground",
  );
  const from = [source?.question?.trim(), source?.time].filter(Boolean).join(" · ");
  const dealName = dealNameOf(fields);
  return (
    <>
      {mode === "sheet" ? (
        <div
          aria-hidden="true"
          onClick={onClose}
          className={cn(
            "pointer-events-auto absolute inset-0 bg-foreground/20",
            leaving ? "animate-row-scrim-out" : "animate-row-scrim-in",
          )}
        />
      ) : null}
      <div
        role="dialog"
        aria-label={`Row details: ${title}`}
        // data-state="open": the Cleo panel then leaves Esc to this card instead of closing itself.
        data-state="open"
        data-row-card="open"
        data-row-card-owner={ownerId}
        className={cn(
          "pointer-events-auto flex flex-col bg-card text-card-foreground",
          mode === "sheet" &&
            cn(
              "absolute inset-x-0 bottom-0 max-h-[80%] rounded-t-2xl border-t-2 border-primary shadow-[0_-10px_30px_rgba(10,20,35,0.18)]",
              leaving ? "animate-row-card-down" : "animate-row-card-up",
            ),
          mode === "side" &&
            cn(
              "absolute inset-y-0 right-0 border-l border-border shadow-[-8px_0_24px_rgba(10,20,35,0.08)]",
              wide ? "w-[min(420px,88%)]" : "w-[min(340px,88%)]",
              leaving ? "animate-row-card-right-out" : "animate-row-card-right-in",
            ),
          mode === "inline" &&
            "relative mt-2 max-h-105 rounded-xl border border-border border-t-2 border-t-primary",
        )}
      >
        {mode === "sheet" ? (
          <div
            className="mx-auto mt-2 h-1 w-10 shrink-0 rounded-full bg-border"
            aria-hidden="true"
          />
        ) : null}
        <div className="flex shrink-0 items-start gap-1.5 border-b border-border px-4 py-3">
          <div className="min-w-0 flex-1">
            <h2 className="text-base font-semibold leading-snug tracking-tight wrap-anywhere">
              {title}
            </h2>
            <p className="text-xs text-muted-foreground">{position}</p>
            {from ? (
              <p className="mt-0.5 truncate text-xs text-muted-foreground" title={from}>
                From: {from}
              </p>
            ) : null}
          </div>
          <button
            type="button"
            onClick={onPrev}
            disabled={!onPrev}
            aria-label="Previous row"
            title="Previous row (←)"
            className={navButton}
          >
            <ChevronLeft className="size-4" aria-hidden="true" />
          </button>
          <button
            type="button"
            onClick={onNext}
            disabled={!onNext}
            aria-label="Next row"
            title="Next row (→)"
            className={navButton}
          >
            <ChevronRight className="size-4" aria-hidden="true" />
          </button>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close details"
            title="Close (Esc)"
            className={button}
          >
            <X className="size-4" aria-hidden="true" />
          </button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-4 py-1">
          <dl>
            {fields.map((field, i) => (
              <div
                key={`${field.label}-${i}`}
                className="grid grid-cols-[minmax(0,8.5rem)_minmax(0,1fr)] gap-3 border-b border-border py-2 text-sm last:border-b-0"
              >
                <dt className="text-muted-foreground wrap-anywhere">{field.label}</dt>
                <dd
                  className={cn(
                    "font-medium wrap-anywhere",
                    field.empty && "font-normal text-muted-foreground",
                  )}
                >
                  {field.value}
                </dd>
              </div>
            ))}
          </dl>
          {/* A deal's row: its documents (upload, open, padlock, delete). Nothing for other rows. */}
          {dealName ? (
            <div className="border-t border-border">
              <DealDocuments key={dealName} dealName={dealName} />
            </div>
          ) : null}
        </div>
        <div className="shrink-0 border-t border-border px-4 py-3">
          <button
            type="button"
            onClick={() => void copy(rowCardText(fields))}
            className="inline-flex h-9 items-center gap-1.5 whitespace-nowrap rounded-lg bg-primary px-3 text-sm font-medium text-primary-foreground transition-opacity hover:opacity-90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"
          >
            {copied ? (
              <Check className="size-4" aria-hidden="true" />
            ) : (
              <Copy className="size-4" aria-hidden="true" />
            )}
            {copied ? "Copied" : "Copy details"}
          </button>
        </div>
      </div>
    </>
  );
}

/** The deal this row is about: the value of its "Deal name" (or "Deal") column, if it is a real name. */
export function dealNameOf(fields: RowCardField[]): string | null {
  for (const field of fields) {
    const label = field.label
      .trim()
      .toLowerCase()
      .replace(/[_\s]+/g, " ");
    if (label !== "deal name" && label !== "deal") continue;
    const value = field.empty ? "" : field.text.trim();
    // "Deal" can also be the letter column of a "which one?" list (A, B ...): not a name.
    if (value.length > 1) return value;
  }
  return null;
}
