import { ArrowDown, ArrowUp, ArrowUpDown, Pin, PinOff, Search, X } from "lucide-react";
import { useCallback, useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { FullscreenButton } from "@/components/chat/FullscreenButton";
import { PersonBadge } from "@/components/chat/PeopleChips";
import {
  RowCardView,
  useRowCardArea,
  useRowCardSource,
  type RowCardField,
} from "@/components/chat/RowCard";
import { ROW_CARD_CLOSE_MS, TAP_MAX_MOVE_PX, cardHeadingColumn } from "@/lib/row-card";
import { letterColumns, type PersonRef } from "@/lib/people";
import { CASCADE_TOTAL_MS, cascadeStyle } from "@/lib/cascade";
import { cn } from "@/lib/utils";
import {
  formatCell,
  getDisplayTable,
  numericColumns,
  type ResultTableData,
} from "@/lib/result-data";
import { setRowNumberMode, useRowNumberMode } from "@/lib/row-number-pref";
import {
  buildView,
  columnOrder,
  nextSort,
  numberedTable,
  rowNumber,
  setCopyView,
  type SortState,
} from "@/lib/table-view";

/** How many rows show at first, and how many more each "Show more" click adds. */
export const PAGE_SIZE = 50;
/** Tables with fewer rows than this get no search box (sorting still works). */
const SEARCH_MIN_ROWS = 6;

interface ResultTableProps {
  table: ResultTableData | null | undefined;
  /** True inside the fullscreen overlay: taller box, and no fullscreen button. */
  expanded?: boolean;
  /** Heading for the fullscreen overlay. */
  title?: string;
  /** Several-people answer: the "Person" column's letters show as coloured badges. */
  people?: PersonRef[] | undefined;
  /** Column pinned when the table opens (fullscreen starts with the inline table's pin). */
  initialPin?: number | null;
  /** True for a table in a brand-new answer: rows cascade in once. */
  animate?: boolean;
}

/** Wraps every match of `query` in a highlight. */
function highlight(text: string, query: string): ReactNode {
  const q = query.trim();
  if (!q) return text;
  const lower = text.toLowerCase();
  const needle = q.toLowerCase();
  const parts: ReactNode[] = [];
  let from = 0;
  let at = lower.indexOf(needle);
  while (at !== -1) {
    if (at > from) parts.push(text.slice(from, at));
    parts.push(
      <mark key={at} className="rounded-sm bg-brand-orange/25 text-foreground">
        {text.slice(at, at + needle.length)}
      </mark>,
    );
    from = at + needle.length;
    at = lower.indexOf(needle, from);
  }
  if (parts.length === 0) return text;
  if (from < text.length) parts.push(text.slice(from));
  return parts;
}

/**
 * Result rows under an answer.
 * - Click a column header to sort: ascending, descending, then back to the received order.
 * - The search box keeps only rows containing the text (any column) and highlights it.
 * - The first 50 matching rows show; "Show 50 more" reveals the next 50 (no new request).
 * - # shows the position on screen or the original row number (the viewer's choice).
 * - Click (tap) a row: its detail card opens with every column (see RowCard.tsx). Not after a scroll or
 *   swipe, and not while text is selected. The card follows the sort and search on screen; ‹ › move rows.
 * The header stays visible inside the table's own scroll box.
 */
export function ResultTable({
  table,
  expanded = false,
  title = "Table",
  people,
  initialPin = null,
  animate = false,
}: ResultTableProps) {
  const [visible, setVisible] = useState(PAGE_SIZE);
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<SortState | null>(null);
  // # is always locked; one more column can be pinned next to it.
  const [pinned, setPinned] = useState<number | null>(initialPin);
  // The cascade plays once, when the table first appears; any later change shows instantly.
  const [cascade, setCascade] = useState(animate);
  useEffect(() => {
    if (!cascade) return;
    const timer = setTimeout(() => setCascade(false), CASCADE_TOTAL_MS);
    return () => clearTimeout(timer);
  }, [cascade]);
  // True while the table is scrolled sideways: shows the edge shadow of the locked columns.
  const [scrolledX, setScrolledX] = useState(false);
  const mode = useRowNumberMode();
  const shown = getDisplayTable(table);

  const viewRows = useMemo(
    () => (shown ? buildView(shown, query, sort) : []),
    [shown, query, sort],
  );

  // ---- row detail card ----
  // The card of this table: which row (its original number), and whether its closing slide is playing.
  const area = useRowCardArea();
  const source = useRowCardSource();
  const cardId = useId();
  const [selected, setSelected] = useState<number | null>(null);
  const [leaving, setLeaving] = useState(false);
  const closeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const rowEls = useRef(new Map<number, HTMLTableRowElement>());
  const tableBoxRef = useRef<HTMLDivElement>(null);
  const pointerStart = useRef<{ x: number; y: number } | null>(null);
  const isActive = area ? area.activeId === cardId : true;
  const cardOpen = selected !== null && isActive;
  const position = selected === null ? -1 : viewRows.findIndex((r) => r.original === selected);

  useEffect(
    () => () => {
      if (closeTimer.current) clearTimeout(closeTimer.current);
    },
    [],
  );

  const openRow = useCallback(
    (original: number) => {
      if (closeTimer.current) clearTimeout(closeTimer.current);
      setLeaving(false);
      setSelected(original);
      area?.setActiveId(cardId);
    },
    [area, cardId],
  );

  const closeCard = useCallback(() => {
    if (closeTimer.current) clearTimeout(closeTimer.current);
    setLeaving(true);
    closeTimer.current = setTimeout(() => {
      const was = selected;
      setSelected(null);
      setLeaving(false);
      // Only if no other table has opened its card meanwhile.
      area?.setActiveId((current) => (current === cardId ? null : current));
      // Keyboard users go back to the row they came from.
      if (
        was !== null &&
        pageRoot(tableBoxRef.current).activeElement?.closest?.("[data-row-card]")
      ) {
        rowEls.current.get(was)?.focus({ preventScroll: true });
      }
    }, ROW_CARD_CLOSE_MS);
  }, [area, cardId, selected]);

  // Another table opened its card: this one's closes (one card at a time).
  useEffect(() => {
    if (area && area.activeId !== cardId && selected !== null) {
      if (closeTimer.current) clearTimeout(closeTimer.current);
      setSelected(null);
      setLeaving(false);
    }
  }, [area, cardId, selected]);

  // A search that hides the open record closes its card.
  useEffect(() => {
    if (cardOpen && !leaving && position === -1) closeCard();
  }, [cardOpen, leaving, position, closeCard]);

  // Keep the chosen row in view (also after ‹ ›, and once the chat has moved aside for the side card).
  useEffect(() => {
    if (!cardOpen || selected === null) return;
    const timer = setTimeout(() => {
      rowEls.current.get(selected)?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
    }, 230);
    return () => clearTimeout(timer);
  }, [cardOpen, selected]);

  const goTo = useCallback(
    (index: number) => {
      const row = viewRows[index];
      if (!row) return;
      // Moving past the rows shown so far reveals them, so the highlighted row is always on screen.
      setVisible((v) => (index < v ? v : Math.ceil((index + 1) / PAGE_SIZE) * PAGE_SIZE));
      openRow(row.original);
    },
    [viewRows, openRow],
  );

  // Esc closes the card; ← → move rows (only from the card or this table, never while typing elsewhere).
  useEffect(() => {
    if (!cardOpen || leaving) return;
    const onKey = (event: KeyboardEvent) => {
      // Inside the website widget (Shadow DOM) the event's target is the widget's host element:
      // the real element is the first one on the event's path, and lookups go through the shadow root.
      const target = (event.composedPath?.()[0] ?? event.target) as HTMLElement | null;
      const root = pageRoot(tableBoxRef.current);
      const cardEl = root.querySelector<HTMLElement>(
        `[data-row-card-owner="${CSS.escape(cardId)}"]`,
      );
      if (event.key === "Escape") {
        // A fullscreen table (or another pop-up) open over this card: Esc belongs to it.
        const overlay = root.querySelector(
          '[role="dialog"][data-state="open"]:not([data-row-card])',
        );
        if (overlay && cardEl && !overlay.contains(cardEl)) return;
        event.preventDefault();
        closeCard();
        return;
      }
      if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
      const inside =
        !!target && (!!cardEl?.contains(target) || !!tableBoxRef.current?.contains(target));
      if (!inside || target?.closest("input, textarea, [contenteditable=true]")) return;
      event.preventDefault();
      goTo(position + (event.key === "ArrowLeft" ? -1 : 1));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [cardOpen, leaving, cardId, closeCard, goTo, position]);

  // Copy / Copy all take exactly what is on screen (sorted, filtered, numbered).
  useEffect(() => {
    if (!shown) return;
    return setCopyView(shown, numberedTable(shown, viewRows, mode, pinned));
  }, [shown, viewRows, mode, pinned]);

  if (!shown) return null;

  const numeric = numericColumns(shown);
  const order = columnOrder(shown.columns.length, pinned);
  const hasPin = pinned !== null && pinned < shown.columns.length;
  // Sticky-left cells need a solid background so scrolled cells don't show through.
  const stickyBody =
    "sticky z-[1] bg-card group-hover/row:bg-[color-mix(in_oklab,var(--muted)_50%,var(--card))] group-data-selected/row:bg-[color-mix(in_oklab,var(--primary)_12%,var(--card))]";
  // No line at rest. While the table is scrolled sideways, a soft shadow fades in on the right
  // edge of the locked columns, so you can see where the fixed part ends.
  const edge = cn(
    "after:pointer-events-none after:absolute after:inset-y-0 after:-right-2 after:w-2 after:bg-linear-to-r after:from-foreground/10 after:to-transparent after:transition-opacity after:content-['']",
    scrolledX ? "after:opacity-100" : "after:opacity-0",
  );
  const pinWidth = expanded ? "max-w-[40vw]" : "max-w-[min(40vw,16rem)]";
  // Person / Deal / Contact / Product columns that hold the letters from the key.
  const letterCols = letterColumns(shown.columns, people);
  const total = shown.rows.length;
  const matches = viewRows.length;
  const rows = viewRows.slice(0, visible);
  const left = matches - rows.length;
  const searching = query.trim() !== "";
  const changed = searching || sort !== null;
  const showSearch = total >= SEARCH_MIN_ROWS;

  const onQuery = (value: string) => {
    setCascade(false);
    setQuery(value);
    setVisible(PAGE_SIZE);
  };

  // The open card: every column of the chosen row, in the table's column order.
  let card: ReactNode = null;
  const cardRow = cardOpen && position !== -1 ? viewRows[position] : undefined;
  if (cardRow) {
    const personAt = (col: number) => {
      const cell = cardRow.cells[col];
      return typeof cell === "string" ? letterCols.get(col)?.get(cell) : undefined;
    };
    const fields: RowCardField[] = shown.columns.map((label, col) => {
      const cell = cardRow.cells[col];
      const empty = cell === null || cell === undefined || cell === "";
      const person = personAt(col);
      const text = person ? `${String(cell)} · ${person.name}` : formatCell(cell ?? null);
      const value =
        person && typeof cell === "string" ? (
          <span className="inline-flex items-center gap-1.5">
            <PersonBadge letter={cell} title={person.name} />
            {person.name}
          </span>
        ) : (
          text
        );
      return { label, value, text, empty };
    });
    // Heading: the pinned column, else the first text column (a name), else "Row N".
    const headCol = cardHeadingColumn(shown, pinned);
    const headCell = headCol === null ? null : cardRow.cells[headCol];
    const headEmpty = headCell === null || headCell === undefined || headCell === "";
    const title =
      headCol === null || headEmpty
        ? `Row ${position + 1}`
        : (personAt(headCol)?.name ?? formatCell(headCell ?? null));
    const positionText =
      `Row ${position + 1} of ${matches}` +
      (searching ? " (filtered)" : "") +
      (mode === "original" && changed ? ` · original row ${cardRow.original}` : "");
    const view = (
      <RowCardView
        mode={area ? area.mode : "inline"}
        wide={area?.wide ?? false}
        title={title}
        position={positionText}
        source={source}
        fields={fields}
        onPrev={position > 0 ? () => goTo(position - 1) : undefined}
        onNext={position < matches - 1 ? () => goTo(position + 1) : undefined}
        onClose={closeCard}
        leaving={leaving}
        ownerId={cardId}
      />
    );
    // Inside the chat / fullscreen view the card is drawn in their card layer; on its own, under the table.
    card = area ? (area.host ? createPortal(view, area.host) : null) : view;
  }

  return (
    <div className={cn(!expanded && "mt-3")} data-testid="result-table">
      <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1.5 empty:hidden">
        {showSearch ? (
          <div className="relative w-full max-w-60">
            <Search
              className={cn(
                "pointer-events-none absolute left-2 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground",
                searching && "text-primary",
              )}
              aria-hidden="true"
            />
            <input
              type="search"
              value={query}
              onChange={(e) => onQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Escape") onQuery("");
              }}
              placeholder="Search this table"
              aria-label="Search this table"
              className={cn(
                "h-8 w-full rounded-md border border-input bg-background pl-7 pr-7 text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring [&::-webkit-search-cancel-button]:hidden",
                searching && "border-primary",
              )}
            />
            {searching ? (
              <button
                type="button"
                onClick={() => onQuery("")}
                aria-label="Clear search"
                className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-muted-foreground hover:text-foreground"
              >
                <X className="size-3.5" aria-hidden="true" />
              </button>
            ) : null}
          </div>
        ) : null}
        {searching ? (
          <span className="text-xs text-muted-foreground" role="status">
            {matches} of {total} rows
          </span>
        ) : null}
        {changed ? (
          <div
            role="group"
            aria-label="Row numbers"
            className="ml-auto flex items-center gap-1 text-xs text-muted-foreground"
          >
            <span>#:</span>
            {(["position", "original"] as const).map((m) => (
              <button
                key={m}
                type="button"
                aria-pressed={mode === m}
                onClick={() => setRowNumberMode(m)}
                className={cn(
                  "rounded px-1.5 py-0.5 hover:text-foreground",
                  mode === m && "bg-muted font-medium text-foreground",
                )}
              >
                {m === "position" ? "Position" : "Original row"}
              </button>
            ))}
          </div>
        ) : null}
        {expanded ? null : (
          <div className={cn(!changed && "ml-auto")}>
            <FullscreenButton title={title}>
              <ResultTable
                table={table}
                expanded
                title={title}
                people={people}
                initialPin={pinned}
              />
            </FullscreenButton>
          </div>
        )}
      </div>

      {/* isolate: keeps the sticky header's z-index inside this box, so it never covers the page header. */}
      <div
        ref={tableBoxRef}
        className="isolate overflow-hidden rounded-xl border border-border bg-card"
        // Scroll events don't bubble, but the capture phase still reaches this box.
        onScrollCapture={(e) => {
          const target = e.target as HTMLElement;
          if (target.tagName === "TABLE" || !target.querySelector?.("table")) return;
          const next = target.scrollLeft > 0;
          setScrolledX((prev) => (prev === next ? prev : next));
        }}
      >
        <Table
          aria-label="Query results"
          containerClassName={expanded ? "max-h-[72vh]" : "max-h-[420px]"}
          className="text-[13px]"
        >
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              {/* Corner cells stay fixed both ways, above everything else in the table. */}
              <TableHead
                scope="col"
                aria-label="Row number"
                className={cn(
                  "sticky left-0 top-0 z-[3] w-10 min-w-10 whitespace-nowrap bg-muted px-3 text-right text-muted-foreground",
                  "shadow-[inset_0_-1px_0_var(--border)]",
                  !hasPin && edge,
                )}
              >
                #
              </TableHead>
              {order.map((col) => {
                const column = shown.columns[col] ?? "";
                const dir = sort?.col === col ? sort.dir : null;
                const SortIcon = dir === "asc" ? ArrowUp : dir === "desc" ? ArrowDown : ArrowUpDown;
                const isPinned = col === pinned;
                const PinIcon = isPinned ? PinOff : Pin;
                return (
                  <TableHead
                    key={`${column}-${col}`}
                    scope="col"
                    aria-sort={dir === "asc" ? "ascending" : dir === "desc" ? "descending" : "none"}
                    className={cn(
                      "group/head sticky top-0 whitespace-nowrap bg-muted px-3 text-foreground",
                      isPinned
                        ? cn("left-10 z-[3] shadow-[inset_0_-1px_0_var(--border)]", edge, pinWidth)
                        : "z-[2] shadow-[inset_0_-1px_0_var(--border)]",
                      numeric[col] && "text-right",
                    )}
                  >
                    <span
                      className={cn(
                        "inline-flex max-w-full items-center gap-1",
                        numeric[col] && "flex-row-reverse",
                      )}
                    >
                      <button
                        type="button"
                        onClick={() => {
                          setCascade(false);
                          setSort((s) => nextSort(s, col));
                          setVisible(PAGE_SIZE);
                        }}
                        className={cn(
                          "group inline-flex min-w-0 items-center gap-1 rounded font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                          numeric[col] && "flex-row-reverse",
                        )}
                      >
                        <span className={cn(isPinned && "truncate")}>{column}</span>
                        <SortIcon
                          className={cn(
                            "size-3.5 shrink-0",
                            dir
                              ? "text-primary"
                              : "text-muted-foreground/0 group-hover:text-muted-foreground group-focus-visible:text-muted-foreground",
                          )}
                          aria-hidden="true"
                        />
                      </button>
                      <button
                        type="button"
                        aria-label={isPinned ? `Unpin ${column}` : `Pin ${column}`}
                        aria-pressed={isPinned}
                        title={
                          isPinned
                            ? "Unpin column"
                            : "Pin column (keeps it visible while scrolling sideways)"
                        }
                        onClick={() => {
                          setCascade(false);
                          setPinned(isPinned ? null : col);
                        }}
                        className={cn(
                          "shrink-0 rounded p-0.5 focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                          isPinned
                            ? "text-brand-orange"
                            : "text-muted-foreground opacity-0 hover:text-brand-orange group-hover/head:opacity-100",
                        )}
                      >
                        <PinIcon className="size-3.5" aria-hidden="true" />
                      </button>
                    </span>
                  </TableHead>
                );
              })}
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.length === 0 ? (
              <TableRow className="hover:bg-transparent">
                <TableCell
                  colSpan={shown.columns.length + 1}
                  className="px-3 py-4 text-center text-muted-foreground"
                >
                  No rows match "{query.trim()}".
                </TableCell>
              </TableRow>
            ) : (
              rows.map((row, i) => (
                <TableRow
                  key={row.original}
                  ref={(el: HTMLTableRowElement | null) => {
                    if (el) rowEls.current.set(row.original, el);
                    else rowEls.current.delete(row.original);
                  }}
                  tabIndex={0}
                  title="Click to see all details"
                  data-selected={cardOpen && row.original === selected ? "" : undefined}
                  className="group/row cursor-pointer focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring data-selected:bg-[color-mix(in_oklab,var(--primary)_12%,var(--card))]"
                  style={cascade ? cascadeStyle(i) : undefined}
                  onPointerDown={(e) => {
                    pointerStart.current = { x: e.clientX, y: e.clientY };
                  }}
                  onClick={(e) => {
                    // A real tap or click only: not after a scroll / swipe, not while selecting text,
                    // and not on a button inside the row.
                    const start = pointerStart.current;
                    pointerStart.current = null;
                    if (
                      start &&
                      Math.hypot(e.clientX - start.x, e.clientY - start.y) > TAP_MAX_MOVE_PX
                    ) {
                      return;
                    }
                    if ((e.target as HTMLElement).closest("button, a, input")) return;
                    const selection = window.getSelection?.();
                    if (selection && !selection.isCollapsed && selection.toString().trim()) return;
                    openRow(row.original);
                  }}
                  onKeyDown={(e) => {
                    if ((e.key === "Enter" || e.key === " ") && e.target === e.currentTarget) {
                      e.preventDefault();
                      openRow(row.original);
                    }
                  }}
                >
                  <TableCell
                    className={cn(
                      "left-0 w-10 min-w-10 whitespace-nowrap px-3 py-1.5 text-right text-xs tabular-nums text-muted-foreground group-data-selected/row:font-semibold group-data-selected/row:text-primary",
                      stickyBody,
                      !hasPin && edge,
                    )}
                  >
                    {rowNumber(row, i + 1, mode)}
                  </TableCell>
                  {order.map((col) => {
                    const cell = row.cells[col];
                    const empty = cell === null || cell === undefined || cell === "";
                    const isPinned = col === pinned;
                    const text = formatCell(cell ?? null);
                    const content =
                      typeof cell === "string" && letterCols.get(col)?.has(cell) ? (
                        <PersonBadge letter={cell} title={letterCols.get(col)?.get(cell)?.name} />
                      ) : empty ? (
                        text
                      ) : (
                        highlight(text, query)
                      );
                    return (
                      <TableCell
                        key={col}
                        className={cn(
                          "whitespace-nowrap px-3 py-1.5",
                          numeric[col] && "text-right tabular-nums",
                          empty && "text-muted-foreground",
                          isPinned && cn("left-10", stickyBody, edge, pinWidth),
                        )}
                      >
                        {isPinned ? (
                          <span className="block truncate" title={text}>
                            {content}
                          </span>
                        ) : (
                          content
                        )}
                      </TableCell>
                    );
                  })}
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </div>
      {rows.length > 0 ? (
        <p className="mt-1.5 text-[11px] text-muted-foreground">
          Click a row to see all its details
        </p>
      ) : null}
      {card}
      {left > 0 ? (
        <button
          type="button"
          onClick={() => {
            setCascade(false);
            setVisible((v) => v + PAGE_SIZE);
          }}
          className="mt-1.5 text-xs font-medium text-primary underline-offset-2 hover:underline"
        >
          Show {PAGE_SIZE} more ({left} left)
        </button>
      ) : shown.truncated ? (
        <p className="mt-1.5 text-xs text-muted-foreground">
          {changed
            ? `Sorted and searched within the first ${total} rows. Refine your question to see the rest.`
            : `Showing the first ${total} rows. Refine your question to see the rest.`}
        </p>
      ) : null}
    </div>
  );
}

/** The document, or the widget's shadow root when the table lives inside one (the website widget). */
function pageRoot(el: Element | null): Document | ShadowRoot {
  const root = el?.getRootNode?.();
  return root instanceof ShadowRoot ? root : document;
}
