import { useEffect, useMemo, useState } from "react";
import { ArrowDownWideNarrow, CalendarDays, ChevronRight, Flag, Plus, Search, TriangleAlert } from "lucide-react";
import { MilestoneStatus, TargetDate, TicketProgress, link, muted, panel } from "../components/MilestoneSummary";
import type { BoardData, Milestone } from "../types";
import {
  filterMilestones, milestoneHref, percentDone, summarizeMilestones,
  type ListFilter, type ListOrder, type Summary,
} from "../utils/milestones";
import { MilestoneOverview } from "./MilestoneOverview";
import { RoadmapEditor } from "./RoadmapView";

const filters: Record<ListFilter, string> = {
  all: "All",
  in_progress: "In progress",
  planned: "Planned",
  done: "Done",
  attention: "Needs attention",
};
const columns = "md:grid-cols-[minmax(0,2fr)_7rem_minmax(9rem,1fr)_8rem_1rem]";

function ProjectSummary({ rows, slug, onAttention }: {
  rows: Summary[];
  slug: string;
  onAttention: () => void;
}) {
  const done = rows.filter(r => r.milestone.status === "done").length;
  const pct = percentDone(done, rows.length);
  const attention = rows.filter(r => r.attention).length;
  const overdue = rows.filter(r => r.overdue).length;
  const next = rows.filter(r => r.milestone.status !== "done" && r.days !== null && r.days >= 0)
    .sort((a, b) => a.days! - b.days!)[0];

  return (
    <section aria-label="Project summary" className={`${panel} grid gap-4 p-4 md:p-5 grid-cols-2 md:grid-cols-[1fr_1.2fr_1fr] md:divide-x divide-slate-200 dark:divide-slate-800`}>
      <div className="col-span-2 md:col-span-1 flex items-center gap-4 md:pr-5">
        <svg viewBox="0 0 64 64" className="h-16 w-16 shrink-0" aria-label={`${pct}% of milestones done`} role="img">
          <circle cx="32" cy="32" r="28" fill="none" stroke="currentColor" strokeWidth="6" className="text-slate-100 dark:text-slate-800" />
          <circle cx="32" cy="32" r="28" fill="none" stroke="currentColor" strokeWidth="6" className="text-emerald-500"
            transform="rotate(-90 32 32)" pathLength="100" strokeDasharray={`${pct} 100`} />
          <text x="32" y="37" textAnchor="middle" fill="currentColor" className="text-sm font-bold">{pct}%</text>
        </svg>
        <div>
          <div className="text-lg font-bold tabular-nums">{done} of {rows.length}</div>
          <div className={`text-xs ${muted}`}>Milestones complete</div>
        </div>
      </div>
      <div className="min-w-0 md:px-6">
        <h2 className={`flex items-center gap-1.5 text-xs font-medium ${muted}`}>
          <CalendarDays className="h-4 w-4 text-indigo-500" /> Next target
        </h2>
        {next ? (
          <a className="mt-1 block text-xs group" href={milestoneHref(slug, next.milestone.key)}>
            <span className="block truncate text-sm font-semibold group-hover:text-indigo-600 dark:group-hover:text-indigo-400">{next.milestone.title}</span>
            <span className={`block mt-0.5 ${muted}`}><TargetDate row={next} inline /></span>
          </a>
        ) : <p className="mt-1 text-sm font-medium">No upcoming targets</p>}
      </div>
      <div className="md:pl-6">
        <h2 className={`flex items-center gap-1.5 text-xs font-medium ${muted}`}>
          <TriangleAlert className={`h-4 w-4 ${attention ? "text-amber-500" : ""}`} /> Needs attention
        </h2>
        {attention ? (
          <button onClick={onAttention} className={`mt-1 inline-flex items-center gap-1 text-sm ${link}`}>
            {attention} milestone{attention === 1 ? "" : "s"} <ChevronRight className="h-4 w-4" />
          </button>
        ) : <p className="mt-1 text-sm font-medium">No alerts</p>}
        <p className={`text-xs mt-0.5 ${muted}`}>{overdue ? `${overdue} past target date` : "No overdue milestones"}</p>
      </div>
    </section>
  );
}

function MilestoneRow({ row, slug }: { row: Summary; slug: string }) {
  const { milestone: m, counts, approvals, rework } = row;
  const issues = [
    counts.blocked && `${counts.blocked} blocked`,
    counts.waiting && `${counts.waiting} waiting on dependencies`,
    rework && `${rework} in rework`,
    approvals.length && "Approval needed",
  ].filter(Boolean);
  return (
    <a href={milestoneHref(slug, m.key)}
      className={`group grid grid-cols-2 items-center gap-3 md:gap-5 px-5 py-4 hover:bg-indigo-50/50 dark:hover:bg-indigo-950/30 focus-visible:outline-offset-[-3px] ${columns}`}>
      <span className="col-span-2 md:col-span-1 min-w-0">
        <span className="flex items-center gap-2">
          <span className="text-sm font-semibold group-hover:text-indigo-600 dark:group-hover:text-indigo-400 [overflow-wrap:anywhere]">{m.title}</span>
          <ChevronRight className="ml-auto shrink-0 md:hidden h-4 w-4 text-slate-400" />
        </span>
        <span className={`mt-1 flex items-baseline gap-2 text-xs ${muted}`}>
          <span className="shrink-0 font-mono">{m.key}</span>
          <span className="truncate">{m.description_md || m.plan_title}</span>
        </span>
        {issues.length > 0 && (
          <span className="mt-1 flex items-center gap-1 text-xs font-medium text-amber-700 dark:text-amber-400">
            <TriangleAlert className="h-3.5 w-3.5 shrink-0" /> {issues.join(" · ")}
          </span>
        )}
      </span>
      <MilestoneStatus status={m.status} />
      <span className="col-span-2 md:col-span-1 row-start-3 md:row-auto">
        <TicketProgress done={m.ticket_done} total={m.ticket_total} />
      </span>
      <span className="text-xs text-right md:text-left"><TargetDate row={row} /></span>
      <ChevronRight className="hidden md:block h-4 w-4 text-slate-400 group-hover:text-indigo-500" />
    </a>
  );
}

export function MilestonesView({ board, milestoneKey, onSelectPlan, onSelectTicket, onRefresh }: {
  board: BoardData;
  milestoneKey?: string;
  onSelectPlan: (id: string) => void;
  onSelectTicket: (key: string) => void;
  onRefresh: () => void;
}) {
  const [filter, setFilter] = useState<ListFilter>("all");
  const [order, setOrder] = useState<ListOrder>("roadmap");
  const [search, setSearch] = useState("");
  const [editor, setEditor] = useState<{ milestone?: Milestone } | null>(null);
  const [today, setToday] = useState(() => new Date());
  useEffect(() => {
    const midnight = new Date(today.getFullYear(), today.getMonth(), today.getDate() + 1);
    const timer = window.setTimeout(() => setToday(new Date()), midnight.getTime() - Date.now());
    return () => window.clearTimeout(timer);
  }, [today]);
  useEffect(() => setEditor(null), [milestoneKey]);

  const { slug, name } = board.project;
  const rows = useMemo(() => summarizeMilestones(board, today), [board, today]);
  const selected = rows.find(row => row.milestone.key === milestoneKey);
  const visible = filterMilestones(rows, filter, search, order);
  const title = selected?.milestone.title || "Milestones";

  useEffect(() => {
    const previous = document.title;
    document.title = `${title} · ${name} · the-ticket`;
    return () => { document.title = previous; };
  }, [title, name]);

  function show(next: ListFilter) {
    setSearch("");
    setFilter(next);
  }

  return (
    <div className="mx-auto max-w-6xl p-4 sm:px-6 sm:py-7 space-y-5">
      {milestoneKey ? selected ? (
        <MilestoneOverview key={selected.milestone.id} row={selected} board={board}
          onSelectPlan={onSelectPlan} onSelectTicket={onSelectTicket} onEdit={() => setEditor({ milestone: selected.milestone })} />
      ) : (
        <div className={`${panel} p-8 text-center space-y-3`}>
          <h1 className="font-bold">Milestone unavailable in {name}</h1>
          <a href={milestoneHref(slug)} className={`text-sm ${link}`}>View all milestones</a>
        </div>
      ) : (
        <>
          <div className="flex items-center justify-between flex-wrap gap-3">
            <div className="min-w-0">
              <h1 className="text-2xl font-bold tracking-tight">Milestones</h1>
              <p className={`mt-1 text-sm truncate ${muted}`}>{name}</p>
            </div>
            <button onClick={() => setEditor({})}
              className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 px-4 py-2 text-xs font-semibold text-white">
              <Plus className="h-4 w-4" /> New milestone
            </button>
          </div>
          {!rows.length ? (
            <div className={`${panel} px-6 py-14 text-center`}>
              <Flag className="h-8 w-8 mx-auto mb-3 text-indigo-500" />
              <h2 className="font-semibold">No milestones yet</h2>
              <p className={`mt-1 text-sm ${muted}`}>Create a milestone to set a delivery target and group related tickets.</p>
            </div>
          ) : (
            <>
              <ProjectSummary rows={rows} slug={slug} onAttention={() => show("attention")} />
              <section className={`${panel} overflow-hidden`} aria-label="Milestone list">
                <div className="px-4 py-3 flex flex-wrap items-center justify-between gap-3">
                  <div className="flex flex-wrap gap-1" role="group" aria-label="Filter milestones">
                    {(Object.keys(filters) as ListFilter[]).map(id => (
                      <button key={id} aria-pressed={id === filter} onClick={() => setFilter(id)}
                        className={`px-2.5 py-2 text-xs font-semibold rounded-lg ${id === filter
                          ? "bg-indigo-50 text-indigo-700 dark:bg-indigo-950 dark:text-indigo-300"
                          : "text-slate-600 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"}`}>
                        {filters[id]}
                      </button>
                    ))}
                  </div>
                  <div className="flex gap-2 text-xs max-sm:w-full">
                    <label className="relative min-w-0 flex-1">
                      <Search className={`absolute left-2.5 top-2 h-4 w-4 ${muted}`} />
                      <input type="search" aria-label="Search milestones" placeholder="Search milestones" value={search}
                        onChange={e => setSearch(e.target.value)}
                        className="h-8 w-full sm:w-48 pl-8 pr-2 rounded-lg border border-slate-200 dark:border-slate-700 dark:bg-slate-950" />
                    </label>
                    <label className="relative">
                      <ArrowDownWideNarrow className={`absolute left-2.5 top-2 pointer-events-none h-4 w-4 ${muted}`} />
                      <select aria-label="Sort milestones" title="Sort milestones" value={order} onChange={e => setOrder(e.target.value as ListOrder)}
                        className="h-8 pl-8 w-12 sm:w-auto sm:pr-1 rounded-lg border border-slate-200 dark:border-slate-700 dark:bg-slate-950">
                        <option value="roadmap">Roadmap order</option>
                        <option value="date">Target date</option>
                        <option value="title">Title</option>
                      </select>
                    </label>
                  </div>
                </div>
                <div className={`hidden md:grid ${columns} gap-5 bg-slate-50 dark:bg-slate-950/50 border-y border-slate-100 dark:border-slate-800 px-5 py-2.5 text-[11px] font-semibold uppercase tracking-wide ${muted}`}>
                  <span>Milestone</span><span>Status</span><span>Ticket progress</span><span>Target date</span>
                </div>
                <div className="divide-y border-t md:border-0 border-slate-100 dark:border-slate-800 divide-slate-100 dark:divide-slate-800">
                  {visible.map(row => <MilestoneRow key={row.milestone.id} row={row} slug={slug} />)}
                  {!visible.length && (
                    <div className="py-10 text-center text-sm space-y-2">
                      <p>No matching milestones</p>
                      <button onClick={() => show("all")} className={link}>Clear filters</button>
                    </div>
                  )}
                </div>
              </section>
            </>
          )}
        </>
      )}
      {editor && <RoadmapEditor board={board} editor={{ kind: "milestone", ...editor }} onClose={() => setEditor(null)}
        onDeleted={() => window.location.replace(milestoneHref(slug))}
        onRefresh={() => { if (!editor.milestone) show("all"); onRefresh(); }} />}
    </div>
  );
}
