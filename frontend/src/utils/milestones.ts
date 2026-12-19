import type { BlockerRef, BoardData, Milestone, Plan, Ticket } from "../types";

export function milestoneHref(slug: string, key?: string) {
  return `#milestones/${encodeURIComponent(slug)}${key ? "/" + encodeURIComponent(key) : ""}`;
}

export function percentDone(done: number, total: number) {
  if (!total) return 0;
  return done === total ? 100 : Math.min(99, Math.round(100 * done / total));
}

// A target is a calendar date, independent of the client's UTC offset and DST.
export function daysToTarget(date: string, today: Date) {
  const localDay = Date.UTC(today.getFullYear(), today.getMonth(), today.getDate());
  return (Date.parse(date) - localDay) / 86_400_000;
}

export function ticketStage(ticket: Ticket) {
  if (ticket.status === "done") return "done";
  if (ticket.status === "blocked") return "blocked";
  if (ticket.is_blocked) return "waiting";
  switch (ticket.status) {
    case "in_dev": case "rework": return "active";
    case "ready_for_qa": case "in_qa": case "qa_passed": return "review";
    case "draft": case "ready": return "todo";
  }
}

export function summarizeMilestones(board: BoardData, today: Date) {
  const tickets = new Map(board.tickets.map(t => [t.key, t]));
  const plans = new Map(board.plans.map(p => [p.id, p]));

  return board.project_plan.milestones.map(milestone => {
    // A linked plan can have tickets elsewhere, and this milestone can span plans.
    const members = milestone.ticket_keys.map(key => tickets.get(key)).filter((t): t is Ticket => !!t);
    const plan = milestone.plan_id ? plans.get(milestone.plan_id) : undefined;
    const counts = { done: 0, review: 0, active: 0, todo: 0, waiting: 0, blocked: 0 };
    const planIds = new Set<string>();
    if (plan) planIds.add(plan.id);
    for (const ticket of members) {
      counts[ticketStage(ticket)]++;
      if (ticket.status !== "done") planIds.add(ticket.plan_id);
    }
    const approvals = Array.from(planIds, id => plans.get(id)).filter((p): p is Plan =>
      p?.status === "awaiting_plan_approval" || p?.status === "awaiting_final_approval"
    );
    const days = milestone.target_date ? daysToTarget(milestone.target_date, today) : null;
    const overdue = milestone.status !== "done" && days !== null && days < 0;
    const rework = members.filter(t => t.status === "rework" && !t.is_blocked).length;
    const attention = overdue || !!(counts.blocked || counts.waiting || rework || approvals.length);
    return { milestone, plan, members, approvals, counts, days, overdue, rework, attention };
  });
}

export type Summary = ReturnType<typeof summarizeMilestones>[number];

// Show a blocker once, along with all the work in this milestone that it delays.
export function deliveryIssues(members: Ticket[]) {
  type Issue = { source: Ticket | BlockerRef; affected: Ticket[] };
  const issues = new Map<string, Issue>();
  for (const ticket of members) {
    if (ticket.status === "blocked" || (ticket.status === "rework" && !ticket.is_blocked)) {
      issues.set(ticket.id, { source: ticket, affected: [] });
    }
  }
  for (const ticket of members) {
    if (ticket.status === "done") continue;
    for (const blocker of ticket.blockers) {
      const issue = issues.get(blocker.id) ?? { source: blocker, affected: [] };
      issue.affected.push(ticket);
      issues.set(blocker.id, issue);
    }
  }
  return Array.from(issues.values());
}

export function workGroups(members: Ticket[]) {
  const groups = new Map<string, { title: string; planId: string; plan: string | null; tickets: Ticket[]; done: number }>();
  for (const ticket of members) {
    const id = ticket.subplan_id || ticket.plan_id;
    if (!groups.has(id)) {
      groups.set(id, {
        title: ticket.subplan_title || ticket.plan_title || "Other work",
        planId: ticket.plan_id, plan: ticket.plan_key, tickets: [], done: 0,
      });
    }
    const group = groups.get(id)!;
    group.tickets.push(ticket);
    if (ticket.status === "done") group.done++;
  }
  return Array.from(groups.entries());
}

export type ListFilter = Milestone["status"] | "all" | "attention";
export type ListOrder = "roadmap" | "date" | "title";

export function filterMilestones(rows: Summary[], filter: ListFilter, search: string, order: ListOrder) {
  const query = search.trim().toLowerCase();
  const result = rows.filter(({ milestone: m, attention }) => {
    if (filter === "attention" && !attention) return false;
    if (filter !== "all" && filter !== "attention" && m.status !== filter) return false;
    return !query || [m.title, m.key, m.description_md, m.plan_key, m.plan_title]
      .some(value => value?.toLowerCase().includes(query));
  });
  if (order === "date") result.sort((a, b) => (a.days ?? Infinity) - (b.days ?? Infinity));
  if (order === "title") result.sort((a, b) => a.milestone.title.localeCompare(b.milestone.title));
  return result;
}
