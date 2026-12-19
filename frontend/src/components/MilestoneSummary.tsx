import { CheckCircle2, CircleDashed, CircleDot } from "lucide-react";
import type { Milestone } from "../types";
import { percentDone, type Summary } from "../utils/milestones";

export const panel = "rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-xs";
export const muted = "text-slate-500 dark:text-slate-400";
export const link = "text-indigo-600 dark:text-indigo-400 font-semibold hover:underline";

const statusInfo = {
  planned: { label: "Planned", Icon: CircleDashed, color: "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300" },
  in_progress: { label: "In progress", Icon: CircleDot, color: "bg-indigo-50 text-indigo-700 dark:bg-indigo-950 dark:text-indigo-300" },
  done: { label: "Done", Icon: CheckCircle2, color: "bg-emerald-50 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300" },
};

export function MilestoneStatus({ status }: { status: Milestone["status"] }) {
  const { label, Icon, color } = statusInfo[status];
  return (
    <span className={`inline-flex w-fit shrink-0 items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-semibold ${color}`}>
      <Icon className="h-3.5 w-3.5" /> {label}
    </span>
  );
}

const calendar = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });

export function TargetDate({ row, inline = false }: { row: Summary; inline?: boolean }) {
  const { milestone, days, overdue } = row;
  if (!milestone.target_date || days === null) return <span className={muted}>No target date</span>;
  const relative = overdue ? `${-days} day${days === -1 ? "" : "s"} overdue`
    : days === 0 ? "Due today" : days === 1 ? "Due tomorrow" : `In ${days} days`;
  return (
    <span className={inline ? "flex flex-wrap gap-x-2" : "block"}>
      <time dateTime={milestone.target_date} className="font-medium">{calendar.format(Date.parse(milestone.target_date))}</time>
      {milestone.status !== "done" && (
        <span className={`block text-xs ${inline ? "" : "mt-0.5"} ${overdue ? "text-rose-600 dark:text-rose-400 font-semibold" : muted}`}>{relative}</span>
      )}
    </span>
  );
}

export function TicketProgress({ done, total }: { done: number; total: number }) {
  if (!total) return <span className={`text-xs ${muted}`}>No tickets yet</span>;
  const pct = percentDone(done, total);
  return (
    <span className="block min-w-0 text-xs tabular-nums">
      <span className="mb-1.5 flex justify-between gap-2">
        <span className={muted}>{done} of {total} done</span>
        <span className="font-semibold">{pct}%</span>
      </span>
      <span className="block h-1.5 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
        <span className={`block h-full rounded-full ${done === total ? "bg-emerald-500" : "bg-indigo-500"}`} style={{ width: `${pct}%` }} />
      </span>
    </span>
  );
}
