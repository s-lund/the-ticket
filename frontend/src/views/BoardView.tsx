import { useMemo, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  CheckSquare,
  ChevronDown,
  ChevronUp,
  Filter,
  Layers,
  MessageSquare,
  Play,
  Plus,
  Search,
  Sparkles,
  X,
} from "lucide-react";
import { api } from "../api";
import type { BoardData, Plan, Subplan, Ticket } from "../types";
import { BlockerChip, LeaseBadge, PlanStatusPill, StatusFlagChip, TierPill, timeUntil } from "../components/Badges";
import { BlockTicketModal } from "../components/Modals";

type DropStatusTarget = "ready" | "blocked" | "in_dev" | "ready_for_qa" | "done";

export function BoardView({
  board,
  onSelectTicket,
  onNewPlan,
  onAddTicketForPlan,
  onRefresh,
  recentlyUpdatedIds,
}: {
  board: BoardData;
  onSelectTicket: (ticketKey: string) => void;
  onNewPlan: () => void;
  onAddTicketForPlan?: (plan: Plan, milestoneKey?: string) => void;
  onRefresh: () => void;
  recentlyUpdatedIds?: Record<string, number>;
}) {
  const [stripExpanded, setStripExpanded] = useState(true);
  const [filterPlanId, setFilterPlanId] = useState<string | null>(null);
  const [filterSubplanId, setFilterSubplanId] = useState<string | null>(null);
  const [filterTier, setFilterTier] = useState<string>("ALL");
  const [milestoneId, setMilestoneId] = useState("");
  const milestones = board.project_plan.milestones;
  const filterMilestone = milestoneId === "unassigned" || milestones.some((m) => m.id === milestoneId) ? milestoneId : "";
  const visiblePlans = useMemo(() => {
    if (!filterMilestone) return board.plans;
    const parents = new Set(board.tickets
      .filter(t => (t.milestone_id || "unassigned") === filterMilestone)
      .map(t => t.plan_id));
    return board.plans.filter(p => (p.milestone_id || "unassigned") === filterMilestone || parents.has(p.id));
  }, [board.plans, board.tickets, filterMilestone]);
  const [search, setSearch] = useState("");
  const [draggedKey, setDraggedKey] = useState<string | null>(null);
  const [dragOverCol, setDragOverCol] = useState<string | null>(null);
  const [approvingPlan, setApprovingPlan] = useState<string | null>(null);
  const [boardError, setBoardError] = useState<string | null>(null);
  const [blockTarget, setBlockTarget] = useState<Ticket | null>(null);

  const filteredTickets = useMemo(() => {
    const q = search.trim().toLowerCase();
    return board.tickets.filter((t) => {
      if (filterPlanId && t.plan_id !== filterPlanId) return false;
      if (filterSubplanId && t.subplan_id !== filterSubplanId) return false;
      if (filterMilestone && (t.milestone_id || "unassigned") !== filterMilestone) return false;
      if (filterTier !== "ALL" && t.tier.code !== filterTier) return false;
      if (q && !`${t.key} ${t.title} ${t.subplan_title || ""} ${t.plan_title || ""}`.toLowerCase().includes(q)) {
        return false;
      }
      return true;
    });
  }, [board.tickets, filterPlanId, filterSubplanId, filterMilestone, filterTier, search]);

  const planningPlans = useMemo(
    () =>
      visiblePlans.filter((p) => {
        if (filterPlanId && p.id !== filterPlanId) return false;
        return ["needs_plan", "planning", "awaiting_plan_approval"].includes(p.status);
      }),
    [visiblePlans, filterPlanId]
  );

  const alignmentItems = useMemo(() => {
    const items: Array<
      | { kind: "plan"; plan: Plan }
      | { kind: "subplan"; plan: Plan; subplan: Subplan }
    > = [];
    for (const plan of visiblePlans) {
      if (filterPlanId && plan.id !== filterPlanId) continue;
      if (["ready_for_alignment", "in_alignment", "awaiting_final_approval"].includes(plan.status)) {
        items.push({ kind: "plan", plan });
      }
      for (const sp of plan.subplans) {
        if (filterSubplanId && sp.id !== filterSubplanId) continue;
        if (["ready_for_alignment", "in_alignment"].includes(sp.status)) {
          items.push({ kind: "subplan", plan, subplan: sp });
        }
      }
    }
    return items;
  }, [visiblePlans, filterPlanId, filterSubplanId]);

  const readyTickets = useMemo(() => {
    const priority: Record<string, number> = { rework: 1, ready: 2, draft: 3 };
    return filteredTickets
      .filter((t) => ["ready", "rework", "draft"].includes(t.status))
      .sort((a, b) => {
        const pDiff = (priority[a.status] ?? 9) - (priority[b.status] ?? 9);
        if (pDiff !== 0) return pDiff;
        const bDiff = (a.is_blocked ? 1 : 0) - (b.is_blocked ? 1 : 0);
        if (bDiff !== 0) return bDiff;
        return a.sort_order - b.sort_order;
      });
  }, [filteredTickets]);

  const inDevTickets = useMemo(() => filteredTickets.filter((t) => t.status === "in_dev"), [filteredTickets]);
  // Due blocker checks first, then the longest-blocked tickets.
  const blockedTickets = useMemo(
    () =>
      filteredTickets
        .filter((t) => t.status === "blocked")
        .sort((a, b) => {
          const dueDiff = (b.blocker?.recheck_due ? 1 : 0) - (a.blocker?.recheck_due ? 1 : 0);
          if (dueDiff !== 0) return dueDiff;
          return (a.blocker?.blocked_at || "").localeCompare(b.blocker?.blocked_at || "");
        }),
    [filteredTickets]
  );
  const blockedDueCount = blockedTickets.filter((t) => t.blocker?.recheck_due).length;
  const qaTickets = useMemo(
    () =>
      filteredTickets
        .filter((t) => ["ready_for_qa", "in_qa"].includes(t.status))
        .sort((a, b) => (a.status === "in_qa" ? -1 : 1) - (b.status === "in_qa" ? -1 : 1)),
    [filteredTickets]
  );
  const qaPassedWaiting = useMemo(() => filteredTickets.filter((t) => t.status === "qa_passed"), [filteredTickets]);
  const doneTickets = useMemo(() => filteredTickets.filter((t) => t.status === "done"), [filteredTickets]);

  const quickAddPlan = useMemo(() => {
    if (filterPlanId) {
      const match = visiblePlans.find((p) => p.id === filterPlanId && p.status !== "done");
      if (match) return match;
    }
    return (
      visiblePlans.find((p) => p.milestone_id === filterMilestone && p.status !== "done") ||
      visiblePlans.find((p) => ["active", "awaiting_plan_approval", "ready_for_alignment"].includes(p.status)) ||
      visiblePlans.find((p) => p.status !== "done" && p.status !== "archived") ||
      null
    );
  }, [visiblePlans, filterPlanId, filterMilestone]);

  async function handleQuickStartWork(ticketKey: string) {
    setBoardError(null);
    try {
      await api.startWork(board.project.slug, ticketKey, {
        worker_label: "Human",
        manual_lock: true,
      });
      onRefresh();
    } catch (err) {
      setBoardError((err as Error).message);
    }
  }

  async function handleDrop(targetStatus: DropStatusTarget) {
    setDragOverCol(null);
    if (!draggedKey) return;
    const key = draggedKey;
    setDraggedKey(null);
    setBoardError(null);
    if (targetStatus === "blocked") {
      // Blocking always needs a reason, so ask for it instead of PATCHing straight away.
      const ticket = board.tickets.find((t) => t.key === key);
      if (ticket && ticket.status !== "blocked") setBlockTarget(ticket);
      return;
    }
    try {
      await api.updateTicket(board.project.slug, key, { status: targetStatus });
      onRefresh();
    } catch (err) {
      setBoardError((err as Error).message);
    }
  }

  async function handleApprovePlan(planKey: string) {
    setApprovingPlan(planKey);
    try {
      await api.approvePlan(board.project.slug, planKey);
      onRefresh();
    } finally {
      setApprovingPlan(null);
    }
  }

  const activeFilterLabel = useMemo(() => {
    if (filterSubplanId) {
      for (const p of board.plans) {
        const sp = p.subplans.find((s) => s.id === filterSubplanId);
        if (sp) return `${p.key} / ${sp.key} · ${sp.title}`;
      }
    }
    if (filterPlanId) {
      const p = board.plans.find((x) => x.id === filterPlanId);
      if (p) return `${p.key} · ${p.title}`;
    }
    return null;
  }, [board.plans, filterPlanId, filterSubplanId]);

  return (
    <div className="flex flex-col h-full min-h-0">
      {/* Collapsible Active Plans Strip */}
      <div className="px-5 pt-4 pb-2 shrink-0">
        <div className="flex items-center justify-between gap-3 flex-wrap mb-2">
          <button
            onClick={() => setStripExpanded((v) => !v)}
            className="inline-flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400 hover:text-slate-800 dark:hover:text-slate-200"
          >
            <Layers className="h-3.5 w-3.5 text-indigo-500" />
            Plans ({visiblePlans.length})
            {stripExpanded ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
          </button>

          {/* Compact Filter Toolbar */}
          <div className="flex items-center gap-2 flex-wrap">
            {milestones.length > 0 && (
              <select
                aria-label="Filter plans and tickets by milestone"
                value={filterMilestone}
                onChange={(e) => {
                  setFilterPlanId(null);
                  setFilterSubplanId(null);
                  setMilestoneId(e.target.value);
                }}
                className="max-w-60 truncate rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 px-2.5 py-1.5 text-xs"
              >
                <option value="">All milestones</option>
                <option value="unassigned">Unassigned</option>
                {milestones.map((m) => <option key={m.id} value={m.id}>{m.key} · {m.title}</option>)}
              </select>
            )}
            {activeFilterLabel && (
              <button
                onClick={() => {
                  setFilterPlanId(null);
                  setFilterSubplanId(null);
                }}
                className="inline-flex items-center gap-1.5 rounded-full bg-indigo-100 dark:bg-indigo-950 text-indigo-700 dark:text-indigo-300 px-2.5 py-1 text-xs font-semibold"
              >
                <Filter className="h-3 w-3" />
                {activeFilterLabel}
                <X className="h-3 w-3" />
              </button>
            )}

            <div className="inline-flex items-center rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 p-0.5 text-[11px]">
              <button
                onClick={() => setFilterTier("ALL")}
                className={`px-2 py-1 rounded-lg font-semibold transition-colors ${
                  filterTier === "ALL"
                    ? "bg-slate-900 dark:bg-slate-100 text-white dark:text-slate-900"
                    : "text-slate-500 hover:text-slate-800 dark:hover:text-slate-200"
                }`}
              >
                All Tiers
              </button>
              {board.tiers.map((tier) => (
                <button
                  key={tier.code}
                  onClick={() => setFilterTier(filterTier === tier.code ? "ALL" : tier.code)}
                  className={`px-2 py-1 rounded-lg font-semibold transition-colors ${
                    filterTier === tier.code
                      ? "text-white shadow-xs"
                      : "text-slate-500 hover:text-slate-800 dark:hover:text-slate-200"
                  }`}
                  style={filterTier === tier.code ? { backgroundColor: tier.color } : undefined}
                >
                  {tier.code}
                </button>
              ))}
            </div>

            <div className="relative">
              <Search className="h-3.5 w-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
              <input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Filter cards..."
                className="w-40 sm:w-48 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 pl-8 pr-3 py-1.5 text-xs focus:outline-none focus:ring-2 focus:ring-indigo-500"
              />
            </div>
          </div>
        </div>

        {stripExpanded && (
          <div className="flex gap-3 overflow-x-auto pb-2">
            {board.plans.length === 0 ? (
              <div className="w-full rounded-2xl border border-dashed border-slate-300 dark:border-slate-700 bg-white/60 dark:bg-slate-900/40 px-5 py-4 flex items-center justify-between gap-4">
                <div>
                  <div className="text-sm font-semibold text-slate-800 dark:text-slate-200">
                    No plans on this board yet
                  </div>
                  <p className="text-xs text-slate-500 mt-0.5">
                    Drop a raw idea into Planning so a top-tier agent can decompose it into Subplans &amp; Dev Tickets.
                  </p>
                </div>
                <button
                  onClick={onNewPlan}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 px-3.5 py-2 text-xs font-semibold text-white shrink-0"
                >
                  <Plus className="h-3.5 w-3.5" />
                  New Plan / Idea
                </button>
              </div>
            ) : (
              !visiblePlans.length ? (
                <p className="p-3 text-xs text-slate-500">No plans match this milestone filter.</p>
              ) : visiblePlans.map((plan) => {
                const pct =
                  plan.ticket_total > 0 ? Math.round((plan.ticket_qa_passed / plan.ticket_total) * 100) : 0;
                const isSelected = filterPlanId === plan.id && !filterSubplanId;
                return (
                  <div
                    key={plan.id}
                    onClick={() => {
                      setFilterSubplanId(null);
                      setFilterPlanId(isSelected ? null : plan.id);
                    }}
                    className={`min-w-[270px] max-w-[320px] shrink-0 rounded-2xl border p-3.5 cursor-pointer transition-all ${
                      isSelected
                        ? "bg-indigo-50/70 dark:bg-indigo-950/40 border-indigo-400 dark:border-indigo-600 shadow-sm"
                        : "bg-white dark:bg-slate-900 border-slate-200/90 dark:border-slate-800 hover:border-slate-300 dark:hover:border-slate-700 shadow-xs"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2 mb-1.5">
                      <span className="font-mono text-[11px] font-bold text-slate-500 shrink-0 whitespace-nowrap">{plan.key}</span>
                      {plan.milestone_key && (
                        <span className="min-w-0 flex-1 truncate text-[11px] font-semibold text-indigo-600 dark:text-indigo-400" title={plan.milestone_title || ""}>
                          {plan.milestone_key} · {plan.milestone_title}
                        </span>
                      )}
                      <span className="shrink-0">
                        <PlanStatusPill status={plan.status} />
                      </span>
                    </div>
                    <div className="text-sm font-semibold text-slate-900 dark:text-slate-100 truncate">
                      {plan.title}
                    </div>
                    <div className="mt-2.5">
                      <div className="flex items-center justify-between text-[11px] text-slate-500 mb-1">
                        <span>
                          {plan.ticket_total > 0
                            ? `${plan.ticket_qa_passed}/${plan.ticket_total} QA verified`
                            : "Awaiting ticket slicing"}
                        </span>
                        <span className="font-mono font-semibold">{pct}%</span>
                      </div>
                      <div className="h-1.5 w-full rounded-full bg-slate-100 dark:bg-slate-800 overflow-hidden">
                        <div
                          className={`h-full rounded-full transition-all duration-300 ${
                            plan.status === "done" ? "bg-emerald-500" : "bg-indigo-500"
                          }`}
                          style={{ width: `${plan.status === "done" ? 100 : pct}%` }}
                        />
                      </div>
                    </div>

                    {plan.subplans.length > 0 && (
                      <div className="flex flex-wrap gap-1 mt-2.5">
                        {plan.subplans.map((sp) => {
                          const spSelected = filterSubplanId === sp.id;
                          return (
                            <button
                              key={sp.id}
                              onClick={(e) => {
                                e.stopPropagation();
                                setFilterPlanId(plan.id);
                                setFilterSubplanId(spSelected ? null : sp.id);
                              }}
                              className={`rounded-md px-1.5 py-0.5 text-[10px] font-medium border transition-colors ${
                                spSelected
                                  ? "bg-indigo-600 text-white border-indigo-600"
                                  : sp.status === "done"
                                  ? "bg-emerald-50 dark:bg-emerald-950/50 text-emerald-700 dark:text-emerald-300 border-emerald-200 dark:border-emerald-800"
                                  : "bg-slate-50 dark:bg-slate-800 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:border-indigo-300"
                              }`}
                            >
                              {sp.key} · {sp.ticket_done}/{sp.ticket_total}
                            </button>
                          );
                        })}
                      </div>
                    )}

                    {(plan.status === "awaiting_plan_approval" || plan.status === "awaiting_final_approval") && (
                      <button
                        disabled={approvingPlan === plan.key}
                        onClick={(e) => {
                          e.stopPropagation();
                          handleApprovePlan(plan.key);
                        }}
                        className="mt-2.5 w-full rounded-xl bg-rose-600 hover:bg-rose-500 text-white py-1.5 text-xs font-semibold shadow-xs"
                      >
                        {plan.status === "awaiting_plan_approval" ? "Approve Plan & Start Dev" : "Approve Final Sign-Off"}
                      </button>
                    )}
                  </div>
                );
              })
            )}
          </div>
        )}
      </div>

      {/* Drag-and-drop / transition error toast */}
      {boardError && (
        <div className="px-5 pb-2 shrink-0">
          <div className="flex items-start justify-between gap-3 rounded-xl bg-rose-50 dark:bg-rose-950/70 border border-rose-200 dark:border-rose-800 px-3.5 py-2.5 text-xs text-rose-700 dark:text-rose-200 shadow-xs">
            <div className="flex items-start gap-2">
              <AlertCircle className="h-4 w-4 shrink-0 mt-0.5 text-rose-500" />
              <span>{boardError}</span>
            </div>
            <button
              onClick={() => setBoardError(null)}
              className="rounded p-0.5 text-rose-400 hover:text-rose-600 shrink-0"
              aria-label="Dismiss board error"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      )}

      {/* 7-Column Trello Kanban Board */}
      <div className="flex-1 overflow-x-auto overflow-y-hidden px-5 pb-5">
        <div className="grid grid-cols-7 gap-3.5 min-w-[1480px] h-full">
          {/* Column 1: Planning */}
          <KanbanColumnShell
            title="Planning"
            accent="bg-amber-500"
            count={planningPlans.length}
            subtitle="Top-tier slicing"
          >
            {planningPlans.length === 0 ? (
              <EmptyColumnHint text="Drop a new idea with + New Plan" />
            ) : (
              planningPlans.map((plan) => (
                <div
                  key={plan.id}
                  className="rounded-xl bg-white dark:bg-slate-900 border border-slate-200/90 dark:border-slate-800 p-3.5 shadow-xs space-y-2.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-[11px] font-bold text-amber-600 dark:text-amber-400">
                      {plan.key}
                    </span>
                    <PlanStatusPill status={plan.status} />
                  </div>
                  <div className="text-sm font-semibold text-slate-900 dark:text-slate-100 leading-snug">
                    {plan.title}
                  </div>
                  {plan.raw_request && (
                    <p className="text-xs text-slate-500 dark:text-slate-400 line-clamp-3">
                      {plan.raw_request}
                    </p>
                  )}
                  <div className="flex items-center justify-between gap-2 pt-1">
                    <span className="text-[10px] font-semibold uppercase tracking-wider text-amber-600 dark:text-amber-400 bg-amber-50 dark:bg-amber-950/60 px-2 py-0.5 rounded-full">
                      Requires {board.project.config.min_planning_tier_code}+
                    </span>
                  </div>
                  {plan.active_lease && <LeaseBadge lease={plan.active_lease} compact />}
                  {plan.status === "awaiting_plan_approval" && (
                    <button
                      disabled={approvingPlan === plan.key}
                      onClick={() => handleApprovePlan(plan.key)}
                      className="w-full rounded-lg bg-rose-600 hover:bg-rose-500 text-white py-1.5 text-xs font-semibold"
                    >
                      Approve Plan
                    </button>
                  )}
                </div>
              ))
            )}
          </KanbanColumnShell>

          {/* Column 2: Ready / Rework */}
          <KanbanColumnShell
            title="Ready"
            accent="bg-sky-500"
            count={readyTickets.length}
            subtitle="Queued for Dev"
            headerAction={
              quickAddPlan && onAddTicketForPlan ? (
                <button
                  onClick={() => onAddTicketForPlan(quickAddPlan, filterMilestone === "unassigned" ? "" : milestones.find((m) => m.id === filterMilestone)?.key)}
                  title={`Add ticket to ${quickAddPlan.key}`}
                  aria-label="Add ticket"
                  className="rounded-lg p-1 text-slate-500 hover:bg-white dark:hover:bg-slate-800 hover:text-indigo-600 transition-colors"
                >
                  <Plus className="h-3.5 w-3.5" />
                </button>
              ) : undefined
            }
            isDragOver={dragOverCol === "ready"}
            onDragOver={(e) => {
              e.preventDefault();
              setDragOverCol("ready");
            }}
            onDragLeave={() => setDragOverCol(null)}
            onDrop={() => handleDrop("ready")}
          >
            {readyTickets.length === 0 ? (
              <EmptyColumnHint text="No queued Dev tickets" />
            ) : (
              readyTickets.map((t) => (
                <TicketCard
                  key={t.id}
                  ticket={t}
                  onClick={() => onSelectTicket(t.key)}
                  onDragStart={() => setDraggedKey(t.key)}
                  isLiveUpdated={Boolean(recentlyUpdatedIds?.[t.id])}
                  onQuickStart={
                    !t.is_blocked && ["ready", "rework"].includes(t.status)
                      ? () => handleQuickStartWork(t.key)
                      : undefined
                  }
                />
              ))
            )}
          </KanbanColumnShell>

          {/* Column 3: Blocked */}
          <KanbanColumnShell
            title="Blocked"
            accent="bg-rose-500"
            count={blockedTickets.length}
            subtitle={blockedDueCount > 0 ? `${blockedDueCount} check${blockedDueCount === 1 ? "" : "s"} due` : "Waiting on a blocker"}
            isDragOver={dragOverCol === "blocked"}
            onDragOver={(e) => {
              e.preventDefault();
              setDragOverCol("blocked");
            }}
            onDragLeave={() => setDragOverCol(null)}
            onDrop={() => handleDrop("blocked")}
          >
            {blockedTickets.length === 0 ? (
              <EmptyColumnHint text="Drop a ticket here and say why it can't move" />
            ) : (
              blockedTickets.map((t) => (
                <TicketCard
                  key={t.id}
                  ticket={t}
                  onClick={() => onSelectTicket(t.key)}
                  onDragStart={() => setDraggedKey(t.key)}
                  isLiveUpdated={Boolean(recentlyUpdatedIds?.[t.id])}
                />
              ))
            )}
          </KanbanColumnShell>

          {/* Column 4: In Dev */}
          <KanbanColumnShell
            title="In Dev"
            accent="bg-indigo-500"
            count={inDevTickets.length}
            subtitle="Active implementation"
            isDragOver={dragOverCol === "in_dev"}
            onDragOver={(e) => {
              e.preventDefault();
              setDragOverCol("in_dev");
            }}
            onDragLeave={() => setDragOverCol(null)}
            onDrop={() => handleDrop("in_dev")}
          >
            {inDevTickets.length === 0 ? (
              <EmptyColumnHint text="No active Dev sessions" />
            ) : (
              inDevTickets.map((t) => (
                <TicketCard
                  key={t.id}
                  ticket={t}
                  onClick={() => onSelectTicket(t.key)}
                  onDragStart={() => setDraggedKey(t.key)}
                  isLiveUpdated={Boolean(recentlyUpdatedIds?.[t.id])}
                  onQuickStart={
                    !t.is_blocked && ["ready", "rework"].includes(t.status)
                      ? () => handleQuickStartWork(t.key)
                      : undefined
                  }
                />
              ))
            )}
          </KanbanColumnShell>

          {/* Column 5: QA */}
          <KanbanColumnShell
            title="QA"
            accent="bg-violet-500"
            count={qaTickets.length}
            subtitle="Rigorous testing"
            isDragOver={dragOverCol === "ready_for_qa"}
            onDragOver={(e) => {
              e.preventDefault();
              setDragOverCol("ready_for_qa");
            }}
            onDragLeave={() => setDragOverCol(null)}
            onDrop={() => handleDrop("ready_for_qa")}
          >
            {qaTickets.length === 0 ? (
              <EmptyColumnHint text="No tickets in QA" />
            ) : (
              qaTickets.map((t) => (
                <TicketCard
                  key={t.id}
                  ticket={t}
                  onClick={() => onSelectTicket(t.key)}
                  onDragStart={() => setDraggedKey(t.key)}
                  isLiveUpdated={Boolean(recentlyUpdatedIds?.[t.id])}
                  onQuickStart={
                    !t.is_blocked && ["ready", "rework"].includes(t.status)
                      ? () => handleQuickStartWork(t.key)
                      : undefined
                  }
                />
              ))
            )}
          </KanbanColumnShell>

          {/* Column 6: Plan Check (Alignment) */}
          <KanbanColumnShell
            title="Plan Check"
            accent="bg-purple-500"
            count={alignmentItems.length + qaPassedWaiting.length}
            subtitle="Drift & alignment"
          >
            {alignmentItems.length === 0 && qaPassedWaiting.length === 0 ? (
              <EmptyColumnHint text="Alignment checks trigger when QA passes" />
            ) : (
              <>
                {alignmentItems.map((item) =>
                  item.kind === "plan" ? (
                    <div
                      key={`aln-p-${item.plan.id}`}
                      className="rounded-xl bg-gradient-to-br from-purple-50 to-white dark:from-purple-950/50 dark:to-slate-900 border border-purple-200 dark:border-purple-800/80 p-3.5 shadow-xs space-y-2"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="inline-flex items-center gap-1 whitespace-nowrap shrink-0 font-mono text-[11px] font-bold text-purple-700 dark:text-purple-300">
                          <Sparkles className="h-3 w-3 shrink-0" /> {item.plan.key}
                        </span>
                        <PlanStatusPill status={item.plan.status} />
                      </div>
                      <div className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                        Final Plan Check: {item.plan.title}
                      </div>
                      <div className="text-[11px] text-slate-500">
                        Verify all {item.plan.ticket_total} QA-passed tickets against original plan goals.
                      </div>
                      {item.plan.active_lease && <LeaseBadge lease={item.plan.active_lease} compact />}
                      {item.plan.status === "awaiting_final_approval" && (
                        <button
                          disabled={approvingPlan === item.plan.key}
                          onClick={() => handleApprovePlan(item.plan.key)}
                          className="w-full rounded-lg bg-rose-600 hover:bg-rose-500 text-white py-1.5 text-xs font-semibold"
                        >
                          Approve Final Sign-Off
                        </button>
                      )}
                    </div>
                  ) : (
                    <div
                      key={`aln-sp-${item.subplan.id}`}
                      className="rounded-xl bg-violet-50/70 dark:bg-violet-950/30 border border-violet-200 dark:border-violet-800/70 p-3.5 shadow-xs space-y-2"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono text-[11px] font-bold text-violet-700 dark:text-violet-300">
                          {item.subplan.key}
                        </span>
                        <PlanStatusPill status={item.subplan.status} />
                      </div>
                      <div className="text-xs font-semibold text-slate-900 dark:text-slate-100">
                        Subplan Check: {item.subplan.title}
                      </div>
                      <div className="text-[11px] text-slate-500">
                        Parent: {item.plan.key} · {item.subplan.ticket_done}/{item.subplan.ticket_total} QA passed
                      </div>
                      {item.subplan.active_lease && <LeaseBadge lease={item.subplan.active_lease} compact />}
                    </div>
                  )
                )}

                {qaPassedWaiting.map((t) => (
                  <TicketCard
                    key={t.id}
                    ticket={t}
                    onClick={() => onSelectTicket(t.key)}
                    onDragStart={() => setDraggedKey(t.key)}
                    isLiveUpdated={Boolean(recentlyUpdatedIds?.[t.id])}
                    subtleLabel="QA Passed · Awaiting Alignment"
                  />
                ))}
              </>
            )}
          </KanbanColumnShell>

          {/* Column 7: Done */}
          <KanbanColumnShell
            title="Done"
            accent="bg-emerald-500"
            count={doneTickets.length}
            subtitle="Verified & aligned"
            isDragOver={dragOverCol === "done"}
            onDragOver={(e) => {
              e.preventDefault();
              setDragOverCol("done");
            }}
            onDragLeave={() => setDragOverCol(null)}
            onDrop={() => handleDrop("done")}
          >
            {doneTickets.length === 0 ? (
              <EmptyColumnHint text="Completed tickets land here" />
            ) : (
              doneTickets.map((t) => (
                <TicketCard
                  key={t.id}
                  ticket={t}
                  onClick={() => onSelectTicket(t.key)}
                  onDragStart={() => setDraggedKey(t.key)}
                  isLiveUpdated={Boolean(recentlyUpdatedIds?.[t.id])}
                  onQuickStart={
                    !t.is_blocked && ["ready", "rework"].includes(t.status)
                      ? () => handleQuickStartWork(t.key)
                      : undefined
                  }
                />
              ))
            )}
          </KanbanColumnShell>
        </div>
      </div>
      {blockTarget && (
        <BlockTicketModal
          projectSlug={board.project.slug}
          ticket={blockTarget}
          onClose={() => setBlockTarget(null)}
          onBlocked={onRefresh}
        />
      )}
    </div>
  );
}

function KanbanColumnShell({
  title,
  subtitle,
  accent,
  count,
  headerAction,
  isDragOver = false,
  onDragOver,
  onDragLeave,
  onDrop,
  children,
}: {
  title: string;
  subtitle: string;
  accent: string;
  count: number;
  headerAction?: React.ReactNode;
  isDragOver?: boolean;
  onDragOver?: (e: React.DragEvent) => void;
  onDragLeave?: () => void;
  onDrop?: () => void;
  children: React.ReactNode;
}) {
  return (
    <div
      onDragOver={onDragOver}
      onDragLeave={onDragLeave}
      onDrop={onDrop}
      className={`flex flex-col rounded-2xl border transition-colors h-full min-h-0 overflow-hidden ${
        isDragOver
          ? "bg-indigo-50/80 dark:bg-indigo-950/40 border-indigo-400"
          : "bg-slate-200/55 dark:bg-slate-900/65 border-slate-200/80 dark:border-slate-800/90"
      }`}
    >
      <div className="px-3.5 py-3 flex items-center justify-between gap-2 shrink-0">
        <div className="flex items-center gap-2 min-w-0">
          <span className={`h-2.5 w-2.5 rounded-full shrink-0 ${accent}`} />
          <div className="min-w-0">
            <h3 className="text-xs font-bold text-slate-800 dark:text-slate-100 leading-none">{title}</h3>
            <div className="text-[10px] text-slate-500 dark:text-slate-400 mt-0.5 truncate">{subtitle}</div>
          </div>
        </div>
        <div className="flex items-center gap-1.5 shrink-0">
          {headerAction}
          <span className="rounded-full bg-white/90 dark:bg-slate-800 px-2 py-0.5 text-[11px] font-bold text-slate-600 dark:text-slate-300 shadow-2xs">
            {count}
          </span>
        </div>
      </div>
      <div className="flex-1 overflow-y-auto px-2.5 pb-3 space-y-2.5">{children}</div>
    </div>
  );
}

function EmptyColumnHint({ text }: { text: string }) {
  return (
    <div className="rounded-xl border border-dashed border-slate-300/80 dark:border-slate-700/70 px-3 py-6 text-center text-[11px] text-slate-400 dark:text-slate-500">
      {text}
    </div>
  );
}

function TicketCard({
  ticket,
  onClick,
  onDragStart,
  onQuickStart,
  subtleLabel,
  isLiveUpdated = false,
}: {
  ticket: Ticket;
  onClick: () => void;
  onDragStart: () => void;
  onQuickStart?: () => void;
  subtleLabel?: string;
  isLiveUpdated?: boolean;
}) {
  return (
    <div
      draggable
      onDragStart={onDragStart}
      onClick={onClick}
      className={`group rounded-xl bg-white dark:bg-slate-900 border transition-all cursor-pointer shadow-xs hover:shadow-md hover:-translate-y-0.5 overflow-hidden ${
        isLiveUpdated ? "live-flash-ring " : ""
      }${
        ticket.status === "blocked"
          ? "border-rose-300 dark:border-rose-800"
          : ticket.status === "rework"
          ? "border-orange-300 dark:border-orange-800/80"
          : "border-slate-200/90 dark:border-slate-800 hover:border-indigo-300 dark:hover:border-indigo-700"
      }`}
    >
      {/* Subtle Trello color bar matching Capability Tier */}
      <div className="h-1 w-full" style={{ backgroundColor: ticket.tier.color }} />

      <div className="p-3 space-y-2">
        <div className="flex items-center justify-between gap-1.5">
          <div className="flex items-center gap-1.5 min-w-0">
            <span className="font-mono text-[11px] font-bold text-slate-500 dark:text-slate-400">
              {ticket.key}
            </span>
            {ticket.subplan_key && (
              <span className="text-[10px] font-medium text-slate-400 dark:text-slate-500 truncate">
                · {ticket.subplan_key}
              </span>
            )}
            {ticket.milestone_key && (
              <span className="text-[10px] font-semibold text-indigo-500 shrink-0" title={ticket.milestone_title || ""}>
                {ticket.milestone_key}
              </span>
            )}
          </div>
          <TierPill
            code={ticket.tier.code}
            name={ticket.tier.name}
            color={ticket.tier.color}
            escalated={ticket.escalated}
            initialCode={ticket.initial_tier_code}
            compact
          />
        </div>

        <div className="text-[13px] font-semibold text-slate-900 dark:text-slate-100 leading-snug group-hover:text-indigo-600 dark:group-hover:text-indigo-400 transition-colors">
          {ticket.title}
        </div>

        {ticket.blocker && <BlockerSummary blocker={ticket.blocker} />}

        {/* Status flags */}
        <div className="flex flex-wrap gap-1">
          {ticket.blocker && <BlockerChip blocker={ticket.blocker} />}
          {ticket.rework_count > 0 && ticket.status !== "done" && (
            <StatusFlagChip type="rework" label={`Rework #${ticket.rework_count}`} />
          )}
          {ticket.kind === "alignment_fix" && <StatusFlagChip type="alignment_fix" label="Alignment Fix" />}
          {ticket.is_blocked && ticket.status !== "done" && (
            <StatusFlagChip
              type="blocked"
              label={`Precond: ${ticket.blockers.map((b) => b.key).join(", ")}`}
            />
          )}
          {!ticket.is_blocked && ticket.preconditions.length > 0 && ticket.status !== "done" && (
            <span
              title={`Preconditions satisfied: ${ticket.preconditions.map((p) => p.key).join(", ")}`}
              className="inline-flex items-center gap-1 rounded-md bg-emerald-50 dark:bg-emerald-950/50 text-emerald-700 dark:text-emerald-300 px-1.5 py-0.5 text-[10px] font-medium"
            >
              <CheckCircle2 className="h-3 w-3" />
              Precond met ({ticket.preconditions.length})
            </span>
          )}
          {ticket.status === "ready_for_qa" && <StatusFlagChip type="qa_waiting" label="Waiting for QA" />}
          {subtleLabel && (
            <span className="inline-flex items-center gap-1 rounded-md bg-emerald-50 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300 px-1.5 py-0.5 text-[10px] font-medium">
              <CheckCircle2 className="h-3 w-3" /> {subtleLabel}
            </span>
          )}
        </div>

        {ticket.active_lease && <LeaseBadge lease={ticket.active_lease} compact />}

        {/* Card footer */}
        <div className="flex items-center justify-between gap-2 pt-1 text-[11px]">
          <span
            className={`inline-flex items-center gap-1 font-medium ${
              ticket.all_acceptance_criteria_checked
                ? "text-emerald-600 dark:text-emerald-400"
                : ticket.acceptance_criteria_checked > 0
                ? "text-indigo-600 dark:text-indigo-400"
                : "text-slate-400"
            }`}
            title={`${ticket.acceptance_criteria_checked} of ${ticket.acceptance_criteria_total} acceptance criteria checked`}
          >
            <CheckSquare className="h-3 w-3" />
            {ticket.acceptance_criteria_checked}/{ticket.acceptance_criteria_total} criteria
          </span>
          <div className="flex items-center gap-2 shrink-0">
            {onQuickStart && (
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  onQuickStart();
                }}
                title="Mark as being worked on (locks ticket from parallel pickup)"
                className="inline-flex items-center gap-1 rounded-md bg-indigo-50 dark:bg-indigo-950/70 hover:bg-indigo-600 text-indigo-600 dark:text-indigo-300 hover:text-white border border-indigo-200/80 dark:border-indigo-800 px-1.5 py-0.5 text-[10px] font-semibold transition-colors"
              >
                <Play className="h-2.5 w-2.5 fill-current" />
                Start
              </button>
            )}
            {ticket.comment_count > 0 && (
              <span className="inline-flex items-center gap-1 text-slate-400">
                <MessageSquare className="h-3 w-3" /> {ticket.comment_count}
              </span>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

const RESUME_LABELS: Record<string, string> = {
  draft: "Draft",
  ready: "Ready",
  rework: "Rework",
  ready_for_qa: "QA",
};

/** The reason a ticket is blocked plus its next scheduled check, shown on the card itself. */
function BlockerSummary({ blocker }: { blocker: NonNullable<Ticket["blocker"]> }) {
  return (
    <div className="rounded-lg bg-rose-50 dark:bg-rose-950/40 border border-rose-200/80 dark:border-rose-900/70 px-2 py-1.5 space-y-1">
      <p className="text-[11px] leading-snug text-rose-900 dark:text-rose-100 line-clamp-3" title={blocker.reason}>
        {blocker.reason}
      </p>
      <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-0.5 text-[10px]">
        {blocker.recheck_due ? (
          <span className="inline-flex items-center gap-1 whitespace-nowrap font-semibold text-rose-700 dark:text-rose-300">
            <span className="h-1.5 w-1.5 rounded-full bg-rose-500 animate-pulse" />
            Check due
          </span>
        ) : (
          <span className="whitespace-nowrap text-rose-600/80 dark:text-rose-300/80" title={blocker.recheck_at || ""}>
            Next check {timeUntil(blocker.recheck_at)}
          </span>
        )}
        <span className="whitespace-nowrap text-slate-500 dark:text-slate-400">
          {blocker.check_count > 0 ? `${blocker.check_count}× checked · ` : ""}
          Returns to {RESUME_LABELS[blocker.resume_status] || blocker.resume_status}
        </span>
      </div>
    </div>
  );
}
