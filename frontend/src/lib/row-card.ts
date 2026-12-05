/**
 * Helpers for the row detail card (click a table row → all its fields in a card).
 * Display only: works on the rows already received, never sends anything to the backend.
 */
import type { CellValue, ResultTableData } from "@/lib/result-data";
import { columnKinds } from "@/lib/table-view";

/** Length of the card's closing slide (animate-row-card-*-out in styles.css). */
export const ROW_CARD_CLOSE_MS = 180;
/** A pointer that moved more than this between press and release was a scroll or swipe, not a tap. */
export const TAP_MAX_MOVE_PX = 8;

/** Column names that hold ids ("Deal_ID", "User ID", "id"): never used as the card's heading. */
const ID_COLUMN = /(^|[\s_-])id$/i;

function isEmpty(cell: CellValue | undefined): boolean {
  return cell === null || cell === undefined || cell === "";
}

/**
 * Which column gives the card its heading:
 * 1. the pinned column, if the user pinned one (that is how they identify the rows);
 * 2. otherwise the first text column that is not an id and has a value somewhere (a name, usually);
 * 3. otherwise none: the card says "Row N".
 */
export function cardHeadingColumn(table: ResultTableData, pinned: number | null): number | null {
  if (pinned !== null && pinned >= 0 && pinned < table.columns.length) return pinned;
  const kinds = columnKinds(table);
  const col = kinds.findIndex(
    (kind, i) =>
      kind === "text" &&
      !ID_COLUMN.test((table.columns[i] ?? "").trim()) &&
      table.rows.some((row) => !isEmpty(row[i])),
  );
  return col === -1 ? null : col;
}

/** "Column: value" lines, one per field, in the table's column order. What "Copy details" copies. */
export function rowCardText(fields: { label: string; text: string }[]): string {
  return fields.map((f) => `${f.label}: ${f.text}`).join("\n");
}
