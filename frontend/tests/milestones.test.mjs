import test from "node:test";
import assert from "node:assert/strict";
import {
  daysToTarget, deliveryIssues, filterMilestones, percentDone, summarizeMilestones, workGroups,
} from "../src/utils/milestones.ts";

const today = new Date(2026, 11, 19, 23, 45);

function ticket(id, status, extra = {}) {
  return { id, key: id, status, plan_id: "plan-a", blockers: [], is_blocked: false, ...extra };
}

function summarize(tickets, milestones, plans = []) {
  return summarizeMilestones({ tickets, plans, project_plan: { milestones } }, today);
}

test("progress uses membership across plans, keeping QA passed separate from done", () => {
  const members = [
    ticket("1", "done", { subplan_id: "a1" }),
    ticket("2", "qa_passed", { subplan_id: "a1" }),
    ticket("3", "in_dev", { plan_id: "plan-b" }),
  ];
  const [row] = summarize([...members, ticket("4", "ready")], [
    { plan_id: "plan-a", ticket_keys: ["1", "2", "3"], status: "in_progress" },
  ], [{ id: "plan-a", status: "active" }, { id: "plan-b", status: "awaiting_final_approval" }]);
  assert.deepEqual(row.members, members);
  assert.deepEqual(row.counts, { done: 1, active: 1, review: 1, waiting: 0, blocked: 0, todo: 0 });
  assert.deepEqual(row.approvals.map(p => p.id), ["plan-b"]);
  assert.equal(row.attention, true);
  assert.deepEqual(workGroups(row.members).map(([id, g]) => [id, g.done, g.tickets.length]),
    [["a1", 1, 2], ["plan-b", 0, 1]]);
  assert.equal(percentDone(999, 1000), 99);
  assert.equal(percentDone(0, 0), 0);
});

test("shared blockers show once with all affected tickets and each ticket counts in one stage", () => {
  const blocker = { id: "a", type: "ticket" };
  const subplan = { id: "sp", type: "subplan" };
  const tickets = [
    ticket("b", "ready", { is_blocked: true, blockers: [blocker] }),
    ticket("a", "blocked", { is_blocked: true, blockers: [subplan] }),
    ticket("c", "ready", { is_blocked: true, blockers: [blocker, subplan] }),
    ticket("d", "done", { is_blocked: true, blockers: [subplan] }),
    ticket("e", "rework"),
  ];
  const [row] = summarize(tickets, [{ ticket_keys: tickets.map(t => t.key) }]);
  assert.deepEqual(row.counts, { done: 1, active: 1, review: 0, waiting: 2, blocked: 1, todo: 0 });
  assert.equal(row.rework, 1);
  assert.equal(row.attention, true);
  const issues = deliveryIssues(row.members);
  assert.equal(issues.length, 3);
  assert.equal(issues.find(i => i.source.id === "a").source.status, "blocked");
  assert.deepEqual(issues.find(i => i.source.id === "a").affected.map(t => t.key), ["b", "c"]);
  assert.deepEqual(issues.find(i => i.source.id === "sp").affected.map(t => t.key), ["a", "c"]);
});

test("targets use local calendar days and only unfinished milestones become overdue", () => {
  assert.equal(daysToTarget("2026-03-30", new Date(2026, 2, 29, 0, 15)), 1);
  assert.equal(daysToTarget("2026-12-19", today), 0);
  const rows = summarize([], [
    { status: "done", ticket_keys: [], target_date: "2026-12-18" },
    { status: "planned", ticket_keys: [], target_date: "2026-12-19" },
    { status: "planned", ticket_keys: [], target_date: "2026-12-18" },
    { status: "planned", ticket_keys: [], target_date: null },
  ]);
  assert.deepEqual(rows.map(r => r.overdue), [false, false, true, false]);
  assert.deepEqual(filterMilestones(rows, "attention", "", "roadmap"), [rows[2]]);
});

test("filtering and sorting keep roadmap order intact and put undated milestones last", () => {
  const rows = summarize([], [
    { title: "Beta", status: "planned", ticket_keys: [], plan_title: "New search" },
    { title: "Alpha", status: "planned", ticket_keys: [], target_date: "2027-01-20" },
    { title: "Launch", status: "in_progress", ticket_keys: [], target_date: "2027-01-02" },
  ]);
  const titles = (filter, query, order) => filterMilestones(rows, filter, query, order).map(r => r.milestone.title);
  assert.deepEqual(titles("planned", " SEARCH ", "title"), ["Beta"]);
  assert.deepEqual(titles("all", "", "date"), ["Launch", "Alpha", "Beta"]);
  assert.deepEqual(titles("planned", "", "title"), ["Alpha", "Beta"]);
  assert.deepEqual(titles("all", "", "roadmap"), ["Beta", "Alpha", "Launch"]);
});
