import { useState } from "react";
import { CheckCircle2, CheckSquare, Flag, GitMerge, Layers, Plus, ShieldCheck } from "lucide-react";
import { api } from "../api";
import type { BoardData, Plan } from "../types";
import { BlockerChip, LeaseBadge, PlanStatusPill, StatusFlagChip, TierPill } from "../components/Badges";

export function PlansView({
  board,
  onSelectMilestone,
  onSelectTicket,
  onNewPlan,
  onAddTicketForPlan,
  onRefresh,
}: {
  board: BoardData;
  onSelectMilestone: (id: string) => void;
  onSelectTicket: (ticketKey: string) => void;
  onNewPlan: () => void;
  onAddTicketForPlan: (plan: Plan) => void;
  onRefresh: () => void;
}) {
  const [busyPlan, setBusyPlan] = useState<string | null>(null);

  async function toggleGate(
    plan: Plan,
    field: "require_plan_approval" | "require_final_approval" | "align_subplans",
    nextValue: boolean
  ) {
    setBusyPlan(plan.key);
    try {
      await api.updatePlanGates(board.project.slug, plan.key, { [field]: nextValue });
      onRefresh();
    } finally {
      setBusyPlan(null);
    }
  }

  async function approve(planKey: string) {
    setBusyPlan(planKey);
    try {
      await api.approvePlan(board.project.slug, planKey);
      onRefresh();
    } finally {
      setBusyPlan(null);
    }
  }

  return (
    <div className="max-w-6xl mx-auto px-6 py-6 space-y-6">
      <div className="flex items-center justify-between gap-4 flex-wrap">
        <div>
          <h1 className="text-xl font-bold text-slate-900 dark:text-slate-100">Plans &amp; Subplan Hierarchy</h1>
          <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
            Track original goals, independent subplan contracts, dependencies, and per-plan review gates.
          </p>
        </div>
        <button
          onClick={onNewPlan}
          className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 px-4 py-2 text-xs font-semibold text-white shadow-sm"
        >
          <Plus className="h-4 w-4" /> New Plan / Idea
        </button>
      </div>

      {board.plans.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 p-12 text-center">
          <Layers className="h-8 w-8 text-slate-300 mx-auto mb-3" />
          <div className="text-sm font-semibold text-slate-700 dark:text-slate-200">No plans yet</div>
          <p className="text-xs text-slate-500 mt-1">
            Create your first Plan to see the Plan → Subplan → Ticket tree here.
          </p>
        </div>
      ) : (
        <div className="space-y-5">
          {board.plans.map((plan) => {
            const planTickets = board.tickets.filter((t) => t.plan_id === plan.id);
            const pct =
              plan.ticket_total > 0 ? Math.round((plan.ticket_qa_passed / plan.ticket_total) * 100) : 0;

            return (
              <div
                key={plan.id}
                id={plan.id}
                tabIndex={-1}
                className="scroll-mt-6 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-xs overflow-hidden focus-visible:outline-indigo-500"
              >
                {/* Plan Header */}
                <div className="p-5 border-b border-slate-100 dark:border-slate-800 space-y-3">
                  <div className="flex items-start justify-between gap-4 flex-wrap">
                    <div className="space-y-1">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="font-mono text-xs font-bold px-2 py-0.5 rounded-md bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300">
                          {plan.key}
                        </span>
                        <PlanStatusPill status={plan.status} />
                        {plan.milestone_id && (
                          <button
                            onClick={() => onSelectMilestone(plan.milestone_id!)}
                            title="View this milestone on the roadmap"
                            className="inline-flex max-w-full items-center gap-1.5 rounded-lg border border-indigo-200 bg-indigo-50 px-2 py-1 text-xs font-semibold text-indigo-700 hover:bg-indigo-100 dark:border-indigo-800 dark:bg-indigo-950 dark:text-indigo-300"
                          >
                            <Flag className="h-3.5 w-3.5 shrink-0" />
                            <span className="truncate">{plan.milestone_key} · {plan.milestone_title}</span>
                          </button>
                        )}
                        {plan.active_lease && <LeaseBadge lease={plan.active_lease} />}
                      </div>
                      <h2 className="text-base font-bold text-slate-900 dark:text-slate-100">{plan.title}</h2>
                    </div>

                    <div className="flex items-center gap-2">
                      {(plan.status === "awaiting_plan_approval" || plan.status === "awaiting_final_approval") && (
                        <button
                          disabled={busyPlan === plan.key}
                          onClick={() => approve(plan.key)}
                          className="rounded-xl bg-rose-600 hover:bg-rose-500 px-3.5 py-2 text-xs font-semibold text-white"
                        >
                          {plan.status === "awaiting_plan_approval" ? "Approve Plan" : "Approve Final Sign-Off"}
                        </button>
                      )}
                      {plan.status !== "needs_plan" && plan.status !== "done" && (
                        <button
                          onClick={() => onAddTicketForPlan(plan)}
                          className="inline-flex items-center gap-1 rounded-xl border border-slate-200 dark:border-slate-700 px-3 py-1.5 text-xs font-semibold text-slate-700 dark:text-slate-200 hover:bg-slate-50 dark:hover:bg-slate-800"
                        >
                          <Plus className="h-3.5 w-3.5" /> Add Ticket
                        </button>
                      )}
                    </div>
                  </div>

                  {(plan.spec_md || plan.raw_request) && (
                    <p className="text-xs text-slate-600 dark:text-slate-300 whitespace-pre-wrap leading-relaxed">
                      {plan.spec_md || plan.raw_request}
                    </p>
                  )}

                  {(plan.goals.length > 0 || plan.non_goals.length > 0) && (
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-3 pt-1">
                      {plan.goals.length > 0 && (
                        <div className="rounded-xl bg-emerald-50/60 dark:bg-emerald-950/30 border border-emerald-200/70 dark:border-emerald-900 p-3">
                          <div className="text-[10px] font-bold uppercase tracking-wider text-emerald-700 dark:text-emerald-400 mb-1.5">
                            Original Goals
                          </div>
                          <ul className="space-y-1 text-xs text-slate-700 dark:text-slate-300">
                            {plan.goals.map((g, i) => (
                              <li key={i} className="flex items-start gap-1.5">
                                <CheckCircle2 className="h-3.5 w-3.5 text-emerald-500 shrink-0 mt-0.5" />
                                <span>{g}</span>
                              </li>
                            ))}
                          </ul>
                        </div>
                      )}
                      {plan.non_goals.length > 0 && (
                        <div className="rounded-xl bg-slate-50 dark:bg-slate-950/60 border border-slate-200/80 dark:border-slate-800 p-3">
                          <div className="text-[10px] font-bold uppercase tracking-wider text-slate-500 mb-1.5">
                            Explicit Non-Goals (Drift Guardrails)
                          </div>
                          <ul className="space-y-1 text-xs text-slate-600 dark:text-slate-400 list-disc pl-4">
                            {plan.non_goals.map((ng, i) => (
                              <li key={i}>{ng}</li>
                            ))}
                          </ul>
                        </div>
                      )}
                    </div>
                  )}

                  {/* Per-Plan Gate Switches & Progress */}
                  <div className="flex items-center justify-between gap-4 flex-wrap pt-2">
                    <div className="flex items-center gap-4 flex-wrap text-xs">
                      <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-slate-500">
                        <ShieldCheck className="h-3.5 w-3.5 text-indigo-500" /> Gates:
                      </span>
                      <GateToggle
                        label="Pause after Planning"
                        checked={plan.effective_gates.require_plan_approval}
                        disabled={busyPlan === plan.key}
                        onChange={(v) => toggleGate(plan, "require_plan_approval", v)}
                      />
                      <GateToggle
                        label="Final Sign-Off"
                        checked={plan.effective_gates.require_final_approval}
                        disabled={busyPlan === plan.key}
                        onChange={(v) => toggleGate(plan, "require_final_approval", v)}
                      />
                      <GateToggle
                        label="Align Subplans"
                        checked={plan.effective_gates.align_subplans}
                        disabled={busyPlan === plan.key}
                        onChange={(v) => toggleGate(plan, "align_subplans", v)}
                      />
                    </div>
                    <div className="flex items-center gap-2 text-xs text-slate-500">
                      <span>
                        {plan.ticket_qa_passed}/{plan.ticket_total} QA passed
                      </span>
                      <div className="w-24 h-2 rounded-full bg-slate-100 dark:bg-slate-800 overflow-hidden">
                        <div
                          className={`h-full rounded-full ${plan.status === "done" ? "bg-emerald-500" : "bg-indigo-500"}`}
                          style={{ width: `${plan.status === "done" ? 100 : pct}%` }}
                        />
                      </div>
                    </div>
                  </div>
                </div>

                {/* Subplans & Tickets Tree */}
                {plan.subplans.length > 0 && (
                  <div className="divide-y divide-slate-100 dark:divide-slate-800/80">
                    {plan.subplans.map((sp) => {
                      const spTickets = planTickets.filter((t) => t.subplan_id === sp.id);
                      return (
                        <div key={sp.id} className="p-5 bg-slate-50/40 dark:bg-slate-950/30 space-y-3">
                          <div className="flex items-center justify-between gap-3 flex-wrap">
                            <div className="flex items-center gap-2 flex-wrap">
                              <GitMerge className="h-4 w-4 text-indigo-500" />
                              <span className="font-mono text-xs font-bold text-indigo-600 dark:text-indigo-400">
                                {sp.key}
                              </span>
                              <span className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                                {sp.title}
                              </span>
                              <PlanStatusPill status={sp.status} />
                              {sp.depends_on.length > 0 && (
                                <span className="text-[11px] font-mono text-amber-600 dark:text-amber-400 bg-amber-50 dark:bg-amber-950/60 px-2 py-0.5 rounded-md">
                                  depends on: {sp.depends_on.join(", ")}
                                </span>
                              )}
                            </div>
                            <span className="text-xs text-slate-500">
                              {sp.ticket_done}/{sp.ticket_total} tickets verified
                            </span>
                          </div>
                          {(sp.scope_md || sp.interfaces_md) && (
                            <div className="text-xs text-slate-500 dark:text-slate-400 space-y-1 pl-6">
                              {sp.scope_md && <div><strong>Scope:</strong> {sp.scope_md}</div>}
                              {sp.interfaces_md && <div><strong>Contract:</strong> {sp.interfaces_md}</div>}
                            </div>
                          )}
                          <div className="pl-6 grid grid-cols-1 md:grid-cols-2 gap-2.5">
                            {spTickets.map((t) => (
                              <button
                                key={t.id}
                                onClick={() => onSelectTicket(t.key)}
                                className="text-left rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 hover:border-indigo-400 px-3.5 py-2.5 transition-all flex items-center justify-between gap-3"
                              >
                                <div className="min-w-0">
                                  <div className="flex items-center gap-1.5 flex-wrap">
                                    <span className="font-mono text-[11px] font-bold text-slate-500">{t.key}</span>
                                    <span className="text-xs font-semibold text-slate-800 dark:text-slate-100 truncate">
                                      {t.title}
                                    </span>
                                  </div>
                                  <div className="flex items-center gap-1.5 mt-1 flex-wrap">
                                    <span className="text-[10px] font-mono uppercase text-slate-400">
                                      {t.status.replace(/_/g, " ")}
                                    </span>
                                    <span
                                      className={`inline-flex items-center gap-0.5 text-[10px] font-mono ${
                                        t.all_acceptance_criteria_checked
                                          ? "text-emerald-600 dark:text-emerald-400 font-semibold"
                                          : "text-slate-400"
                                      }`}
                                    >
                                      <CheckSquare className="h-3 w-3" />
                                      {t.acceptance_criteria_checked}/{t.acceptance_criteria_total}
                                    </span>
                                    {t.is_being_worked_on && (
                                      <span className="inline-flex items-center gap-1 rounded-md bg-indigo-50 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-300 border border-indigo-200/70 dark:border-indigo-800 px-1.5 py-0.5 text-[10px] font-semibold">
                                        <span className="h-1.5 w-1.5 rounded-full bg-indigo-500 animate-pulse" />
                                        Working: {t.worked_on_by || "Locked"}
                                      </span>
                                    )}
                                    {t.blocker && <BlockerChip blocker={t.blocker} />}
                                    {t.rework_count > 0 && <StatusFlagChip type="rework" label={`Rework #${t.rework_count}`} />}
                                    {t.is_blocked && (
                                      <StatusFlagChip
                                        type="blocked"
                                        label={`Precond: ${t.blockers.map((b) => b.key).join(", ")}`}
                                      />
                                    )}
                                    {!t.is_blocked && t.preconditions.length > 0 && (
                                      <span className="text-[10px] font-mono text-emerald-600 dark:text-emerald-400">
                                        After {t.preconditions.map((p) => p.key).join(", ")} ✓
                                      </span>
                                    )}
                                  </div>
                                </div>
                                <TierPill
                                  code={t.tier.code}
                                  name={t.tier.name}
                                  color={t.tier.color}
                                  escalated={t.escalated}
                                  compact
                                />
                              </button>
                            ))}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

function GateToggle({
  label,
  checked,
  disabled,
  onChange,
}: {
  label: string;
  checked: boolean;
  disabled: boolean;
  onChange: (next: boolean) => void;
}) {
  return (
    <label className="inline-flex items-center gap-1.5 cursor-pointer select-none">
      <input
        type="checkbox"
        disabled={disabled}
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
        className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
      />
      <span className="text-xs text-slate-700 dark:text-slate-300">{label}</span>
    </label>
  );
}
