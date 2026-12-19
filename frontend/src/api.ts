import type {
  AcceptanceCriterionItem,
  BlockerCategory,
  BoardData,
  CapabilityTier,
  HarnessSnippet,
  Milestone,
  ModelMapping,
  Plan,
  Playbook,
  Project,
  ProjectPlan,
  Ticket,
  TicketDetail,
  UnmappedSighting,
} from "./types";

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
    ...init,
  });
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    try {
      const err = await res.json();
      msg = err.message || (Array.isArray(err.detail) ? err.detail.map((e: { msg: string }) => e.msg).join(". ") : err.detail) || msg;
    } catch {
      // ignore json parse failure
    }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

type MilestoneDraft = Pick<Milestone, "title" | "description_md" | "target_date"> & {
  plan_ref?: string | null;
  sort_order?: number;
  ticket_refs?: string[];
};

export const api = {
  listProjects: () => req<Project[]>("/api/projects"),
  createProject: (body: { name: string; repo_path: string; description?: string }) =>
    req<Project>("/api/projects", { method: "POST", body: JSON.stringify(body) }),
  updateProject: (slug: string, body: Record<string, unknown>) =>
    req<Project>(`/api/projects/${encodeURIComponent(slug)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),

  getBoard: (slug: string) => req<BoardData>(`/api/projects/${encodeURIComponent(slug)}/board`),

  putProjectPlan: (slug: string, body: Pick<ProjectPlan, "title" | "overview_md" | "goals">) =>
    req<ProjectPlan>(`/api/projects/${encodeURIComponent(slug)}/project-plan`, {
      method: "PUT", body: JSON.stringify(body),
    }),

  saveMilestone: (slug: string, key: string | undefined, body: MilestoneDraft) =>
    req<Milestone>(`/api/projects/${encodeURIComponent(slug)}/milestones${key ? "/" + encodeURIComponent(key) : ""}`, {
      method: key ? "PATCH" : "POST", body: JSON.stringify(body),
    }),

  deleteMilestone: (slug: string, key: string) =>
    req<{ deleted: boolean }>(`/api/projects/${encodeURIComponent(slug)}/milestones/${encodeURIComponent(key)}`, {
      method: "DELETE",
    }),

  createPlan: (
    slug: string,
    body: {
      title: string;
      raw_request: string;
      milestone_ref?: string;
      gate_overrides?: {
        require_plan_approval?: boolean | null;
        require_final_approval?: boolean | null;
        align_subplans?: boolean | null;
      };
    }
  ) =>
    req<Plan>(`/api/projects/${encodeURIComponent(slug)}/plans`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  approvePlan: (slug: string, planKey: string) =>
    req<Plan>(`/api/projects/${encodeURIComponent(slug)}/plans/${encodeURIComponent(planKey)}/approve`, {
      method: "POST",
    }),

  updatePlanGates: (
    slug: string,
    planKey: string,
    body: {
      require_plan_approval?: boolean | null;
      require_final_approval?: boolean | null;
      align_subplans?: boolean | null;
    }
  ) =>
    req<Plan>(`/api/projects/${encodeURIComponent(slug)}/plans/${encodeURIComponent(planKey)}/gates`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),

  createTicket: (
    slug: string,
    body: {
      plan_ref: string;
      subplan_ref?: string | null;
      draft: {
        milestone_ref?: string | null;
        title: string;
        description_md: string;
        acceptance_criteria: string[];
        precondition_refs?: string[];
        file_hints?: string[];
        tier_code: string;
        kind?: string;
      };
    }
  ) =>
    req<Ticket>(`/api/projects/${encodeURIComponent(slug)}/tickets`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  getTicketDetail: (slug: string, ticketKey: string) =>
    req<TicketDetail>(
      `/api/projects/${encodeURIComponent(slug)}/tickets/${encodeURIComponent(ticketKey)}`
    ),

  updateTicket: (
    slug: string,
    ticketKey: string,
    body: {
      milestone_ref?: string | null;
      status?: string;
      tier_code?: string;
      title?: string;
      description_md?: string;
      acceptance_criteria?: string[];
      precondition_refs?: string[];
      blocked_reason?: string;
      blocked_category?: BlockerCategory;
    }
  ) =>
    req<Ticket>(
      `/api/projects/${encodeURIComponent(slug)}/tickets/${encodeURIComponent(ticketKey)}`,
      { method: "PATCH", body: JSON.stringify(body) }
    ),

  blockTicket: (
    slug: string,
    ticketKey: string,
    body: { category: BlockerCategory; reason: string; recheck_after_minutes?: number }
  ) =>
    req<{ ticket: Ticket; updated_existing_blocker: boolean }>(
      `/api/projects/${encodeURIComponent(slug)}/tickets/${encodeURIComponent(ticketKey)}/block`,
      { method: "POST", body: JSON.stringify({ ...body, actor_label: "Human" }) }
    ),

  checkBlocker: (slug: string, ticketKey: string, body: { still_blocked: boolean; note: string }) =>
    req<{ ticket: Ticket; unblocked: boolean }>(
      `/api/projects/${encodeURIComponent(slug)}/tickets/${encodeURIComponent(ticketKey)}/blocker-check`,
      { method: "POST", body: JSON.stringify({ ...body, actor_label: "Human" }) }
    ),

  addCriterion: (slug: string, ticketKey: string, text: string) =>
    req<{ ticket: Ticket; criterion: AcceptanceCriterionItem }>(
      `/api/projects/${encodeURIComponent(slug)}/tickets/${encodeURIComponent(ticketKey)}/criteria`,
      { method: "POST", body: JSON.stringify({ text }) }
    ),

  updateCriterion: (
    slug: string,
    ticketKey: string,
    criterionId: string,
    body: { checked?: boolean; evidence_note?: string; text?: string }
  ) =>
    req<{ ticket: Ticket; criterion: AcceptanceCriterionItem }>(
      `/api/projects/${encodeURIComponent(slug)}/tickets/${encodeURIComponent(ticketKey)}/criteria/${encodeURIComponent(criterionId)}`,
      { method: "PATCH", body: JSON.stringify(body) }
    ),

  deleteCriterion: (slug: string, ticketKey: string, criterionId: string) =>
    req<{ ticket: Ticket; deleted_id: string }>(
      `/api/projects/${encodeURIComponent(slug)}/tickets/${encodeURIComponent(ticketKey)}/criteria/${encodeURIComponent(criterionId)}`,
      { method: "DELETE" }
    ),

  setPreconditions: (slug: string, ticketKey: string, preconditionRefs: string[]) =>
    req<{ ticket: Ticket }>(
      `/api/projects/${encodeURIComponent(slug)}/tickets/${encodeURIComponent(ticketKey)}/preconditions`,
      { method: "PUT", body: JSON.stringify({ precondition_refs: preconditionRefs }) }
    ),

  startWork: (
    slug: string,
    ticketKey: string,
    body?: {
      worker_label?: string;
      reported_model?: string;
      reported_effort?: string;
      branch_or_worktree?: string;
      manual_lock?: boolean;
    }
  ) =>
    req<{ ticket: Ticket; lease: Record<string, unknown> }>(
      `/api/projects/${encodeURIComponent(slug)}/tickets/${encodeURIComponent(ticketKey)}/start-work`,
      { method: "POST", body: JSON.stringify(body || { worker_label: "Human", manual_lock: true }) }
    ),

  stopWork: (slug: string, ticketKey: string, reason = "stopped_from_ui") =>
    req<{ stopped: boolean; ticket: Ticket }>(
      `/api/projects/${encodeURIComponent(slug)}/tickets/${encodeURIComponent(ticketKey)}/stop-work`,
      { method: "POST", body: JSON.stringify({ reason, actor_label: "Human" }) }
    ),

  addComment: (
    slug: string,
    body: {
      entity_type: "plan" | "subplan" | "ticket";
      entity_ref: string;
      body_md: string;
      author_label?: string;
      flag_blocked_human?: boolean;
    }
  ) =>
    req(`/api/projects/${encodeURIComponent(slug)}/comments`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  releaseLease: (leaseId: string, reason = "human_released") =>
    req(`/api/leases/${encodeURIComponent(leaseId)}/release`, {
      method: "POST",
      body: JSON.stringify({ reason, actor_label: "Human" }),
    }),

  listTiers: () => req<CapabilityTier[]>("/api/tiers"),
  updateTier: (code: string, body: Partial<CapabilityTier>) =>
    req<CapabilityTier>(`/api/tiers/${encodeURIComponent(code)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),

  listMatrix: () => req<ModelMapping[]>("/api/matrix"),
  upsertMatrix: (body: {
    model_pattern: string;
    display_name: string;
    effort_level: string;
    tier_code: string;
    priority?: number;
    notes?: string;
    category?: "proprietary" | "open_source" | "custom";
  }) => req<ModelMapping>("/api/matrix", { method: "PUT", body: JSON.stringify(body) }),
  deleteMatrix: (id: string) => req(`/api/matrix/${encodeURIComponent(id)}`, { method: "DELETE" }),
  resetMatrix: (replaceAll = true) =>
    req<ModelMapping[]>("/api/matrix/reset", {
      method: "POST",
      body: JSON.stringify({ replace_all: replaceAll }),
    }),

  listSightings: () => req<UnmappedSighting[]>("/api/sightings"),
  resolveSighting: (id: string, body: { tier_code: string; display_name?: string; model_pattern?: string }) =>
    req(`/api/sightings/${encodeURIComponent(id)}/resolve`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  listPlaybooks: (projectRef?: string | null) =>
    req<Playbook[]>(
      projectRef ? `/api/playbooks?project_ref=${encodeURIComponent(projectRef)}` : "/api/playbooks"
    ),
  upsertPlaybook: (
    stageKey: string,
    body: { content_md: string; title?: string; project_ref?: string | null }
  ) =>
    req<Playbook>(`/api/playbooks/${encodeURIComponent(stageKey)}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  resetProjectPlaybook: (stageKey: string, projectRef: string) =>
    req<Playbook>(
      `/api/playbooks/${encodeURIComponent(stageKey)}?project_ref=${encodeURIComponent(projectRef)}`,
      { method: "DELETE" }
    ),

  getHarnessSetup: (repoPath?: string) =>
    req<HarnessSnippet[]>(
      repoPath
        ? `/api/setup/harnesses?repo_path=${encodeURIComponent(repoPath)}`
        : "/api/setup/harnesses"
    ),
};

export function timeAgo(iso: string): string {
  const diffSec = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
  if (diffSec < 60) return "just now";
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  return `${Math.floor(hrs / 24)}d ago`;
}
