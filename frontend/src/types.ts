export interface ProjectConfig {
  require_plan_approval: boolean;
  require_final_approval: boolean;
  align_subplans: boolean;
  min_planning_tier_code: string;
  max_rework_before_escalate: number;
  lease_ttl_minutes: number;
  prevent_self_qa: boolean;
  blocked_recheck_minutes: number;
}

export interface ProjectStats {
  plan_count: number;
  ticket_count: number;
  done_count: number;
  active_leases: number;
}

export interface Project {
  id: string;
  slug: string;
  name: string;
  repo_path: string;
  description: string;
  config: ProjectConfig;
  stats?: ProjectStats;
  created_at: string;
  updated_at: string;
}

export interface CapabilityTier {
  id: string;
  code: string;
  name: string;
  rank: number;
  color: string;
  description: string;
  sizing_guidance: string;
}

export interface LeaseInfo {
  id: string;
  stage: string;
  agent_session_id: string;
  harness: string | null;
  reported_model: string | null;
  reported_effort: string | null;
  tier_code: string | null;
  tier_name: string | null;
  tier_color: string | null;
  identity_source: string;
  branch_or_worktree: string | null;
  worker_label?: string | null;
  manual_lock?: boolean;
  claimed_at: string;
  heartbeat_at: string;
  expires_at: string;
}

export interface BlockerRef {
  type: "ticket" | "subplan";
  id: string;
  key: string;
  title: string;
  status: string;
}

export interface PreconditionRef {
  id: string;
  key: string;
  title: string;
  status: string;
  plan_key: string | null;
  satisfied: boolean;
}

export type BlockerCategory = "human_input" | "budget" | "tooling" | "access" | "external" | "other";

export const BLOCKER_CATEGORIES: { value: BlockerCategory; label: string }[] = [
  { value: "human_input", label: "Needs human input" },
  { value: "budget", label: "Budget or quota exhausted" },
  { value: "tooling", label: "Tool or capability unavailable" },
  { value: "access", label: "Missing access or credentials" },
  { value: "external", label: "Waiting on an external party" },
  { value: "other", label: "Other" },
];

/** Why a ticket is in the Blocked column and when it should be checked again. */
export interface TicketBlocker {
  category: BlockerCategory;
  category_label: string;
  reason: string;
  blocked_at: string | null;
  blocked_by: string | null;
  resume_status: Ticket["status"];
  recheck_at: string | null;
  recheck_due: boolean;
  last_checked_at: string | null;
  last_checked_by: string | null;
  last_check_note: string | null;
  check_count: number;
}

export interface AcceptanceCriterionItem {
  id: string;
  index: number;
  text: string;
  checked: boolean;
  checked_at: string | null;
  checked_by_type: string | null;
  checked_by_label: string | null;
  evidence_note: string;
}

export interface Ticket {
  id: string;
  project_id: string;
  plan_id: string;
  plan_key: string | null;
  plan_title: string | null;
  milestone_id: string | null;
  milestone_key: string | null;
  milestone_title: string | null;
  subplan_id: string | null;
  subplan_key: string | null;
  subplan_title: string | null;
  key: string;
  title: string;
  description_md: string;
  acceptance_criteria: AcceptanceCriterionItem[];
  acceptance_criteria_total: number;
  acceptance_criteria_checked: number;
  all_acceptance_criteria_checked: boolean;
  file_hints: string[];
  kind: "feature" | "bug" | "chore" | "alignment_fix";
  tier: {
    id: string;
    code: string;
    name: string;
    rank: number;
    color: string;
  };
  initial_tier_code: string;
  escalated: boolean;
  status:
    | "draft"
    | "ready"
    | "in_dev"
    | "ready_for_qa"
    | "in_qa"
    | "qa_passed"
    | "rework"
    | "done"
    | "blocked";
  rework_count: number;
  tier_rework_count: number;
  last_dev_session_id: string | null;
  active_lease: LeaseInfo | null;
  is_being_worked_on: boolean;
  worked_on_by: string | null;
  preconditions: PreconditionRef[];
  unmet_preconditions_count: number;
  blockers: BlockerRef[];
  is_blocked: boolean;
  blocker: TicketBlocker | null;
  comment_count: number;
  sort_order: number;
  created_at: string;
  updated_at: string;
}

export interface Subplan {
  id: string;
  key: string;
  title: string;
  scope_md: string;
  interfaces_md: string;
  status: "draft" | "active" | "ready_for_alignment" | "in_alignment" | "done";
  sort_order: number;
  depends_on: string[];
  active_lease: LeaseInfo | null;
  ticket_total: number;
  ticket_done: number;
}

export interface Plan {
  id: string;
  project_id: string;
  milestone_id: string | null;
  milestone_key: string | null;
  milestone_title: string | null;
  key: string;
  title: string;
  raw_request: string;
  spec_md: string;
  goals: string[];
  non_goals: string[];
  acceptance_criteria: string[];
  status:
    | "needs_plan"
    | "planning"
    | "awaiting_plan_approval"
    | "active"
    | "ready_for_alignment"
    | "in_alignment"
    | "awaiting_final_approval"
    | "done"
    | "archived";
  gate_overrides: {
    require_plan_approval?: boolean;
    require_final_approval?: boolean;
    align_subplans?: boolean;
  };
  effective_gates: {
    require_plan_approval: boolean;
    require_final_approval: boolean;
    align_subplans: boolean;
  };
  active_lease: LeaseInfo | null;
  subplans: Subplan[];
  ticket_total: number;
  ticket_qa_passed: number;
  ticket_done: number;
  created_at: string;
  updated_at: string;
}

export interface Milestone {
  id: string;
  project_id: string;
  plan_id: string | null;
  plan_key: string | null;
  plan_title: string | null;
  plan_status: Plan["status"] | null;
  key: string;
  title: string;
  description_md: string;
  target_date: string | null;
  sort_order: number;
  status: "planned" | "in_progress" | "done";
  ticket_keys: string[];
  ticket_total: number;
  ticket_done: number;
  created_at: string;
  updated_at: string;
}

export interface ProjectPlan {
  project_id: string;
  title: string;
  overview_md: string;
  goals: string[];
  milestones: Milestone[];
  milestone_done: number;
  ticket_total: number;
  ticket_done: number;
  unassigned_ticket_keys: string[];
  created_at: string | null;
  updated_at: string | null;
}

export interface BoardData {
  project: Project;
  project_plan: ProjectPlan;
  plans: Plan[];
  tickets: Ticket[];
  tiers: CapabilityTier[];
  unmapped_sighting_count: number;
  latest_event_seq: number;
}

export interface EventRecord {
  id: string;
  seq: number;
  entity_type?: string;
  event_type: string;
  actor_type: string;
  actor_label: string;
  model_snapshot: Record<string, unknown>;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface CommentRecord {
  id: string;
  author_type: string;
  author_label: string;
  body_md: string;
  created_at: string;
}

export interface TicketDetail {
  ticket: Ticket;
  plan: Plan;
  subplan: {
    id: string;
    key: string;
    title: string;
    scope_md: string;
    interfaces_md: string;
    status: string;
  } | null;
  blocking_tickets: { id: string; key: string; title: string; status: string; plan_key?: string | null }[];
  events: EventRecord[];
  comments: CommentRecord[];
}

export type ModelCategory = "proprietary" | "open_source" | "custom";

export interface ModelMapping {
  id: string;
  model_pattern: string;
  display_name: string;
  effort_level: string;
  tier_id: string;
  tier_code: string;
  tier_name: string;
  tier_color: string;
  tier_rank: number;
  category: ModelCategory;
  notes: string;
  priority: number;
  updated_at: string;
}

export interface UnmappedSighting {
  id: string;
  reported_model: string;
  reported_effort: string;
  harness: string | null;
  hit_count: number;
  first_seen_at: string;
  last_seen_at: string;
  resolved: number;
}

export interface Playbook {
  id: string;
  stage_key: string;
  title: string;
  content_md: string;
  version: number;
  is_project_override: boolean;
  updated_at: string;
}

export interface HarnessSnippet {
  id: string;
  name: string;
  summary: string;
  mcp_target: string;
  mcp_snippet: string;
  instruction_target: string;
  instruction_snippet: string;
  cli_fallback: string;
}
