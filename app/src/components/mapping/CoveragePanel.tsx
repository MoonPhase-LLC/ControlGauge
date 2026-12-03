import type { CoverageSignalsOut } from "@/service/types";
import { TONE_CLASSES, type Tone } from "./mappingText";

// The §9.4 coverage signals panel: the six D-019 signals per target,
// rendered simultaneously wherever true — they coexist (a control can show
// "Support present" AND "Confirmed conflict" at once) and are never
// collapsed. No aggregate verdict, no "coverage %", no sufficiency language
// exists anywhere in this panel (D-019). The service returns the rows
// ordered controls-then-their-enhancements; that order is preserved.

const SIGNAL_BADGES: {
  key: keyof Omit<CoverageSignalsOut, "control_id" | "control_identifier" | "enhancement_id" | "enhancement_identifier">;
  label: string;
  tone: Tone;
}[] = [
  { key: "support_present", label: "Support present", tone: "ok" },
  { key: "partial_support_present", label: "Partial support", tone: "warning" },
  { key: "confirmed_conflict", label: "Confirmed conflict", tone: "error" },
  { key: "references_only", label: "References only", tone: "muted" },
  { key: "review_pending", label: "Review pending", tone: "warning" },
  { key: "analysis_incomplete", label: "Analysis incomplete", tone: "muted" },
];

function SignalBadges({ target }: { target: CoverageSignalsOut }) {
  const active = SIGNAL_BADGES.filter((badge) => target[badge.key]);
  if (active.length === 0) {
    return <span className="text-xs text-muted-foreground">No signals</span>;
  }
  return (
    <span className="flex flex-wrap items-center gap-1.5" data-testid="coverage-badges">
      {active.map((badge) => (
        <span
          key={badge.key}
          className={`inline-flex items-center rounded-md border px-2 py-0.5 text-xs font-medium ${TONE_CLASSES[badge.tone]}`}
        >
          {badge.label}
        </span>
      ))}
    </span>
  );
}

function CoverageRow({ target }: { target: CoverageSignalsOut }) {
  const identifier = target.enhancement_identifier ?? target.control_identifier;
  return (
    <div className="flex flex-wrap items-center justify-between gap-2" data-testid="coverage-row">
      <p className="min-w-0 text-sm font-medium break-all" data-testid="coverage-identifier">
        {identifier}
      </p>
      <SignalBadges target={target} />
    </div>
  );
}

export function CoveragePanel({ targets }: { targets: CoverageSignalsOut[] }) {
  // Group enhancements under their parent control, preserving the service's
  // controls-then-their-enhancements order.
  const groups: { control: CoverageSignalsOut; enhancements: CoverageSignalsOut[] }[] = [];
  for (const target of targets) {
    if (target.enhancement_id === null || groups.length === 0) {
      groups.push({ control: target, enhancements: [] });
    } else {
      groups[groups.length - 1].enhancements.push(target);
    }
  }

  return (
    <section aria-labelledby="coverage-signals" className="flex flex-col gap-3">
      <h3 id="coverage-signals" className="text-sm font-medium">
        Coverage signals
      </h3>
      <p className="text-sm text-muted-foreground">
        Signals are computed from the current analyst decisions and coexist independently.
      </p>
      {groups.length === 0 ? (
        <p className="text-sm text-muted-foreground">No framework targets to report.</p>
      ) : (
        <ul className="flex flex-col divide-y rounded-lg border">
          {groups.map((group) => (
            <li key={group.control.control_id} className="flex flex-col gap-2 p-3">
              <CoverageRow target={group.control} />
              {group.enhancements.length > 0 ? (
                <ul className="ml-4 flex flex-col gap-2 border-l pl-3">
                  {group.enhancements.map((enhancement) => (
                    <li key={enhancement.enhancement_id ?? enhancement.control_id}>
                      <CoverageRow target={enhancement} />
                    </li>
                  ))}
                </ul>
              ) : null}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
