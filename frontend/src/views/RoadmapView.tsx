import { useState } from "react";
import { CalendarDays, CheckCircle2, ChevronRight, Flag, Pencil, Plus, Trash2 } from "lucide-react";
import { api } from "../api";
import { ModalFrame } from "../components/Modals";
import type { BoardData, Milestone } from "../types";

type Editor = { kind: "project" } | { kind: "milestone"; milestone?: Milestone };

const primary = "inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 px-4 py-2 text-xs font-semibold text-white disabled:opacity-50";
const secondary = "inline-flex items-center gap-1.5 rounded-lg px-3 py-2 text-xs font-semibold text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800";
const field = "block w-full mt-1 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-3 py-2 text-sm font-normal";
const panel = "rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-xs";

function Progress({ done, total }: { done: number; total: number }) {
  const pct = total ? Math.round((done / total) * 100) : 0;
  return (
    <div className="min-w-36 space-y-1.5 text-xs">
      <div className="flex items-center justify-between gap-4 text-slate-500 dark:text-slate-400">
        <span>{done} / {total} tickets done</span>
        <span className="font-semibold tabular-nums">{pct}%</span>
      </div>
      <div className="h-1.5 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
        <div className={`h-full rounded-full ${total && done === total ? "bg-emerald-500" : "bg-indigo-500"}`} style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

export function RoadmapView({ board, onSelectTicket, onRefresh }: {
  board: BoardData;
  onSelectTicket: (key: string) => void;
  onRefresh: () => void;
}) {
  const [editor, setEditor] = useState<Editor | null>(null);
  const plan = board.project_plan;
  const tickets = new Map(board.tickets.map((t) => [t.key, t]));

  function ticketList(keys: string[]) {
    return keys.map((key) => {
      const ticket = tickets.get(key);
      if (!ticket) return null;
      return (
        <button key={key} onClick={() => onSelectTicket(key)}
          className="w-full flex items-center gap-3 px-5 py-3 text-left text-xs border-t border-slate-100 dark:border-slate-800 hover:bg-indigo-50 dark:hover:bg-indigo-950/40">
          <span className="font-mono text-slate-500 shrink-0">{key}</span>
          <span className="flex-1 font-medium break-words min-w-0">{ticket.title}</span>
          <span className="hidden sm:inline font-mono text-slate-400">{ticket.plan_key}</span>
          <span className={`capitalize ${ticket.status === "done" ? "text-emerald-600 dark:text-emerald-400" : "text-slate-500 dark:text-slate-400"}`}>
            {ticket.status.replaceAll("_", " ")}
          </span>
          <ChevronRight className="h-3.5 w-3.5 text-slate-400" />
        </button>
      );
    });
  }

  return (
    <div className="mx-auto max-w-5xl space-y-6 p-4 sm:p-6">
      <section className={`${panel} p-5 space-y-4`}>
        <div className="flex items-start justify-between gap-3 flex-wrap">
          <div className="min-w-0">
            <p className="text-[11px] font-bold uppercase tracking-wider text-indigo-600 dark:text-indigo-400">Project plan</p>
            <h1 className="text-xl font-bold mt-1 break-words">{plan.title}</h1>
          </div>
          <button type="button" className={secondary} onClick={() => setEditor({ kind: "project" })}>
            <Pencil className="h-3.5 w-3.5" /> Edit project plan
          </button>
        </div>
        <div className="grid gap-5 md:grid-cols-[1fr_15rem]">
          <div className="space-y-2 text-sm text-slate-600 dark:text-slate-300 min-w-0 break-words">
            {plan.overview_md && <p className="whitespace-pre-wrap">{plan.overview_md}</p>}
            {!plan.overview_md && !plan.goals.length && <p>Add an overview and goals to describe what this project will deliver.</p>}
            {!!plan.goals.length && (
              <ul className="list-disc pl-5 space-y-1 marker:text-indigo-400">
                {plan.goals.map((goal, i) => <li key={i}>{goal}</li>)}
              </ul>
            )}
          </div>
          <div className="space-y-2">
            <div className="text-sm font-semibold">{plan.milestone_done} / {plan.milestones.length} milestones done</div>
            <Progress done={plan.ticket_done} total={plan.ticket_total} />
          </div>
        </div>
      </section>

      <section className="space-y-3">
        <div className="flex items-center justify-between gap-2">
          <h2 className="font-bold">Milestones</h2>
          <button className={primary} onClick={() => setEditor({ kind: "milestone" })}>
            <Plus className="h-4 w-4" /> New milestone
          </button>
        </div>
        {!plan.milestones.length && (
          <div className="text-center rounded-2xl border border-dashed border-slate-300 dark:border-slate-700 p-8 text-sm text-slate-500 dark:text-slate-400">
            <Flag className="h-6 w-6 mx-auto mb-2 text-indigo-400" />
            Create a milestone to group tickets from any plan into a work package.
          </div>
        )}
        {plan.milestones.map((m) => (
          <article key={m.id} className={`${panel} overflow-hidden`}>
            <div className="flex items-start gap-3 p-5">
              {m.status === "done" ? <CheckCircle2 className="h-5 w-5 shrink-0 text-emerald-500" /> : <Flag className="h-5 w-5 shrink-0 text-indigo-500" />}
              <div className="min-w-0 flex-1 grid items-center gap-3 sm:grid-cols-[1fr_12rem]">
                <div className="min-w-0 break-words">
                  <div className="flex flex-wrap gap-2 items-center text-[11px] font-medium text-slate-500 dark:text-slate-400">
                    <span className="font-mono font-semibold">{m.key}</span>
                    <span className="capitalize rounded-full bg-slate-100 dark:bg-slate-800 px-2 py-0.5">{m.status.replace("_", " ")}</span>
                    {m.target_date && <span className="inline-flex items-center gap-1"><CalendarDays className="h-3.5 w-3.5" /> Target {m.target_date}</span>}
                  </div>
                  <h3 className="font-semibold mt-1">{m.title}</h3>
                  {m.description_md && <p className="text-xs whitespace-pre-wrap mt-1 text-slate-500 dark:text-slate-400">{m.description_md}</p>}
                </div>
                <Progress done={m.ticket_done} total={m.ticket_total} />
              </div>
              <button className={secondary} aria-label={`Edit ${m.key}`} title="Edit milestone and tickets"
                onClick={() => setEditor({ kind: "milestone", milestone: m })}>
                <Pencil className="h-3.5 w-3.5" />
              </button>
            </div>
            {m.ticket_total ? ticketList(m.ticket_keys) : (
              <button className="px-5 pb-4 text-xs text-indigo-600 dark:text-indigo-400" onClick={() => setEditor({ kind: "milestone", milestone: m })}>
                Assign tickets
              </button>
            )}
          </article>
        ))}
      </section>
      {!!plan.unassigned_ticket_keys.length && (
        <section className={`${panel} overflow-hidden`}>
          <h2 className="font-semibold text-sm px-5 py-4">Unassigned tickets ({plan.unassigned_ticket_keys.length})</h2>
          {ticketList(plan.unassigned_ticket_keys)}
        </section>
      )}
      <a className="inline-block text-xs text-indigo-600 dark:text-indigo-400 hover:underline" target="_blank" rel="noreferrer"
        href={`/guides/roadmap.md?format=text&project=${encodeURIComponent(board.project.slug)}`}>Project plan and milestone API guide ↗</a>
      {editor && <RoadmapEditor board={board} editor={editor} onClose={() => setEditor(null)} onRefresh={onRefresh} />}
    </div>
  );
}

function RoadmapEditor({ board, editor, onClose, onRefresh }: {
  board: BoardData;
  editor: Editor;
  onClose: () => void;
  onRefresh: () => void;
}) {
  const plan = board.project_plan;
  const isProject = editor.kind === "project";
  const milestone = !isProject ? editor.milestone : undefined;
  const [title, setTitle] = useState(isProject ? plan.title : milestone?.title || "");
  const [description, setDescription] = useState(isProject ? plan.overview_md : milestone?.description_md || "");
  const [goals, setGoals] = useState(plan.goals.join("\n"));
  const [target, setTarget] = useState(milestone?.target_date || "");
  const [order, setOrder] = useState(milestone?.sort_order.toString() || "");
  const [selection, setSelection] = useState<Record<string, boolean>>({});
  const [search, setSearch] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const slug = board.project.slug;
  // Keep incoming assignments from live updates unless the user changed that ticket here.
  const selected = board.tickets.filter((t) => selection[t.key] ?? (t.milestone_id === milestone?.id));
  const selectedKeys = new Set(selected.map((t) => t.key));

  async function save(remove = false) {
    setBusy(true);
    setError("");
    try {
      if (isProject) {
        await api.putProjectPlan(slug, { title, overview_md: description, goals: goals.split("\n").map((s) => s.trim()).filter(Boolean) });
      } else if (remove && milestone) {
        await api.deleteMilestone(slug, milestone.key);
      } else {
        await api.saveMilestone(slug, milestone?.key, {
          title, description_md: description, target_date: target || null,
          sort_order: order === "" ? undefined : Number(order),
          ticket_refs: Object.keys(selection).length ? [...selectedKeys] : undefined,
        });
      }
      onRefresh();
      onClose();
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  }

  return (
    <ModalFrame title={isProject ? "Edit project plan" : milestone ? `Edit ${milestone.key}` : "New milestone"} onClose={onClose}>
      <form className="space-y-4 text-xs font-semibold" onSubmit={(e) => { e.preventDefault(); save(); }}>
        <label className="block">Title
          <input required autoFocus className={field} value={title} onChange={(e) => setTitle(e.target.value)} />
        </label>
        <label className="block">{isProject ? "Overview" : "Description"}
          <textarea rows={3} className={field} value={description} onChange={(e) => setDescription(e.target.value)} />
        </label>
        {isProject ? (
          <label className="block">Goals (one per line)
            <textarea rows={5} className={field} value={goals} onChange={(e) => setGoals(e.target.value)} />
          </label>
        ) : (
          <>
            <div className="grid grid-cols-2 gap-3">
              <label>Target date
                <input type="date" className={field} value={target} onChange={(e) => setTarget(e.target.value)} />
              </label>
              <label>Order (lowest first)
                <input type="number" min={0} max={2147483647} required={!!milestone} placeholder="Last" className={field} value={order} onChange={(e) => setOrder(e.target.value)} />
              </label>
            </div>
            {!!board.tickets.length && (
              <fieldset>
                <legend>Tickets ({selected.length} selected)</legend>
                <p className="mt-1 text-slate-500 font-normal">Selecting a ticket moves it from its current milestone.</p>
                <input aria-label="Find tickets" className={field} type="search" placeholder="Find by key, plan or title" value={search} onChange={(e) => setSearch(e.target.value)} />
                <div className="mt-2 max-h-44 overflow-y-auto font-normal">
                  {board.tickets.filter((t) => `${t.key} ${t.title} ${t.plan_key}`.toLowerCase().includes(search.trim().toLowerCase())).map((t) => (
                    <label className="flex items-center gap-2 py-2 cursor-pointer" key={t.id}>
                      <input type="checkbox" checked={selectedKeys.has(t.key)}
                        onChange={(e) => setSelection({ ...selection, [t.key]: e.target.checked })} />
                      <span className="font-mono text-slate-500 shrink-0">{t.key}</span>
                      <span className="flex-1">{t.title}</span>
                      {t.milestone_key && <span className="text-indigo-500">{t.milestone_key}</span>}
                    </label>
                  ))}
                </div>
              </fieldset>
            )}
          </>
        )}
        {error && <p role="alert" className="text-rose-600 dark:text-rose-400">{error}</p>}
        <div className="flex items-center justify-end gap-2">
          {milestone && <button type="button" className="mr-auto flex gap-1 items-center text-rose-600 dark:text-rose-400" disabled={busy}
            onClick={() => { if (window.confirm(`Delete ${milestone.key}? Its tickets will remain on the board, unassigned.`)) save(true); }}>
            <Trash2 className="h-3.5 w-3.5" /> Delete
          </button>}
          <button type="button" className={secondary} onClick={onClose}>Cancel</button>
          <button type="submit" className={primary} disabled={busy || !title.trim()}>
            {busy ? "Saving…" : isProject || milestone ? "Save changes" : "Create milestone"}
          </button>
        </div>
      </form>
    </ModalFrame>
  );
}
