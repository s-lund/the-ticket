import { useState } from "react";
import {
  ArrowLeft, ArrowUpRight, CalendarDays, CheckCircle2, ChevronRight, CircleAlert,
  GitBranch, Layers, Pencil, ShieldCheck, Target, TriangleAlert,
} from "lucide-react";
import { PlanStatusPill } from "../components/Badges";
import { MilestoneStatus, TargetDate, TicketProgress, link, muted, panel } from "../components/MilestoneSummary";
import type { BoardData, Ticket } from "../types";
import { deliveryIssues, milestoneHref, percentDone, workGroups, type Summary } from "../utils/milestones";

interface OverviewProps {
  row: Summary;
  board: BoardData;
  onSelectPlan: (id: string) => void;
  onSelectTicket: (key: string) => void;
  onEdit: () => void;
}

const stages = [
  ["done", "Done", "bg-emerald-500"],
  ["review", "Review & sign-off", "bg-sky-500"],
  ["active", "In progress", "bg-indigo-500"],
  ["blocked", "Blocked", "bg-rose-500"],
  ["waiting", "Waiting on dependencies", "bg-amber-400"],
  ["todo", "To do", "bg-slate-300 dark:bg-slate-600"],
] as const;

const statusLabels: Record<Ticket["status"], string> = {
  draft: "Draft", ready: "Ready", in_dev: "In development", rework: "Rework",
  ready_for_qa: "Ready for review", in_qa: "In review", qa_passed: "QA passed",
  blocked: "Blocked", done: "Done",
};

function ProgressSummary({ row }: { row: Summary }) {
  const { counts, milestone: { ticket_done: done, ticket_total: total } } = row;
  const included = stages.filter(([key]) => counts[key] > 0);
  return (
    <section className={`${panel} p-5 grid gap-5 md:grid-cols-[1fr_13rem] items-center`}>
      <div>
        <div className="flex items-baseline flex-wrap gap-x-3 gap-y-1">
          <h2 className="text-sm font-semibold">Ticket progress</h2>
          {total > 0 && <span className={`text-xs ${muted}`}>{done} of {total} done</span>}
          {total > 0 && <span className="ml-auto font-bold text-xl">{percentDone(done, total)}%</span>}
        </div>
        {total ? (
          <>
            <div className="mt-2 mb-3 flex h-3 gap-0.5 rounded-full overflow-hidden" aria-hidden="true">
              {included.map(([key, , color]) => <div key={key} className={color} style={{ flex: counts[key] }} />)}
            </div>
            <div className="flex flex-wrap gap-x-4 gap-y-2 text-xs">
              {included.map(([key, label, color]) => (
                <span key={key} className={`inline-flex items-center gap-1.5 ${muted}`}>
                  <span className={`h-2.5 w-2.5 rounded-sm ${color}`} />
                  {label} <b className="text-slate-800 dark:text-slate-200">{counts[key]}</b>
                </span>
              ))}
            </div>
          </>
        ) : <p className={`text-sm mt-1 ${muted}`}>No tickets assigned yet.</p>}
      </div>
      <div className="border-t pt-4 md:border-t-0 md:pt-0 md:border-l md:pl-6 border-slate-200 dark:border-slate-800 text-base">
        <h2 className={`mb-1 flex gap-1.5 items-center text-xs font-medium ${muted}`}>
          <CalendarDays className="h-4 w-4" /> Target date
        </h2>
        <TargetDate row={row} />
      </div>
    </section>
  );
}

function Attention({ row, board, onSelectPlan, onSelectTicket, onEdit }: OverviewProps) {
  const [expanded, setExpanded] = useState(false);
  const tickets = new Map(board.tickets.map(t => [t.id, t]));
  const items = [];
  if (row.overdue) items.push({
    title: "Target date has passed",
    detail: "Review the remaining scope or update the target date.",
    action: onEdit, Icon: CalendarDays,
  });
  for (const plan of row.approvals) {
    items.push({
      title: plan.status === "awaiting_plan_approval" ? "Plan approval needed" : "Final sign-off needed",
      detail: plan.title, action: () => onSelectPlan(plan.id), Icon: ShieldCheck,
    });
  }
  for (const { source, affected } of deliveryIssues(row.members)) {
    const impact = affected.length === 0 ? "" : affected.length === 1
      ? `Holds up “${affected[0].title}”` : `Holds up ${affected.length} tickets`;
    if ("type" in source) {
      const upstream = source.type === "ticket" ? tickets.get(source.id) : null;
      const elsewhere = upstream?.milestone_id !== row.milestone.id && upstream?.milestone_title;
      items.push({
        title: source.title,
        detail: impact,
        note: elsewhere ? `Dependency from ${elsewhere}` : "Unfinished dependency",
        action: source.type === "ticket" ? () => onSelectTicket(source.key) : () => onSelectPlan(affected[0].plan_id),
        Icon: GitBranch,
      });
      continue;
    }
    const block = source.blocker;
    const recheck = block?.recheck_at ? new Date(block.recheck_at) : null;
    const schedule = recheck && (recheck.getTime() <= Date.now() ? "Recheck due" :
      `Check again ${recheck.toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}`);
    items.push({
      title: source.title,
      detail: source.status === "rework" ? "Changes requested after review" : block?.reason || "Blocked",
      note: [block?.category_label, schedule, impact].filter(Boolean).join(" · "),
      action: () => onSelectTicket(source.key), Icon: CircleAlert,
    });
  }
  return (
    <section className={`${panel} overflow-hidden`}>
      <h2 className="px-5 py-4 flex items-center gap-2 font-semibold text-sm">
        {items.length > 0 ? <TriangleAlert className="h-4 w-4 text-amber-500" /> : <CheckCircle2 className="h-4 w-4 text-emerald-500" />}
        {items.length > 0 ? "Needs attention" : "No delivery alerts"}
      </h2>
      {(expanded ? items : items.slice(0, 3)).map(({ title, detail, note, action, Icon }, i) => (
        <button key={i} onClick={action}
          className="flex items-center gap-3 text-left w-full border-t border-slate-100 dark:border-slate-800 px-5 py-3 hover:bg-slate-50 dark:hover:bg-slate-800/60">
          <Icon className="w-4 h-4 shrink-0 text-amber-600 dark:text-amber-400" />
          <span className="flex-1 min-w-0 [overflow-wrap:anywhere]">
            <span className="block font-semibold text-sm">{title}</span>
            <span className={`block text-xs leading-relaxed mt-0.5 ${muted}`}>{detail}</span>
            {note && <span className="block mt-1 text-xs text-amber-700 dark:text-amber-400">{note}</span>}
          </span>
          <ChevronRight className="h-4 w-4 shrink-0 text-slate-400" />
        </button>
      ))}
      {items.length > 3 && (
        <button onClick={() => setExpanded(!expanded)} aria-expanded={expanded} className={`px-5 py-3 text-xs ${link}`}>
          {expanded ? "Show fewer" : `Show all ${items.length} issues`}
        </button>
      )}
    </section>
  );
}

function WorkBreakdown({ row, board, onSelectPlan, onEdit, onSelectTicket }: OverviewProps) {
  const availablePlans = new Set(board.plans.map(plan => plan.id));
  return (
    <section className={`${panel} overflow-hidden`}>
      <div className="flex justify-between gap-2 flex-wrap px-5 py-4">
        <h2 className="text-sm font-semibold">Work breakdown</h2>
        <button onClick={onEdit} className={`text-xs ${link}`}>{row.members.length ? "Manage tickets" : "Assign tickets"}</button>
      </div>
      {!row.members.length && <p className={`text-sm px-5 pb-5 ${muted}`}>Assign tickets to see progress by plan and subplan.</p>}
      {workGroups(row.members).map(([id, group]) => (
        <details key={id} className="group border-t border-slate-100 dark:border-slate-800">
          <summary className="flex cursor-pointer items-center gap-2.5 list-none px-5 py-4 hover:bg-slate-50 dark:hover:bg-slate-800">
            <ChevronRight className="h-4 w-4 text-slate-400 shrink-0 transition-transform group-open:rotate-90" />
            <span className="grid items-center flex-1 min-w-0 gap-3 sm:grid-cols-[1fr_9rem]">
              <span className="min-w-0">
                <span className="block font-medium text-sm [overflow-wrap:anywhere]">{group.title}</span>
                <span className={`text-xs ${muted}`}>{group.plan} · {group.tickets.length} ticket{group.tickets.length === 1 ? "" : "s"}</span>
              </span>
              <TicketProgress done={group.done} total={group.tickets.length} />
            </span>
          </summary>
          {group.tickets.map(t => (
            <button key={t.id} onClick={() => onSelectTicket(t.key)}
              className="flex items-center gap-3 w-full text-left text-xs bg-slate-50 dark:bg-slate-950/40 hover:bg-indigo-50 dark:hover:bg-indigo-950/60 py-3 px-5 sm:pl-11 border-t border-slate-100 dark:border-slate-800">
              <span className={`font-mono shrink-0 ${muted}`}>{t.key}</span>
              <span className="flex-1 min-w-0 [overflow-wrap:anywhere]">{t.title}</span>
              <span className={`max-w-24 text-right ${t.status === "done" ? "text-emerald-600 dark:text-emerald-400" : muted}`}>
                {t.is_blocked && t.status !== "done" && t.status !== "blocked" ? "Waiting" : statusLabels[t.status]}
              </span>
            </button>
          ))}
          {group.planId !== row.milestone.plan_id && availablePlans.has(group.planId) && (
            <button onClick={() => onSelectPlan(group.planId)} className={`text-xs px-5 py-3 sm:pl-11 ${link}`}>
              View plan {group.plan} <ArrowUpRight className="inline h-3.5 w-3.5" />
            </button>
          )}
        </details>
      ))}
    </section>
  );
}

function ExecutionPlan({ row: { milestone, plan }, onSelectPlan, onEdit }: OverviewProps) {
  return (
    <aside className={`${panel} p-5 space-y-4 [overflow-wrap:anywhere]`}>
      <h2 className="text-sm font-semibold flex items-center gap-2"><Layers className="h-4 w-4 text-indigo-500" /> Execution plan</h2>
      {milestone.plan_id ? (
        <div className="space-y-2">
          <div className="flex gap-2 items-center flex-wrap">
            <span className={`font-mono text-xs ${muted}`}>{milestone.plan_key}</span>
            {milestone.plan_status && <PlanStatusPill status={milestone.plan_status} />}
          </div>
          {plan ? (
            <button onClick={() => onSelectPlan(plan.id)} className={`text-sm text-left ${link}`}>
              {plan.title} <ArrowUpRight className="inline h-4 w-4" />
            </button>
          ) : <p className="text-sm">{milestone.plan_title}</p>}
        </div>
      ) : (
        <div className="space-y-2">
          <p className={`text-sm ${muted}`}>No plan linked yet.</p>
          <button className={`text-xs ${link}`} onClick={onEdit}>Link a plan</button>
        </div>
      )}
      {plan && ([
        ["Goals", plan.goals], ["Success criteria", plan.acceptance_criteria], ["Out of scope", plan.non_goals],
      ] as const).map(([heading, items]) => items.length > 0 && (
        <section key={heading} className="border-t pt-4 border-slate-100 dark:border-slate-800">
          <h3 className="text-sm font-semibold mb-2">{heading}</h3>
          <ul className="text-sm leading-relaxed text-slate-600 dark:text-slate-300 list-disc pl-4 space-y-1.5 marker:text-indigo-400">
            {items.map((item, i) => <li key={i}>{item}</li>)}
          </ul>
        </section>
      ))}
    </aside>
  );
}

export function MilestoneOverview(props: OverviewProps) {
  const { row, board, onEdit } = props;
  const { milestone } = row;
  const lastChange = row.members.reduce((last, ticket) => Math.max(last, Date.parse(ticket.updated_at)),
    Math.max(Date.parse(milestone.updated_at), row.plan ? Date.parse(row.plan.updated_at) : 0));
  const updated = new Date(lastChange);
  return (
    <>
      <div className="flex items-center gap-3 justify-between flex-wrap text-xs">
        <a href={milestoneHref(board.project.slug)} className={`inline-flex items-center gap-1.5 ${link}`}>
          <ArrowLeft className="h-4 w-4" /> All milestones
        </a>
        <button onClick={onEdit}
          className={`inline-flex items-center gap-1.5 px-3 py-2 font-semibold hover:border-indigo-400 ${panel}`}>
          <Pencil className="h-3.5 w-3.5" /> Edit milestone
        </button>
      </div>
      <div className="[overflow-wrap:anywhere]">
        <div className="flex items-center flex-wrap gap-2.5 text-xs">
          <span className={`inline-flex items-center gap-1.5 font-mono ${muted}`}><Target className="h-4 w-4" />{milestone.key}</span>
          <MilestoneStatus status={milestone.status} />
          <span className={muted} title="Latest change to the milestone, linked plan or assigned tickets">
            Updated {updated.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" })}
          </span>
        </div>
        <h1 className="mt-2 text-2xl font-bold tracking-tight">{milestone.title}</h1>
        {milestone.description_md && <p className="mt-2 max-w-3xl text-sm leading-relaxed text-slate-600 dark:text-slate-300 whitespace-pre-wrap">{milestone.description_md}</p>}
      </div>
      <ProgressSummary row={row} />
      <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1.8fr)_minmax(0,1fr)]">
        <div className="space-y-5">
          {(row.attention || row.members.length > 0) && <Attention {...props} />}
          <WorkBreakdown {...props} />
        </div>
        <ExecutionPlan {...props} />
      </div>
    </>
  );
}
