import { useMemo, useState } from "react";
import { Lock, X } from "lucide-react";
import { api } from "../api";
import { BLOCKER_CATEGORIES } from "../types";
import type { BlockerCategory, CapabilityTier, Milestone, Plan, Project, Ticket } from "../types";

export function ModalFrame({
  title,
  subtitle,
  onClose,
  children,
}: {
  title: string;
  subtitle?: string;
  onClose: () => void;
  children: React.ReactNode;
}) {
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/50 backdrop-blur-[2px] p-4"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-label={title}
        aria-modal="true"
        className="w-full max-w-lg max-h-full rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-2xl overflow-y-auto"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between px-6 pt-5 pb-4 border-b border-slate-100 dark:border-slate-800">
          <div>
            <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">{title}</h2>
            {subtitle && <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">{subtitle}</p>}
          </div>
          <button
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800 hover:text-slate-600"
            aria-label="Close modal"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="p-6">{children}</div>
      </div>
    </div>
  );
}

export function NewProjectModal({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: (project: Project) => void;
}) {
  const [name, setName] = useState("");
  const [repoPath, setRepoPath] = useState("");
  const [description, setDescription] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setSaving(true);
    try {
      const proj = await api.createProject({ name, repo_path: repoPath, description });
      onCreated(proj);
      onClose();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <ModalFrame
      title="Register Local Project"
      subtitle="Bind a local repository path to its own Trello-style agent board."
      onClose={onClose}
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {error && (
          <div className="rounded-lg bg-rose-50 dark:bg-rose-950/60 border border-rose-200 dark:border-rose-800 px-3 py-2 text-xs text-rose-700 dark:text-rose-300">
            {error}
          </div>
        )}
        <div>
          <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
            Project Name
          </label>
          <input
            required
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="e.g. Acme Web App"
            className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
          />
        </div>
        <div>
          <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
            Local Repository Path
          </label>
          <input
            required
            value={repoPath}
            onChange={(e) => setRepoPath(e.target.value)}
            placeholder="e.g. C:\Users\big10\projects\acme-web"
            className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-3 py-2 text-sm font-mono focus:outline-none focus:ring-2 focus:ring-indigo-500"
          />
          <p className="text-[11px] text-slate-500 mt-1">
            External agents running inside this folder (or any subfolder) resolve to this board automatically.
          </p>
        </div>
        <div>
          <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
            Short Description (optional)
          </label>
          <input
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="What does this repo build?"
            className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
          />
        </div>
        <div className="flex justify-end gap-2 pt-2">
          <button
            type="button"
            onClick={onClose}
            className="rounded-xl px-4 py-2 text-xs font-medium text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={saving}
            className="rounded-xl bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 px-4 py-2 text-xs font-semibold text-white shadow-sm"
          >
            {saving ? "Creating..." : "Create Board"}
          </button>
        </div>
      </form>
    </ModalFrame>
  );
}

export function NewPlanModal({
  projectSlug,
  milestones,
  onClose,
  onCreated,
}: {
  projectSlug: string;
  milestones: Milestone[];
  onClose: () => void;
  onCreated: () => void;
}) {
  const [title, setTitle] = useState("");
  const [rawRequest, setRawRequest] = useState("");
  const [milestoneKey, setMilestoneKey] = useState("");
  const [pausePlan, setPausePlan] = useState(false);
  const [pauseFinal, setPauseFinal] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setSaving(true);
    try {
      await api.createPlan(projectSlug, {
        title,
        raw_request: rawRequest,
        milestone_ref: milestoneKey || undefined,
        gate_overrides: {
          require_plan_approval: pausePlan ? true : null,
          require_final_approval: pauseFinal ? true : null,
        },
      });
      onCreated();
      onClose();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <ModalFrame
      title="New Plan / Idea"
      subtitle="Drop a goal into the Planning queue for a top-tier agent to slice into Subplans & Dev Tickets."
      onClose={onClose}
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {error && (
          <div className="rounded-lg bg-rose-50 dark:bg-rose-950/60 border border-rose-200 dark:border-rose-800 px-3 py-2 text-xs text-rose-700 dark:text-rose-300">
            {error}
          </div>
        )}
        <div>
          <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
            Goal Title
          </label>
          <input
            required
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="e.g. Add Dark Mode & Theme Persistence"
            className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
          />
        </div>
        <div>
          <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
            Context, Constraints & Goals
          </label>
          <textarea
            rows={4}
            value={rawRequest}
            onChange={(e) => setRawRequest(e.target.value)}
            placeholder="Describe what you want built, any constraints, non-goals, or references..."
            className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
          />
        </div>
        {milestones.length > 0 && (
          <label className="block text-xs font-semibold">
            Milestone
            <select className="mt-1 w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-sm font-normal dark:border-slate-700 dark:bg-slate-950"
              value={milestoneKey} onChange={(e) => setMilestoneKey(e.target.value)}>
              <option value="">Unassigned</option>
              {milestones.map((m) => (
                <option key={m.id} value={m.key} disabled={!!m.plan_id}>
                  {m.key} · {m.title}{m.plan_key ? ` (linked to ${m.plan_key})` : ""}
                </option>
              ))}
            </select>
            {milestoneKey && <span className="mt-1 block font-normal text-slate-500">New tickets will default to this milestone.</span>}
          </label>
        )}
        <div className="rounded-xl bg-slate-50 dark:bg-slate-950/80 border border-slate-200/80 dark:border-slate-800 p-3 space-y-2">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
            Optional Human Review Gates (Autonomous by Default)
          </div>
          <label className="flex items-center gap-2 text-xs text-slate-700 dark:text-slate-300 cursor-pointer">
            <input
              type="checkbox"
              checked={pausePlan}
              onChange={(e) => setPausePlan(e.target.checked)}
              className="rounded border-slate-300 text-indigo-600"
            />
            Pause after Planning to review Subplans &amp; Tickets before Dev starts
          </label>
          <label className="flex items-center gap-2 text-xs text-slate-700 dark:text-slate-300 cursor-pointer">
            <input
              type="checkbox"
              checked={pauseFinal}
              onChange={(e) => setPauseFinal(e.target.checked)}
              className="rounded border-slate-300 text-indigo-600"
            />
            Pause for final Human Sign-Off after Plan Alignment passes
          </label>
        </div>
        <div className="flex justify-end gap-2 pt-2">
          <button
            type="button"
            onClick={onClose}
            className="rounded-xl px-4 py-2 text-xs font-medium text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={saving}
            className="rounded-xl bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 px-4 py-2 text-xs font-semibold text-white shadow-sm"
          >
            {saving ? "Adding..." : "Add to Planning Queue"}
          </button>
        </div>
      </form>
    </ModalFrame>
  );
}

export function NewTicketModal({
  projectSlug,
  plan,
  milestones,
  initialMilestoneKey,
  tiers,
  allTickets,
  onClose,
  onCreated,
}: {
  projectSlug: string;
  plan: Plan;
  milestones: Milestone[];
  initialMilestoneKey?: string;
  tiers: CapabilityTier[];
  allTickets: Ticket[];
  onClose: () => void;
  onCreated: () => void;
}) {
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [criteriaText, setCriteriaText] = useState("");
  const [tierCode, setTierCode] = useState("T2");
  const [subplanKey, setSubplanKey] = useState(plan.subplans[0]?.key || "");
  const [milestoneKey, setMilestoneKey] = useState(initialMilestoneKey ?? plan.milestone_key ?? "");
  const [selectedPreconditions, setSelectedPreconditions] = useState<string[]>([]);
  const [preSearch, setPreSearch] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const parsedCriteria = useMemo(
    () =>
      criteriaText
        .split("\n")
        .map((s) => s.trim())
        .filter(Boolean),
    [criteriaText]
  );

  const candidateTickets = useMemo(() => {
    const q = preSearch.trim().toLowerCase();
    return [...allTickets]
      .sort((a, b) => {
        const aSame = a.plan_id === plan.id ? 0 : 1;
        const bSame = b.plan_id === plan.id ? 0 : 1;
        if (aSame !== bSame) return aSame - bSame;
        return a.key.localeCompare(b.key, undefined, { numeric: true });
      })
      .filter((t) => {
        if (!q) return true;
        return `${t.key} ${t.title} ${t.plan_key || ""}`.toLowerCase().includes(q);
      });
  }, [allTickets, plan.id, preSearch]);

  function togglePrecondition(key: string) {
    setSelectedPreconditions((prev) =>
      prev.includes(key) ? prev.filter((k) => k !== key) : [...prev, key]
    );
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    if (parsedCriteria.length === 0) {
      setError("Add at least one acceptance criterion (one per line).");
      return;
    }
    setSaving(true);
    try {
      await api.createTicket(projectSlug, {
        plan_ref: plan.key,
        subplan_ref: subplanKey || null,
        draft: {
          milestone_ref: milestoneKey || null,
          title,
          description_md: description,
          acceptance_criteria: parsedCriteria,
          precondition_refs: selectedPreconditions,
          tier_code: tierCode,
          kind: "feature",
        },
      });
      onCreated();
      onClose();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <ModalFrame
      title={`Add Ticket to ${plan.key}`}
      subtitle={plan.title}
      onClose={onClose}
    >
      <form onSubmit={handleSubmit} className="space-y-3.5 max-h-[78vh] overflow-y-auto pr-0.5">
        {error && (
          <div className="rounded-lg bg-rose-50 dark:bg-rose-950/60 border border-rose-200 dark:border-rose-800 px-3 py-2 text-xs text-rose-700 dark:text-rose-300">
            {error}
          </div>
        )}
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
              Capability Tier
            </label>
            <select
              value={tierCode}
              onChange={(e) => setTierCode(e.target.value)}
              className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-3 py-2 text-xs"
            >
              {tiers.map((t) => (
                <option key={t.code} value={t.code}>
                  {t.code} · {t.name}
                </option>
              ))}
            </select>
          </div>
          {plan.subplans.length > 0 && (
            <div>
              <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
                Subplan
              </label>
              <select
                value={subplanKey}
                onChange={(e) => setSubplanKey(e.target.value)}
                className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-3 py-2 text-xs"
              >
                {plan.subplans.map((sp) => (
                  <option key={sp.key} value={sp.key}>
                    {sp.key} · {sp.title}
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>
        {milestones.length > 0 && (
          <label className="block text-xs font-semibold">
            Milestone
            <select
              value={milestoneKey}
              onChange={(e) => setMilestoneKey(e.target.value)}
              className="mt-1 w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-3 py-2 font-normal"
            >
              <option value="">Unassigned</option>
              {milestones.map((m) => <option key={m.id} value={m.key}>{m.key} · {m.title}</option>)}
            </select>
          </label>
        )}
        <div>
          <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
            Ticket Title
          </label>
          <input
            required
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Concise atomic deliverable"
            className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-3 py-2 text-sm"
          />
        </div>
        <div>
          <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
            Description
          </label>
          <textarea
            rows={2}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="Technical context & boundaries"
            className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-3 py-2 text-xs"
          />
        </div>
        <div>
          <div className="flex items-center justify-between mb-1">
            <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300">
              Acceptance Criteria (one per line)
            </label>
            <span className="text-[11px] font-mono text-slate-400">
              {parsedCriteria.length} {parsedCriteria.length === 1 ? "criterion" : "criteria"}
            </span>
          </div>
          <textarea
            required
            rows={3}
            value={criteriaText}
            onChange={(e) => setCriteriaText(e.target.value)}
            placeholder={"Unit test covers empty input\nEndpoint returns 200 JSON"}
            className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-3 py-2 text-xs"
          />
          <p className="text-[11px] text-slate-500 mt-1">
            The builder must verify and check off every acceptance criterion before the ticket can finish.
          </p>
        </div>

        {/* Preconditions selector */}
        {allTickets.length > 0 && (
          <div>
            <div className="flex items-center justify-between mb-1">
              <label className="inline-flex items-center gap-1 text-xs font-semibold text-slate-700 dark:text-slate-300">
                <Lock className="h-3.5 w-3.5 text-amber-500" />
                Preconditions (must finish before Dev starts)
              </label>
              {selectedPreconditions.length > 0 && (
                <span className="text-[11px] font-mono text-amber-600 dark:text-amber-400">
                  {selectedPreconditions.length} selected
                </span>
              )}
            </div>
            {selectedPreconditions.length > 0 && (
              <div className="flex flex-wrap gap-1.5 mb-2">
                {selectedPreconditions.map((k) => (
                  <span
                    key={k}
                    className="inline-flex items-center gap-1 rounded-md bg-amber-50 dark:bg-amber-950/60 border border-amber-200 dark:border-amber-800 px-2 py-0.5 text-[11px] font-mono font-semibold text-amber-700 dark:text-amber-300"
                  >
                    {k}
                    <button
                      type="button"
                      onClick={() => togglePrecondition(k)}
                      className="hover:text-rose-600"
                      aria-label={`Remove precondition ${k}`}
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </span>
                ))}
              </div>
            )}
            {allTickets.length > 5 && (
              <input
                value={preSearch}
                onChange={(e) => setPreSearch(e.target.value)}
                placeholder="Filter existing tickets..."
                className="w-full mb-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-2.5 py-1.5 text-xs"
              />
            )}
            <div className="max-h-32 overflow-y-auto rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50/70 dark:bg-slate-950/70 divide-y divide-slate-200/70 dark:divide-slate-800">
              {candidateTickets.length === 0 ? (
                <div className="px-3 py-2 text-[11px] text-slate-400">No matching tickets</div>
              ) : (
                candidateTickets.map((cand) => {
                  const checked = selectedPreconditions.includes(cand.key);
                  return (
                    <label
                      key={cand.id}
                      className="flex items-center justify-between gap-2 px-3 py-1.5 text-xs cursor-pointer hover:bg-white dark:hover:bg-slate-900"
                    >
                      <span className="flex items-center gap-2 min-w-0">
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => togglePrecondition(cand.key)}
                          className="rounded border-slate-300 text-amber-600 focus:ring-amber-500"
                        />
                        <span className="font-mono text-[11px] font-bold text-slate-600 dark:text-slate-300 shrink-0">
                          {cand.key}
                        </span>
                        <span className="truncate text-slate-700 dark:text-slate-300">{cand.title}</span>
                      </span>
                      <span className="text-[10px] font-mono uppercase text-slate-400 shrink-0">
                        {cand.plan_id !== plan.id && cand.plan_key ? `${cand.plan_key} · ` : ""}
                        {cand.status.replace(/_/g, " ")}
                      </span>
                    </label>
                  );
                })
              )}
            </div>
          </div>
        )}

        <div className="flex justify-end gap-2 pt-2">
          <button
            type="button"
            onClick={onClose}
            className="rounded-xl px-4 py-2 text-xs font-medium text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={saving}
            className="rounded-xl bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 px-4 py-2 text-xs font-semibold text-white"
          >
            {saving ? "Creating..." : "Create Ticket"}
          </button>
        </div>
      </form>
    </ModalFrame>
  );
}

/** Ask why a ticket is blocked before moving it to the Blocked column (or editing its blocker). */
export function BlockTicketModal({
  projectSlug,
  ticket,
  onClose,
  onBlocked,
}: {
  projectSlug: string;
  ticket: Ticket;
  onClose: () => void;
  onBlocked: () => void;
}) {
  const editing = ticket.status === "blocked" && ticket.blocker !== null;
  const [category, setCategory] = useState<BlockerCategory>(ticket.blocker?.category || "human_input");
  const [reason, setReason] = useState(ticket.blocker?.reason || "");
  const [recheck, setRecheck] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setSaving(true);
    try {
      const minutes = Number.parseInt(recheck, 10);
      await api.blockTicket(projectSlug, ticket.key, {
        category,
        reason: reason.trim(),
        ...(Number.isFinite(minutes) && minutes > 0 ? { recheck_after_minutes: minutes } : {}),
      });
      onBlocked();
      onClose();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <ModalFrame
      title={editing ? `Edit blocker · ${ticket.key}` : `Block ${ticket.key}`}
      subtitle={
        editing
          ? "Update why this ticket is blocked. Agents and dispatchers recheck the reason on schedule."
          : "Blocked tickets leave the work queues until the reason is resolved. Any active lock is released."
      }
      onClose={onClose}
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {error && (
          <div className="rounded-lg bg-rose-50 dark:bg-rose-950/60 border border-rose-200 dark:border-rose-800 px-3 py-2 text-xs text-rose-700 dark:text-rose-300">
            {error}
          </div>
        )}
        <div className="text-sm font-semibold text-slate-800 dark:text-slate-100">{ticket.title}</div>
        <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300">
          Category
          <select
            value={category}
            onChange={(e) => setCategory(e.target.value as BlockerCategory)}
            className="mt-1 w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-3 py-2 text-sm font-normal"
          >
            {BLOCKER_CATEGORIES.map((c) => (
              <option key={c.value} value={c.value}>
                {c.label}
              </option>
            ))}
          </select>
        </label>
        <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300">
          Reason
          <textarea
            required
            autoFocus
            rows={3}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            placeholder="e.g. The image generation budget is exhausted until the monthly reset."
            className="mt-1 w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-3 py-2 text-sm font-normal focus:outline-none focus:ring-2 focus:ring-rose-500"
          />
          <span className="block mt-1 text-[11px] font-normal text-slate-500">
            Say what prevents progress and what must change before work can resume.
          </span>
        </label>
        <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300">
          Check again after (minutes, optional)
          <input
            type="number"
            min={1}
            value={recheck}
            onChange={(e) => setRecheck(e.target.value)}
            placeholder="Project default"
            className="mt-1 block w-40 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-3 py-2 text-sm font-normal"
          />
        </label>
        <div className="flex justify-end gap-2 pt-2">
          <button
            type="button"
            onClick={onClose}
            className="rounded-xl px-4 py-2 text-xs font-medium text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={saving || !reason.trim()}
            className="rounded-xl bg-rose-600 hover:bg-rose-500 disabled:opacity-50 px-4 py-2 text-xs font-semibold text-white shadow-sm"
          >
            {saving ? "Saving..." : editing ? "Save Blocker" : "Block Ticket"}
          </button>
        </div>
      </form>
    </ModalFrame>
  );
}
