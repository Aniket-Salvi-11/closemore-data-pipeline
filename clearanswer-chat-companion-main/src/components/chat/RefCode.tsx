import { Check, Copy } from "lucide-react";
import { useCopied } from "@/hooks/use-copied";
import { cn } from "@/lib/utils";

interface RefCodeProps {
  /** The reference code (the answer's request id). */
  code: string;
  /** Text before the code, e.g. "Thanks for the feedback". */
  lead?: string;
  className?: string;
}

/**
 * A small grey "Ref: 313a1f59" with a copy button. Shown when a question failed and after 👎, so the user can
 * report it and a developer can find that exact question in the logs (Log Viewer, search by Ref).
 */
export function RefCode({ code, lead, className }: RefCodeProps) {
  const { copied, copy } = useCopied();
  return (
    <p className={cn("flex items-center gap-1 text-xs text-muted-foreground", className)}>
      {lead ? <span>{lead} ·</span> : null}
      <span>
        Ref: <span className="font-mono tabular-nums">{code}</span>
      </span>
      <button
        type="button"
        onClick={() => void copy(code)}
        aria-label={copied ? "Reference copied" : "Copy reference"}
        title={copied ? "Copied" : "Copy reference"}
        className="inline-flex size-5 items-center justify-center rounded transition-colors hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        {copied ? (
          <Check className="size-3 text-primary" aria-hidden="true" />
        ) : (
          <Copy className="size-3" aria-hidden="true" />
        )}
      </button>
    </p>
  );
}
