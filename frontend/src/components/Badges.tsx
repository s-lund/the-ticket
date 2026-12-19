import {
  Ban,
  Bot,
  CheckCircle2,
  Clock,
  Coins,
  Flame,
  Hourglass,
  KeyRound,
  Lock,
  ShieldAlert,
  Sparkles,
  User,
  Wrench,
  type LucideIcon,
} from "lucide-react";
import { timeAgo } from "../api";
import type { BlockerCategory, LeaseInfo, TicketBlocker } from "../types";

export const BLOCKER_ICONS: Record<BlockerCategory, LucideIcon> = {
  human_input: ShieldAlert,
  budget: Coins,
  tooling: Wrench,
  access: KeyRound,
  external: Hourglass,
  other: Ban,
};

/** Compact rose chip naming why a ticket is blocked. */
export function BlockerChip({ blocker }: { blocker: TicketBlocker }) {
  const Icon = BLOCKER_ICONS[blocker.category] || Ban;
  return (
    <span
      title={blocker.reason}
      className="inline-flex items-center gap-1 rounded-md bg-rose-100 dark:bg-rose-950/70 text-rose-800 dark:text-rose-300 px-1.5 py-0.5 text-[10px] font-semibold"
    >
      <Icon className="h-3 w-3" />
      {blocker.category_label}
    </span>
  );
}

/** Human-friendly relative time for a future timestamp (e.g. "in 45m"). */
export function timeUntil(iso: string | null): string {
  if (!iso) return "now";
  const diff = new Date(iso).getTime() - Date.now();
  if (diff <= 0) return "now";
  const mins = Math.round(diff / 60000);
  if (mins < 60) return `in ${Math.max(mins, 1)}m`;
  const hours = Math.round(mins / 60);
  if (hours < 48) return `in ${hours}h`;
  return `in ${Math.round(hours / 24)}d`;
}

export function TierPill({
  code,
  name,
  color,
  escalated,
  initialCode,
  compact = false,
}: {
  code: string;
  name: string;
  color: string;
  escalated?: boolean;
  initialCode?: string;
  compact?: boolean;
}) {
  return (
    <span
      className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold tracking-tight border"
      style={{
        backgroundColor: `${color}18`,
        borderColor: `${color}45`,
        color,
      }}
      title={
        escalated && initialCode
          ? `Auto-escalated from ${initialCode} to ${code} (${name})`
          : `Capability Tier ${code}: ${name}`
      }
    >
      <span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: color }} />
      <span>{code}</span>
      {!compact && <span className="opacity-85 font-medium">{name}</span>}
      {escalated && <span className="ml-0.5 text-[10px]">↑</span>}
    </span>
  );
}

export function LeaseBadge({ lease, compact = false }: { lease: LeaseInfo; compact?: boolean }) {
  const isManual = lease.identity_source === "manual" || Boolean(lease.manual_lock);
  const displayLabel = lease.worker_label || lease.reported_model || lease.tier_code || "Working";
  const Icon = isManual && !lease.reported_model ? User : Bot;
  if (compact) {
    return (
      <div
        className="rounded-lg bg-indigo-50 dark:bg-indigo-950/60 border border-indigo-200/80 dark:border-indigo-800/70 px-2 py-1.5 text-[11px] text-indigo-700 dark:text-indigo-300 space-y-0.5"
        title={`Being worked on by ${displayLabel}${lease.branch_or_worktree ? ` (${lease.branch_or_worktree})` : ""} · ${timeAgo(lease.claimed_at)}`}
      >
        <div className="flex items-center gap-1.5 min-w-0">
          <span className="relative flex h-2 w-2 shrink-0">
            <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-indigo-400 opacity-75" />
            <span className="relative inline-flex rounded-full h-2 w-2 bg-indigo-500" />
          </span>
          <Icon className="h-3 w-3 shrink-0 opacity-80" />
          <span className="truncate font-semibold">{displayLabel}</span>
        </div>
        <div className="flex items-center justify-between gap-2 pl-3.5 text-[10px] text-indigo-500 dark:text-indigo-400">
          <span className="font-mono font-semibold uppercase tracking-wide">
            {lease.manual_lock ? "LOCKED" : lease.reported_effort || lease.tier_code || "active"}
          </span>
          <span className="shrink-0">{timeAgo(lease.claimed_at)}</span>
        </div>
      </div>
    );
  }
  const label = lease.worker_label
    ? lease.worker_label
    : lease.reported_model
    ? `${lease.reported_model}${lease.reported_effort ? ` · ${lease.reported_effort}` : ""}`
    : lease.tier_code || "Agent";
  return (
    <div className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-50 dark:bg-indigo-950/60 border border-indigo-200/80 dark:border-indigo-800/70 px-2 py-1 text-[11px] text-indigo-700 dark:text-indigo-300 max-w-full">
      <span className="relative flex h-2 w-2 shrink-0">
        <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-indigo-400 opacity-75" />
        <span className="relative inline-flex rounded-full h-2 w-2 bg-indigo-500" />
      </span>
      <Icon className="h-3 w-3 shrink-0 opacity-80" />
      <span className="truncate font-medium">{label}</span>
      {lease.manual_lock && (
        <span className="rounded bg-indigo-200/70 dark:bg-indigo-900 px-1 py-0.2 text-[9px] font-mono font-bold uppercase shrink-0">
          LOCKED
        </span>
      )}
      <span className="text-indigo-400 dark:text-indigo-500 shrink-0">· {timeAgo(lease.claimed_at)}</span>
    </div>
  );
}

export function PlanStatusPill({ status }: { status: string }) {
  const styles: Record<string, { label: string; cls: string }> = {
    needs_plan: {
      label: "Needs Plan",
      cls: "bg-amber-100 text-amber-800 dark:bg-amber-950/70 dark:text-amber-300 border-amber-200 dark:border-amber-800",
    },
    planning: {
      label: "Planning",
      cls: "bg-indigo-100 text-indigo-800 dark:bg-indigo-950/70 dark:text-indigo-300 border-indigo-200 dark:border-indigo-800",
    },
    awaiting_plan_approval: {
      label: "Approve Plan",
      cls: "bg-rose-100 text-rose-800 dark:bg-rose-950/70 dark:text-rose-300 border-rose-200 dark:border-rose-800",
    },
    active: {
      label: "In Progress",
      cls: "bg-sky-100 text-sky-800 dark:bg-sky-950/70 dark:text-sky-300 border-sky-200 dark:border-sky-800",
    },
    ready_for_alignment: {
      label: "Plan Check",
      cls: "bg-violet-100 text-violet-800 dark:bg-violet-950/70 dark:text-violet-300 border-violet-200 dark:border-violet-800",
    },
    in_alignment: {
      label: "Checking Alignment",
      cls: "bg-purple-100 text-purple-800 dark:bg-purple-950/70 dark:text-purple-300 border-purple-200 dark:border-purple-800",
    },
    awaiting_final_approval: {
      label: "Final Sign-Off",
      cls: "bg-rose-100 text-rose-800 dark:bg-rose-950/70 dark:text-rose-300 border-rose-200 dark:border-rose-800",
    },
    done: {
      label: "Done",
      cls: "bg-emerald-100 text-emerald-800 dark:bg-emerald-950/70 dark:text-emerald-300 border-emerald-200 dark:border-emerald-800",
    },
  };
  const info = styles[status] || {
    label: status.replace(/_/g, " "),
    cls: "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300 border-slate-200 dark:border-slate-700",
  };
  return (
    <span className={`inline-flex items-center gap-1 whitespace-nowrap shrink-0 rounded-full border px-2 py-0.5 text-[11px] font-semibold ${info.cls}`}>
      {status === "done" && <CheckCircle2 className="h-3 w-3" />}
      {status === "ready_for_alignment" && <Sparkles className="h-3 w-3" />}
      {info.label}
    </span>
  );
}

export function StatusFlagChip({
  type,
  label,
}: {
  type: "rework" | "blocked" | "human" | "qa_waiting" | "alignment_fix";
  label: string;
}) {
  if (type === "rework") {
    return (
      <span className="inline-flex items-center gap-1 rounded-md bg-orange-100 dark:bg-orange-950/70 text-orange-800 dark:text-orange-300 px-1.5 py-0.5 text-[10px] font-semibold">
        <Flame className="h-3 w-3" />
        {label}
      </span>
    );
  }
  if (type === "human") {
    return (
      <span className="inline-flex items-center gap-1 rounded-md bg-rose-100 dark:bg-rose-950/70 text-rose-800 dark:text-rose-300 px-1.5 py-0.5 text-[10px] font-semibold">
        <ShieldAlert className="h-3 w-3" />
        {label}
      </span>
    );
  }
  if (type === "blocked") {
    return (
      <span className="inline-flex items-center gap-1 rounded-md bg-amber-100/90 dark:bg-amber-950/70 text-amber-800 dark:text-amber-300 px-1.5 py-0.5 text-[10px] font-semibold">
        <Lock className="h-3 w-3" />
        {label}
      </span>
    );
  }
  if (type === "alignment_fix") {
    return (
      <span className="inline-flex items-center gap-1 rounded-md bg-violet-100 dark:bg-violet-950/70 text-violet-700 dark:text-violet-300 px-1.5 py-0.5 text-[10px] font-semibold">
        <Sparkles className="h-3 w-3" />
        {label}
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-md bg-amber-100 dark:bg-amber-950/70 text-amber-800 dark:text-amber-300 px-1.5 py-0.5 text-[10px] font-semibold">
      <Clock className="h-3 w-3" />
      {label}
    </span>
  );
}
