import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  Check,
  CheckCircle2,
  FileCode2,
  GitBranch,
  History,
  Link2,
  Lock,
  MessageSquare,
  NotebookPen,
  Play,
  Plus,
  Send,
  ShieldAlert,
  Square,
  Trash2,
  X,
} from "lucide-react";
import { api, timeAgo } from "../api";
import { milestoneHref } from "../utils/milestones";
import type { AcceptanceCriterionItem, CapabilityTier, Milestone, Ticket, TicketDetail } from "../types";
import { BlockerChip, BLOCKER_ICONS, LeaseBadge, StatusFlagChip, TierPill, timeUntil } from "./Badges";
import { BlockTicketModal } from "./Modals";

const STATUS_OPTIONS = [
  { value: "ready", label: "Ready" },
  { value: "rework", label: "Rework" },
  { value: "in_dev", label: "In Dev" },
  { value: "ready_for_qa", label: "Ready for QA" },
  { value: "in_qa", label: "In QA" },
  { value: "qa_passed", label: "QA Passed" },
  { value: "done", label: "Done" },
  { value: "blocked", label: "Blocked…" },
];

export function CardDrawer({
  projectSlug,
  ticketKey,
  milestones,
  tiers,
  allTickets,
  onSelectTicket,
  onClose,
  onUpdated,
  liveVersion = 0,
  onViewInGraph,
}: {
  projectSlug: string;
  ticketKey: string;
  milestones: Milestone[];
  tiers: CapabilityTier[];
  allTickets: Ticket[];
  onSelectTicket: (ticketKey: string) => void;
  onClose: () => void;
  onUpdated: () => void;
  liveVersion?: number;
  onViewInGraph?: (ticketKey: string) => void;
}) {
  const [detail, setDetail] = useState<TicketDetail | null>(null);
  const [tab, setTab] = useState<"handoffs" | "comments" | "timeline">("handoffs");
  const [commentText, setCommentText] = useState("");
  const [newCriterionText, setNewCriterionText] = useState("");
  const [editingNoteId, setEditingNoteId] = useState<string | null>(null);
  const [noteDraft, setNoteDraft] = useState("");
  const [selectedPrecondition, setSelectedPrecondition] = useState("");
  const [workerLabelInput, setWorkerLabelInput] = useState("");
  const [branchInput, setBranchInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [blockModalOpen, setBlockModalOpen] = useState(false);
  const [blockerNote, setBlockerNote] = useState("");
  const lastLiveVersionRef = useRef<number>(liveVersion);

  const load = useCallback(async () => {
    try {
      const data = await api.getTicketDetail(projectSlug, ticketKey);
      setDetail(data);
    } catch (err) {
      setError((err as Error).message);
    }
  }, [projectSlug, ticketKey]);

  useEffect(() => {
    setError(null);
    setNewCriterionText("");
    setEditingNoteId(null);
    setNoteDraft("");
    setSelectedPrecondition("");
    setWorkerLabelInput("");
    setBranchInput("");
    setBlockerNote("");
    setBlockModalOpen(false);
    load();
  }, [load]);

  // Live SSE auto-refresh while drawer is open without resetting draft inputs
  useEffect(() => {
    if (lastLiveVersionRef.current !== liveVersion) {
      lastLiveVersionRef.current = liveVersion;
      load();
    }
  }, [liveVersion, load]);

  async function updateTicket(changes: Parameters<typeof api.updateTicket>[2]) {
    setBusy(true);
    setError(null);
    try {
      await api.updateTicket(projectSlug, ticketKey, changes);
      await load();
      onUpdated();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function toggleCriterion(item: AcceptanceCriterionItem) {
    setBusy(true);
    setError(null);
    try {
      await api.updateCriterion(projectSlug, ticketKey, item.id, {
        checked: !item.checked,
      });
      await load();
      onUpdated();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function saveCriterionNote(criterionId: string) {
    setBusy(true);
    setError(null);
    try {
      await api.updateCriterion(projectSlug, ticketKey, criterionId, {
        evidence_note: noteDraft,
      });
      setEditingNoteId(null);
      setNoteDraft("");
      await load();
      onUpdated();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function handleAddCriterion(e: React.FormEvent) {
    e.preventDefault();
    if (!newCriterionText.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await api.addCriterion(projectSlug, ticketKey, newCriterionText.trim());
      setNewCriterionText("");
      await load();
      onUpdated();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function handleDeleteCriterion(criterionId: string) {
    setBusy(true);
    setError(null);
    try {
      await api.deleteCriterion(projectSlug, ticketKey, criterionId);
      await load();
      onUpdated();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function handleAddPrecondition() {
    if (!detail || !selectedPrecondition) return;
    setBusy(true);
    setError(null);
    try {
      const nextRefs = [...detail.ticket.preconditions.map((p) => p.key), selectedPrecondition];
      await api.setPreconditions(projectSlug, ticketKey, nextRefs);
      setSelectedPrecondition("");
      await load();
      onUpdated();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function handleRemovePrecondition(keyToRemove: string) {
    if (!detail) return;
    setBusy(true);
    setError(null);
    try {
      const nextRefs = detail.ticket.preconditions
        .map((p) => p.key)
        .filter((k) => k !== keyToRemove);
      await api.setPreconditions(projectSlug, ticketKey, nextRefs);
      await load();
      onUpdated();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function handleStartWork(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.startWork(projectSlug, ticketKey, {
        worker_label: workerLabelInput.trim() || "Human",
        branch_or_worktree: branchInput.trim() || undefined,
        manual_lock: true,
      });
      setWorkerLabelInput("");
      setBranchInput("");
      await load();
      onUpdated();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function handleStopWork() {
    setBusy(true);
    setError(null);
    try {
      await api.stopWork(projectSlug, ticketKey, "stopped_from_ui");
      await load();
      onUpdated();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function handleBlockerCheck(stillBlocked: boolean) {
    if (!blockerNote.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await api.checkBlocker(projectSlug, ticketKey, { still_blocked: stillBlocked, note: blockerNote.trim() });
      setBlockerNote("");
      await load();
      onUpdated();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function submitComment(e: React.FormEvent) {
    e.preventDefault();
    if (!commentText.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await api.addComment(projectSlug, {
        entity_type: "ticket",
        entity_ref: ticketKey,
        body_md: commentText.trim(),
      });
      setCommentText("");
      await load();
      onUpdated();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const t = detail?.ticket;
  const availablePreconditions = useMemo(() => {
    if (!t) return [];
    const existing = new Set(t.preconditions.map((p) => p.id));
    return allTickets
      .filter((cand) => cand.id !== t.id && !existing.has(cand.id))
      .sort((a, b) => {
        const aSame = a.plan_id === t.plan_id ? 0 : 1;
        const bSame = b.plan_id === t.plan_id ? 0 : 1;
        if (aSame !== bSame) return aSame - bSame;
        return a.key.localeCompare(b.key, undefined, { numeric: true });
      });
  }, [allTickets, t]);

  const subplanBlockers = useMemo(
    () => (t?.blockers || []).filter((b) => b.type === "subplan"),
    [t]
  );

  const criteriaPct =
    t && t.acceptance_criteria_total > 0
      ? Math.round((t.acceptance_criteria_checked / t.acceptance_criteria_total) * 100)
      : 0;
  const handoffEvents = (detail?.events || []).filter((e) =>
    [
      "dev_submitted",
      "qa_passed",
      "qa_failed",
      "alignment_drift",
      "ticket_auto_escalated",
      "ticket_blocked_human",
      "ticket_blocked",
      "ticket_blocker_updated",
      "blocker_checked",
      "ticket_unblocked",
    ].includes(e.event_type)
  );

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-slate-950/40 backdrop-blur-[1px]"
      onClick={onClose}
    >
      <div
        className="w-full max-w-2xl bg-white dark:bg-slate-900 h-full shadow-2xl border-l border-slate-200 dark:border-slate-800 flex flex-col overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Top bar */}
        <div className="flex items-center justify-between px-6 py-4 border-b border-slate-200 dark:border-slate-800 shrink-0">
          <div className="flex items-center gap-2 flex-wrap">
            <span className="font-mono text-xs font-bold px-2 py-0.5 rounded-md bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300">
              {ticketKey}
            </span>
            {t?.plan_key && (
              <span className="text-xs text-slate-500">
                {t.plan_key}
                {t.subplan_key ? ` / ${t.subplan_key}` : ""}
              </span>
            )}
            {t?.kind === "alignment_fix" && <StatusFlagChip type="alignment_fix" label="Alignment Fix" />}
            {t && t.rework_count > 0 && <StatusFlagChip type="rework" label={`Rework #${t.rework_count}`} />}
            {t?.blocker && <BlockerChip blocker={t.blocker} />}
          </div>
          <button
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800 hover:text-slate-700"
            aria-label="Close drawer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Scrollable body */}
        <div className="flex-1 overflow-y-auto px-6 py-5 space-y-5">
          {error && (
            <div className="flex items-start justify-between gap-2 rounded-xl bg-rose-50 dark:bg-rose-950/60 border border-rose-200 dark:border-rose-800 px-3 py-2.5 text-xs text-rose-700 dark:text-rose-300">
              <div className="flex items-start gap-2">
                <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
                <span>{error}</span>
              </div>
              <button
                onClick={() => setError(null)}
                className="text-rose-400 hover:text-rose-600 shrink-0"
                aria-label="Dismiss error"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          )}

          {!detail || !t ? (
            <div className="text-sm text-slate-400 py-10 text-center">Loading ticket details...</div>
          ) : (
            <>
              <div>
                <h2 className="text-lg font-bold text-slate-900 dark:text-slate-100 leading-snug">
                  {t.title}
                </h2>
                {t.description_md && (
                  <p className="text-sm text-slate-600 dark:text-slate-300 mt-2 whitespace-pre-wrap leading-relaxed">
                    {t.description_md}
                  </p>
                )}
              </div>

              {/* Controls strip */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 rounded-xl bg-slate-50 dark:bg-slate-950/70 border border-slate-200/80 dark:border-slate-800 p-3.5">
                <div>
                  <label className="block text-[10px] font-semibold uppercase tracking-wider text-slate-500 mb-1.5">
                    Assigned Capability Tier (Strict Match)
                  </label>
                  <div className="flex items-center gap-2">
                    <TierPill
                      code={t.tier.code}
                      name={t.tier.name}
                      color={t.tier.color}
                      escalated={t.escalated}
                      initialCode={t.initial_tier_code}
                    />
                    <select
                      disabled={busy}
                      value={t.tier.code}
                      onChange={(e) => updateTicket({ tier_code: e.target.value })}
                      className="rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2 py-1 text-xs"
                    >
                      {tiers.map((tier) => (
                        <option key={tier.code} value={tier.code}>
                          {tier.code} · {tier.name}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>
                <div>
                  <label className="block text-[10px] font-semibold uppercase tracking-wider text-slate-500 mb-1.5">
                    Workflow Status (Human Override)
                  </label>
                  <select
                    disabled={busy}
                    value={t.status}
                    onChange={(e) => {
                      if (e.target.value === "blocked") setBlockModalOpen(true);
                      else updateTicket({ status: e.target.value });
                    }}
                    className="w-full rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5 text-xs font-medium"
                  >
                    {STATUS_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                </div>
                {milestones.length > 0 && (
                  <div className="sm:col-span-2 text-[10px] font-semibold uppercase tracking-wider text-slate-500">
                    <div className="flex items-center justify-between">
                      <label htmlFor="ticket-milestone">Milestone</label>
                      {t.milestone_key && (
                        <a href={milestoneHref(projectSlug, t.milestone_key)} onClick={onClose}
                          className="text-xs normal-case tracking-normal text-indigo-600 dark:text-indigo-400 hover:underline">
                          View milestone
                        </a>
                      )}
                    </div>
                    <select
                      id="ticket-milestone"
                      disabled={busy}
                      value={t.milestone_key || ""}
                      onChange={(e) => updateTicket({ milestone_ref: e.target.value || null })}
                      className="mt-1.5 w-full rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-900 dark:text-slate-100 px-2.5 py-1.5 text-xs font-medium"
                    >
                      <option value="">Unassigned</option>
                      {milestones.map((m) => <option key={m.id} value={m.key}>{m.key} · {m.title}</option>)}
                    </select>
                  </div>
                )}
              </div>

              {/* Blocker panel: why the ticket is blocked, its check schedule and check/unblock actions */}
              {t.blocker && (() => {
                const blocker = t.blocker;
                const Icon = BLOCKER_ICONS[blocker.category];
                return (
                  <div className="rounded-xl border border-rose-200 dark:border-rose-900/80 bg-rose-50/70 dark:bg-rose-950/30 p-4 space-y-3">
                    <div className="flex items-start justify-between gap-3">
                      <div className="flex items-start gap-2.5 min-w-0">
                        <Icon className="h-4 w-4 mt-0.5 shrink-0 text-rose-600 dark:text-rose-400" />
                        <div className="min-w-0">
                          <div className="text-[11px] font-semibold uppercase tracking-wider text-rose-700 dark:text-rose-300">
                            Blocked · {blocker.category_label}
                          </div>
                          <p className="mt-1 text-sm text-rose-950 dark:text-rose-50 whitespace-pre-wrap leading-relaxed">
                            {blocker.reason}
                          </p>
                        </div>
                      </div>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => setBlockModalOpen(true)}
                        className="shrink-0 rounded-lg border border-rose-200 dark:border-rose-800 bg-white dark:bg-slate-900 px-2.5 py-1 text-[11px] font-semibold text-rose-700 dark:text-rose-300 hover:bg-rose-50 dark:hover:bg-rose-950"
                      >
                        Edit
                      </button>
                    </div>
                    <dl className="grid grid-cols-2 gap-x-4 gap-y-1.5 text-[11px]">
                      <div>
                        <dt className="text-slate-500">Blocked</dt>
                        <dd className="text-slate-800 dark:text-slate-200">
                          {blocker.blocked_at ? timeAgo(blocker.blocked_at) : "—"}
                          {blocker.blocked_by ? ` by ${blocker.blocked_by}` : ""}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-slate-500">Returns to</dt>
                        <dd className="text-slate-800 dark:text-slate-200">
                          {STATUS_OPTIONS.find((o) => o.value === blocker.resume_status)?.label ||
                            (blocker.resume_status === "draft" ? "Draft" : blocker.resume_status.replace(/_/g, " "))}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-slate-500">Next check</dt>
                        <dd className={blocker.recheck_due ? "font-semibold text-rose-700 dark:text-rose-300" : "text-slate-800 dark:text-slate-200"}>
                          {blocker.recheck_due ? "Due now" : timeUntil(blocker.recheck_at)}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-slate-500">Last check</dt>
                        <dd className="text-slate-800 dark:text-slate-200">
                          {blocker.last_checked_at
                            ? `${timeAgo(blocker.last_checked_at)}${blocker.last_checked_by ? ` by ${blocker.last_checked_by}` : ""} (${blocker.check_count}×)`
                            : "Not checked yet"}
                        </dd>
                      </div>
                    </dl>
                    {blocker.last_check_note && (
                      <div className="rounded-lg bg-white/80 dark:bg-slate-950/60 border border-rose-100 dark:border-rose-900/60 px-2.5 py-1.5 text-[11px] text-slate-700 dark:text-slate-300">
                        <span className="font-semibold text-slate-500">Last check:</span> {blocker.last_check_note}
                      </div>
                    )}
                    <div className="space-y-2 pt-1">
                      <input
                        value={blockerNote}
                        onChange={(e) => setBlockerNote(e.target.value)}
                        placeholder="What did you check, or what changed?"
                        aria-label="Blocker check note"
                        className="w-full rounded-lg border border-rose-200 dark:border-rose-800 bg-white dark:bg-slate-900 px-2.5 py-1.5 text-xs focus:outline-none focus:ring-2 focus:ring-rose-500"
                      />
                      <div className="flex justify-end gap-2">
                        <button
                          type="button"
                          disabled={busy || !blockerNote.trim()}
                          onClick={() => handleBlockerCheck(true)}
                          className="rounded-lg border border-rose-200 dark:border-rose-800 bg-white dark:bg-slate-900 disabled:opacity-40 px-3 py-1.5 text-xs font-semibold text-rose-700 dark:text-rose-300"
                        >
                          Still blocked
                        </button>
                        <button
                          type="button"
                          disabled={busy || !blockerNote.trim()}
                          onClick={() => handleBlockerCheck(false)}
                          className="rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 px-3 py-1.5 text-xs font-semibold text-white"
                        >
                          Resolved · Unblock
                        </button>
                      </div>
                    </div>
                  </div>
                );
              })()}

              {/* Active Work Lock Banner OR Mark as Being Worked On */}
              {t.active_lease || t.is_being_worked_on ? (
                <div className="flex items-center justify-between gap-3 rounded-xl bg-indigo-50/80 dark:bg-indigo-950/40 border border-indigo-200 dark:border-indigo-800/70 px-4 py-3">
                  <div className="space-y-1 min-w-0">
                    <div className="flex items-center gap-2 text-[11px] font-semibold uppercase tracking-wider text-indigo-600 dark:text-indigo-400">
                      <span>
                        Being Worked On · {(t.active_lease?.stage || (t.status === "in_qa" ? "qa" : "dev")).toUpperCase()} Lock
                      </span>
                      {t.active_lease?.manual_lock && (
                        <span className="rounded bg-indigo-100 dark:bg-indigo-900/70 px-1.5 py-0.5 text-[9px] font-bold">
                          Held until released
                        </span>
                      )}
                    </div>
                    {t.active_lease && <LeaseBadge lease={t.active_lease} />}
                    <div className="text-[11px] text-slate-500 dark:text-slate-400 flex items-center gap-3 flex-wrap">
                      <span>Locked so other models won&apos;t pick this up in parallel.</span>
                      {t.active_lease?.agent_session_id && (
                        <span>
                          Session: <code className="font-mono">{t.active_lease.agent_session_id}</code>
                        </span>
                      )}
                      {t.active_lease?.harness && <span>Source: {t.active_lease.harness}</span>}
                      {t.active_lease?.branch_or_worktree && (
                        <span className="inline-flex items-center gap-1">
                          <GitBranch className="h-3 w-3" /> {t.active_lease.branch_or_worktree}
                        </span>
                      )}
                    </div>
                  </div>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={handleStopWork}
                    className="shrink-0 inline-flex items-center gap-1.5 rounded-lg border border-indigo-300 dark:border-indigo-700 bg-white dark:bg-slate-900 px-3 py-1.5 text-xs font-semibold text-indigo-700 dark:text-indigo-300 hover:bg-indigo-50 dark:hover:bg-indigo-950/60"
                  >
                    <Square className="h-3 w-3 fill-current" />
                    Stop Working
                  </button>
                </div>
              ) : (
                ["ready", "rework", "draft"].includes(t.status) && (
                  <form
                    onSubmit={handleStartWork}
                    className="rounded-xl border border-indigo-200/80 dark:border-indigo-900/70 bg-indigo-50/40 dark:bg-indigo-950/20 p-3.5 space-y-2.5"
                  >
                    <div className="flex items-center justify-between gap-2 flex-wrap">
                      <div>
                        <div className="text-xs font-bold text-slate-800 dark:text-slate-100">
                          Mark as Being Worked On
                        </div>
                        <div className="text-[11px] text-slate-500 dark:text-slate-400">
                          {t.is_blocked
                            ? "Blocked by unfinished preconditions — finish preconditions before starting work."
                            : "Locks this ticket in In Dev so no other model picks it up in parallel."}
                        </div>
                      </div>
                      <button
                        type="submit"
                        disabled={busy || t.is_blocked}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-40 px-3 py-1.5 text-xs font-semibold text-white shadow-xs shrink-0"
                      >
                        <Play className="h-3.5 w-3.5 fill-current" />
                        Start Working
                      </button>
                    </div>
                    {!t.is_blocked && (
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                        <input
                          value={workerLabelInput}
                          onChange={(e) => setWorkerLabelInput(e.target.value)}
                          placeholder="Worked on by (default: Human)"
                          className="rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5 text-xs focus:outline-none focus:ring-2 focus:ring-indigo-500"
                        />
                        <input
                          value={branchInput}
                          onChange={(e) => setBranchInput(e.target.value)}
                          placeholder="Branch / worktree (optional)"
                          className="rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5 text-xs font-mono focus:outline-none focus:ring-2 focus:ring-indigo-500"
                        />
                      </div>
                    )}
                  </form>
                )
              )}

              {/* Acceptance criteria interactive checklist */}
              <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50/50 dark:bg-slate-950/40 p-4 space-y-3">
                <div className="flex items-center justify-between gap-2 flex-wrap">
                  <div className="flex items-center gap-2">
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-600 dark:text-slate-300">
                      Acceptance Criteria
                    </h3>
                    <span
                      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-bold ${
                        t.all_acceptance_criteria_checked
                          ? "bg-emerald-100 dark:bg-emerald-950/70 text-emerald-700 dark:text-emerald-300"
                          : "bg-amber-100 dark:bg-amber-950/70 text-amber-800 dark:text-amber-300"
                      }`}
                    >
                      {t.all_acceptance_criteria_checked && <CheckCircle2 className="h-3 w-3" />}
                      {t.acceptance_criteria_checked}/{t.acceptance_criteria_total} checked
                    </span>
                  </div>
                  <span className="text-[11px] text-slate-500 dark:text-slate-400">
                    {t.all_acceptance_criteria_checked
                      ? "All criteria fulfilled"
                      : "All check marks required to finish"}
                  </span>
                </div>

                {/* Progress bar */}
                <div className="h-1.5 w-full rounded-full bg-slate-200/80 dark:bg-slate-800 overflow-hidden">
                  <div
                    className={`h-full rounded-full transition-all duration-300 ${
                      t.all_acceptance_criteria_checked ? "bg-emerald-500" : "bg-indigo-500"
                    }`}
                    style={{ width: `${criteriaPct}%` }}
                  />
                </div>

                <ul className="space-y-2">
                  {t.acceptance_criteria.map((c) => {
                    const isEditingNote = editingNoteId === c.id;
                    return (
                      <li
                        key={c.id}
                        className={`rounded-xl border px-3 py-2.5 transition-colors ${
                          c.checked
                            ? "bg-emerald-50/70 dark:bg-emerald-950/30 border-emerald-200/80 dark:border-emerald-900/70"
                            : "bg-white dark:bg-slate-900 border-slate-200/90 dark:border-slate-800"
                        }`}
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="flex items-start gap-2.5 min-w-0 flex-1">
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => toggleCriterion(c)}
                              aria-label={
                                c.checked
                                  ? `Uncheck criterion ${c.index}: ${c.text}`
                                  : `Check criterion ${c.index}: ${c.text}`
                              }
                              aria-pressed={c.checked}
                              className={`mt-0.5 h-4 w-4 rounded flex items-center justify-center shrink-0 border transition-colors ${
                                c.checked
                                  ? "bg-emerald-500 border-emerald-500 text-white"
                                  : "bg-white dark:bg-slate-950 border-slate-300 dark:border-slate-600 hover:border-indigo-500"
                              }`}
                            >
                              {c.checked && <Check className="h-3 w-3 stroke-[3]" />}
                            </button>
                            <div className="min-w-0 flex-1">
                              <div className="flex items-baseline gap-1.5">
                                <span className="font-mono text-[10px] font-bold text-slate-400">
                                  #{c.index}
                                </span>
                                <span
                                  className={`text-xs leading-relaxed ${
                                    c.checked
                                      ? "text-emerald-900 dark:text-emerald-100 line-through decoration-emerald-400/70"
                                      : "text-slate-700 dark:text-slate-200"
                                  }`}
                                >
                                  {c.text}
                                </span>
                              </div>
                              {c.evidence_note && !isEditingNote && (
                                <div className="mt-1 text-[11px] text-slate-600 dark:text-slate-400 bg-white/80 dark:bg-slate-950/60 border border-slate-200/70 dark:border-slate-800 rounded-md px-2 py-1">
                                  <span className="font-semibold text-slate-500">Proof:</span> {c.evidence_note}
                                </div>
                              )}
                              {c.checked && c.checked_by_label && (
                                <div className="mt-1 text-[10px] text-emerald-700/80 dark:text-emerald-400/80">
                                  Verified by {c.checked_by_label}
                                  {c.checked_at ? ` · ${timeAgo(c.checked_at)}` : ""}
                                </div>
                              )}
                            </div>
                          </div>

                          <div className="flex items-center gap-1 shrink-0">
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => {
                                if (isEditingNote) {
                                  setEditingNoteId(null);
                                  setNoteDraft("");
                                } else {
                                  setEditingNoteId(c.id);
                                  setNoteDraft(c.evidence_note || "");
                                }
                              }}
                              title="Add or edit verification note"
                              aria-label={`Edit note for criterion ${c.index}`}
                              className="rounded-md p-1 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800 hover:text-indigo-600"
                            >
                              <NotebookPen className="h-3.5 w-3.5" />
                            </button>
                            <button
                              type="button"
                              disabled={busy || t.acceptance_criteria.length <= 1}
                              onClick={() => handleDeleteCriterion(c.id)}
                              title={
                                t.acceptance_criteria.length <= 1
                                  ? "At least one acceptance criterion is required"
                                  : "Remove acceptance criterion"
                              }
                              aria-label={`Delete criterion ${c.index}`}
                              className="rounded-md p-1 text-slate-400 hover:bg-rose-50 dark:hover:bg-rose-950/60 hover:text-rose-600 disabled:opacity-30 disabled:pointer-events-none"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        </div>

                        {isEditingNote && (
                          <div className="mt-2 pl-6 flex items-center gap-1.5">
                            <input
                              value={noteDraft}
                              onChange={(e) => setNoteDraft(e.target.value)}
                              placeholder="How was this criterion verified? (e.g. pytest test_auth passed)"
                              className="flex-1 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2.5 py-1 text-[11px] focus:outline-none focus:ring-2 focus:ring-indigo-500"
                            />
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => saveCriterionNote(c.id)}
                              className="rounded-lg bg-indigo-600 hover:bg-indigo-500 px-2.5 py-1 text-[11px] font-semibold text-white"
                            >
                              Save
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                setEditingNoteId(null);
                                setNoteDraft("");
                              }}
                              className="rounded-lg px-2 py-1 text-[11px] text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800"
                            >
                              Cancel
                            </button>
                          </div>
                        )}
                      </li>
                    );
                  })}
                </ul>

                {/* Add new acceptance criterion */}
                <form onSubmit={handleAddCriterion} className="flex items-center gap-2 pt-1">
                  <input
                    value={newCriterionText}
                    onChange={(e) => setNewCriterionText(e.target.value)}
                    placeholder="Add acceptance criterion..."
                    className="flex-1 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-1.5 text-xs focus:outline-none focus:ring-2 focus:ring-indigo-500"
                  />
                  <button
                    type="submit"
                    disabled={busy || !newCriterionText.trim()}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 hover:border-indigo-400 disabled:opacity-40 px-2.5 py-1.5 text-xs font-semibold text-slate-700 dark:text-slate-200"
                  >
                    <Plus className="h-3.5 w-3.5" /> Add
                  </button>
                </form>
              </div>

              {/* Preconditions & Downstream Dependencies */}
              <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50/40 dark:bg-slate-950/30 p-4 space-y-3">
                <div className="flex items-center justify-between gap-2 flex-wrap">
                  <div className="flex items-center gap-1.5">
                    <Lock className="h-3.5 w-3.5 text-amber-500" />
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-600 dark:text-slate-300">
                      Preconditions
                    </h3>
                    {t.preconditions.length > 0 && (
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                          t.unmet_preconditions_count > 0
                            ? "bg-amber-100 dark:bg-amber-950/70 text-amber-800 dark:text-amber-300"
                            : "bg-emerald-100 dark:bg-emerald-950/70 text-emerald-700 dark:text-emerald-300"
                        }`}
                      >
                        {t.unmet_preconditions_count > 0
                          ? `Waiting on ${t.unmet_preconditions_count}`
                          : "All satisfied"}
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="text-[11px] text-slate-500 dark:text-slate-400">
                      Must finish before Dev starts
                    </span>
                    {onViewInGraph && (
                      <button
                        type="button"
                        onClick={() => onViewInGraph(ticketKey)}
                        className="inline-flex items-center gap-1 rounded-md border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 hover:border-indigo-400 px-2 py-0.5 text-[10px] font-semibold text-indigo-600 dark:text-indigo-400"
                      >
                        <GitBranch className="h-3 w-3" />
                        View in Graph
                      </button>
                    )}
                  </div>
                </div>

                {t.preconditions.length === 0 && subplanBlockers.length === 0 ? (
                  <p className="text-xs text-slate-400">
                    No preconditions set — development can start as soon as this ticket is ready.
                  </p>
                ) : (
                  <div className="space-y-1.5">
                    {t.preconditions.map((pre) => (
                      <div
                        key={pre.id}
                        className={`flex items-center justify-between gap-2 rounded-lg border px-2.5 py-2 text-xs ${
                          pre.satisfied
                            ? "bg-emerald-50/60 dark:bg-emerald-950/30 border-emerald-200/80 dark:border-emerald-900"
                            : "bg-amber-50/70 dark:bg-amber-950/30 border-amber-200/80 dark:border-amber-900"
                        }`}
                      >
                        <button
                          type="button"
                          onClick={() => onSelectTicket(pre.key)}
                          className="flex items-center gap-2 min-w-0 text-left hover:underline"
                        >
                          {pre.satisfied ? (
                            <CheckCircle2 className="h-3.5 w-3.5 text-emerald-500 shrink-0" />
                          ) : (
                            <Lock className="h-3.5 w-3.5 text-amber-600 dark:text-amber-400 shrink-0" />
                          )}
                          <span className="font-mono font-bold text-slate-700 dark:text-slate-200 shrink-0">
                            {pre.key}
                          </span>
                          <span className="truncate text-slate-700 dark:text-slate-300">{pre.title}</span>
                        </button>
                        <div className="flex items-center gap-2 shrink-0">
                          <span
                            className={`text-[10px] font-mono uppercase font-semibold px-1.5 py-0.5 rounded ${
                              pre.satisfied
                                ? "bg-emerald-100 dark:bg-emerald-900/60 text-emerald-700 dark:text-emerald-300"
                                : "bg-amber-100 dark:bg-amber-900/60 text-amber-800 dark:text-amber-300"
                            }`}
                          >
                            {pre.status.replace(/_/g, " ")}
                          </span>
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => handleRemovePrecondition(pre.key)}
                            aria-label={`Remove precondition ${pre.key}`}
                            className="rounded p-0.5 text-slate-400 hover:bg-rose-100 dark:hover:bg-rose-950 hover:text-rose-600"
                          >
                            <X className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </div>
                    ))}
                    {subplanBlockers.map((sb) => (
                      <div
                        key={sb.id}
                        className="flex items-center justify-between gap-2 rounded-lg border border-amber-200/80 dark:border-amber-900 bg-amber-50/50 dark:bg-amber-950/20 px-2.5 py-2 text-xs"
                      >
                        <div className="flex items-center gap-2 min-w-0">
                          <Lock className="h-3.5 w-3.5 text-amber-600 shrink-0" />
                          <span className="font-mono font-bold text-amber-700 dark:text-amber-300 shrink-0">
                            {sb.key}
                          </span>
                          <span className="truncate text-slate-700 dark:text-slate-300">
                            Subplan: {sb.title}
                          </span>
                        </div>
                        <span className="text-[10px] font-mono uppercase text-amber-700 dark:text-amber-300 shrink-0">
                          {sb.status.replace(/_/g, " ")}
                        </span>
                      </div>
                    ))}
                  </div>
                )}

                {/* Add precondition picker */}
                {availablePreconditions.length > 0 && (
                  <div className="flex items-center gap-2 pt-1">
                    <select
                      disabled={busy}
                      value={selectedPrecondition}
                      onChange={(e) => setSelectedPrecondition(e.target.value)}
                      aria-label="Select precondition ticket"
                      className="flex-1 min-w-0 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5 text-xs"
                    >
                      <option value="">Add precondition ticket...</option>
                      {availablePreconditions.map((cand) => (
                        <option key={cand.id} value={cand.key}>
                          {cand.key} · {cand.title} ({cand.status.replace(/_/g, " ")})
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      disabled={busy || !selectedPrecondition}
                      onClick={handleAddPrecondition}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 hover:border-amber-400 disabled:opacity-40 px-2.5 py-1.5 text-xs font-semibold text-slate-700 dark:text-slate-200 shrink-0"
                    >
                      <Plus className="h-3.5 w-3.5" /> Add
                    </button>
                  </div>
                )}

                {/* Downstream tickets unlocked by this ticket */}
                {detail.blocking_tickets.length > 0 && (
                  <div className="pt-2 border-t border-slate-200/70 dark:border-slate-800">
                    <div className="flex items-center gap-1.5 text-[11px] font-semibold text-slate-500 mb-1.5">
                      <Link2 className="h-3.5 w-3.5" /> Required Before (Unblocks)
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {detail.blocking_tickets.map((b) => (
                        <button
                          key={b.id}
                          type="button"
                          onClick={() => onSelectTicket(b.key)}
                          className="inline-flex items-center gap-1 text-[11px] font-mono bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 hover:border-indigo-400 text-slate-700 dark:text-slate-300 px-2 py-0.5 rounded-md transition-colors"
                        >
                          <span className="font-bold">{b.key}</span>
                          <span className="text-slate-400 truncate max-w-[280px]">{b.title}</span>
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </div>

              {/* File Hints */}
              {t.file_hints.length > 0 && (
                <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-3">
                  <div className="flex items-center gap-1.5 text-[11px] font-semibold text-slate-500 mb-2">
                    <FileCode2 className="h-3.5 w-3.5" /> File Hints
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {t.file_hints.map((f, idx) => (
                      <code
                        key={idx}
                        className="text-[11px] bg-slate-100 dark:bg-slate-800 px-2 py-0.5 rounded-md text-slate-700 dark:text-slate-300"
                      >
                        {f}
                      </code>
                    ))}
                  </div>
                </div>
              )}

              {/* Tabs: Handoffs / Comments / Timeline */}
              <div>
                <div className="flex items-center gap-1 border-b border-slate-200 dark:border-slate-800 mb-4">
                  {(
                    [
                      { id: "handoffs", label: `Handoffs (${handoffEvents.length})`, icon: ShieldAlert },
                      { id: "comments", label: `Comments (${detail.comments.length})`, icon: MessageSquare },
                      { id: "timeline", label: `Audit Log (${detail.events.length})`, icon: History },
                    ] as const
                  ).map((item) => (
                    <button
                      key={item.id}
                      onClick={() => setTab(item.id)}
                      className={`inline-flex items-center gap-1.5 px-3 py-2 text-xs font-semibold border-b-2 transition-colors ${
                        tab === item.id
                          ? "border-indigo-600 text-indigo-600 dark:text-indigo-400"
                          : "border-transparent text-slate-500 hover:text-slate-700 dark:hover:text-slate-300"
                      }`}
                    >
                      <item.icon className="h-3.5 w-3.5" />
                      {item.label}
                    </button>
                  ))}
                </div>

                {tab === "handoffs" && (
                  <div className="space-y-3">
                    {handoffEvents.length === 0 ? (
                      <p className="text-xs text-slate-400 py-4 text-center">
                        No Dev, QA, or Alignment reports submitted yet.
                      </p>
                    ) : (
                      handoffEvents.map((ev) => (
                        <div
                          key={ev.id}
                          className="rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-950/60 p-3.5 space-y-2"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-xs font-bold uppercase tracking-wide text-slate-700 dark:text-slate-200">
                              {ev.event_type.replace(/_/g, " ")}
                            </span>
                            <span className="text-[11px] text-slate-400">
                              {ev.actor_label} · {timeAgo(ev.created_at)}
                            </span>
                          </div>
                          {typeof ev.payload.summary === "string" && (
                            <p className="text-xs text-slate-700 dark:text-slate-300">{ev.payload.summary}</p>
                          )}
                          {typeof ev.payload.verification_summary === "string" && (
                            <p className="text-xs text-slate-700 dark:text-slate-300">
                              {ev.payload.verification_summary}
                            </p>
                          )}
                          {typeof ev.payload.failure_reason === "string" && (
                            <div className="rounded-lg bg-rose-50 dark:bg-rose-950/60 border border-rose-200/70 dark:border-rose-900 p-2.5 text-xs text-rose-800 dark:text-rose-200 space-y-1">
                              <div><strong>Failure:</strong> {ev.payload.failure_reason}</div>
                              {typeof ev.payload.repro_steps === "string" && (
                                <div><strong>Repro:</strong> {ev.payload.repro_steps}</div>
                              )}
                            </div>
                          )}
                          {Array.isArray(ev.payload.tests_run) && ev.payload.tests_run.length > 0 && (
                            <div className="space-y-1">
                              <div className="text-[10px] font-semibold uppercase text-slate-500">Tests Run</div>
                              {(ev.payload.tests_run as string[]).map((cmd, idx) => (
                                <code
                                  key={idx}
                                  className="block text-[11px] bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded px-2 py-1 text-emerald-700 dark:text-emerald-400"
                                >
                                  ✓ {cmd}
                                </code>
                              ))}
                            </div>
                          )}
                          {Array.isArray(ev.payload.checks_run) && ev.payload.checks_run.length > 0 && (
                            <div className="space-y-1">
                              <div className="text-[10px] font-semibold uppercase text-slate-500">QA Checks</div>
                              {(ev.payload.checks_run as string[]).map((cmd, idx) => (
                                <code
                                  key={idx}
                                  className="block text-[11px] bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded px-2 py-1 text-indigo-700 dark:text-indigo-300"
                                >
                                  ✓ {cmd}
                                </code>
                              ))}
                            </div>
                          )}
                          {typeof ev.payload.reason === "string" && (
                            <p className="text-xs text-amber-700 dark:text-amber-300">{ev.payload.reason}</p>
                          )}
                          {typeof ev.payload.note === "string" && (
                            <p className="text-xs text-slate-700 dark:text-slate-300">
                              <strong>Note:</strong> {ev.payload.note}
                            </p>
                          )}
                        </div>
                      ))
                    )}
                  </div>
                )}

                {tab === "comments" && (
                  <div className="space-y-3">
                    {detail.comments.length === 0 ? (
                      <p className="text-xs text-slate-400 py-3 text-center">
                        No comments yet. Leave guidance here and the next agent will read it on claim.
                      </p>
                    ) : (
                      detail.comments.map((c) => (
                        <div
                          key={c.id}
                          className={`rounded-xl p-3 text-xs border ${
                            c.author_type === "human"
                              ? "bg-indigo-50/60 dark:bg-indigo-950/30 border-indigo-200/70 dark:border-indigo-900"
                              : "bg-slate-50 dark:bg-slate-950/70 border-slate-200 dark:border-slate-800"
                          }`}
                        >
                          <div className="flex items-center justify-between mb-1">
                            <span className="font-semibold text-slate-800 dark:text-slate-200">
                              {c.author_label}
                            </span>
                            <span className="text-[11px] text-slate-400">{timeAgo(c.created_at)}</span>
                          </div>
                          <p className="whitespace-pre-wrap text-slate-700 dark:text-slate-300">{c.body_md}</p>
                        </div>
                      ))
                    )}
                    <form onSubmit={submitComment} className="flex gap-2 pt-2">
                      <input
                        value={commentText}
                        onChange={(e) => setCommentText(e.target.value)}
                        placeholder="Add human note or unblock instruction for the next agent..."
                        className="flex-1 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-3 py-2 text-xs focus:outline-none focus:ring-2 focus:ring-indigo-500"
                      />
                      <button
                        type="submit"
                        disabled={busy || !commentText.trim()}
                        className="inline-flex items-center gap-1 rounded-xl bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 px-3.5 py-2 text-xs font-semibold text-white"
                      >
                        <Send className="h-3.5 w-3.5" />
                        Send
                      </button>
                    </form>
                  </div>
                )}

                {tab === "timeline" && (
                  <div className="space-y-2">
                    {detail.events.map((ev) => (
                      <div
                        key={ev.id}
                        className="flex items-start justify-between gap-3 rounded-lg border border-slate-100 dark:border-slate-800/80 px-3 py-2 text-xs"
                      >
                        <div>
                          <span className="font-semibold text-slate-800 dark:text-slate-200">
                            {ev.event_type.replace(/_/g, " ")}
                          </span>
                          <span className="text-slate-500"> · {ev.actor_label}</span>
                          {typeof ev.model_snapshot.identity_source === "string" && (
                            <span className="ml-1.5 text-[10px] font-mono text-slate-400">
                              ({ev.model_snapshot.identity_source})
                            </span>
                          )}
                        </div>
                        <span className="text-[11px] text-slate-400 shrink-0">{timeAgo(ev.created_at)}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </>
          )}
        </div>
      </div>
      {blockModalOpen && t && (
        <div onClick={(e) => e.stopPropagation()}>
          <BlockTicketModal
            projectSlug={projectSlug}
            ticket={t}
            onClose={() => setBlockModalOpen(false)}
            onBlocked={async () => {
              await load();
              onUpdated();
            }}
          />
        </div>
      )}
    </div>
  );
}
