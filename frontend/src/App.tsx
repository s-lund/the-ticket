import { useCallback, useEffect, useRef, useState } from "react";
import {
  BookOpen,
  ChevronDown,
  Cpu,
  Flag,
  FolderGit2,
  GitBranch,
  Kanban,
  Layers,
  Map,
  Moon,
  Plus,
  Sun,
  Ticket as TicketIcon,
} from "lucide-react";
import { api } from "./api";
import { CardDrawer } from "./components/CardDrawer";
import { NewPlanModal, NewProjectModal, NewTicketModal } from "./components/Modals";
import type { BoardData, Plan, Project } from "./types";
import { BoardView } from "./views/BoardView";
import { DependencyGraphView } from "./views/DependencyGraphView";
import { MatrixView } from "./views/MatrixView";
import { MilestonesView } from "./views/MilestonesView";
import { milestoneHref } from "./utils/milestones";
import { PlansView } from "./views/PlansView";
import { PlaybooksConnectView } from "./views/PlaybooksConnectView";
import { RoadmapView } from "./views/RoadmapView";

type TabId = "board" | "graph" | "plans" | "roadmap" | "milestones" | "matrix" | "playbooks";

function readView(): { tab: TabId; slug?: string; milestoneKey?: string } {
  const [tab, slug, key] = window.location.hash.slice(1).split("/");
  switch (tab) {
    case "milestones":
      return { tab, slug, milestoneKey: key?.toUpperCase() };
    case "graph": case "plans": case "roadmap": case "matrix": case "playbooks":
      return { tab };
    default:
      return { tab: "board" };
  }
}

interface SseEventItem {
  seq?: number;
  entity_type?: string;
  entity_id?: string;
  event_type?: string;
  actor_label?: string;
  payload?: Record<string, unknown>;
}

function formatLiveEventSummary(ev: SseEventItem, currentBoard: BoardData | null): string {
  const labels: Record<string, string> = {
    ticket_created: "Ticket created",
    ticket_claimed: "Claimed",
    dev_claimed: "Dev claimed",
    qa_claimed: "QA claimed",
    work_started: "Work started",
    work_stopped: "Work stopped",
    ticket_work_started: "Work started",
    ticket_work_stopped: "Work stopped",
    dev_submitted: "Dev submitted",
    qa_passed: "QA passed",
    qa_failed: "QA failed",
    ticket_updated: "Updated",
    human_updated_ticket: "Updated",
    ticket_preconditions_updated: "Dependencies updated",
    acceptance_criterion_checked: "Criterion checked",
    acceptance_criterion_unchecked: "Criterion unchecked",
    acceptance_criterion_added: "Criterion added",
    acceptance_criterion_updated: "Criterion updated",
    acceptance_criterion_removed: "Criterion removed",
    acceptance_criterion_deleted: "Criterion removed",
    ticket_blocked_human: "Needs Human",
    ticket_blocked: "Blocked",
    ticket_blocker_updated: "Blocker updated",
    blocker_checked: "Blocker checked",
    ticket_unblocked: "Unblocked",
    ticket_auto_escalated: "Tier escalated",
    lease_expired: "Lease expired",
    lease_released: "Lease released",
    comment_added: "Comment added",
    plan_created: "Plan created",
    project_plan_updated: "Project plan updated",
    milestone_created: "Milestone created",
    milestone_updated: "Milestone updated",
    milestone_deleted: "Milestone deleted",
    ticket_milestone_changed: "Milestone changed",
    plan_milestone_changed: "Plan milestone changed",
    planning_claimed: "Planning claimed",
    plan_submitted: "Plan submitted",
    plan_gates_updated: "Plan gates updated",
    plan_approved: "Plan approved",
    plan_final_approved: "Plan approved",
    plan_ready_for_alignment: "Plan ready for alignment",
    subplan_ready_for_alignment: "Subplan ready for alignment",
    alignment_claimed: "Alignment claimed",
    alignment_passed: "Alignment passed",
    alignment_drift: "Alignment drift",
    project_created: "Project created",
    project_updated: "Project updated",
    project_deleted: "Project deleted",
  };

  let targetKey = "";
  if (ev.entity_id && currentBoard) {
    if (ev.entity_type === "ticket") {
      targetKey = currentBoard.tickets.find((t) => t.id === ev.entity_id)?.key || "";
    } else if (ev.entity_type === "plan") {
      targetKey = currentBoard.plans.find((p) => p.id === ev.entity_id)?.key || "";
    }
  }
  if (!targetKey && ev.payload && typeof ev.payload.ticket_key === "string") {
    targetKey = ev.payload.ticket_key;
  }

  const action = (ev.event_type && labels[ev.event_type]) || ev.event_type?.replace(/_/g, " ") || "Updated";
  return targetKey ? `${targetKey} · ${action}` : action;
}

export default function App() {
  const [dark, setDark] = useState(() => localStorage.getItem("the-ticket-theme") === "dark");
  const [view, setView] = useState(readView);
  const { tab } = view;
  const jumpTarget = useRef<string | null>(null);
  const main = useRef<HTMLElement>(null);

  function setTab(next: TabId) {
    window.location.hash = next === "milestones" && selectedSlug ? milestoneHref(selectedSlug) : next;
  }

  function showPlan(id: string) {
    jumpTarget.current = id;
    setTab("plans");
  }

  useEffect(() => {
    main.current?.scrollTo(0, 0);
    if (!jumpTarget.current) return;
    const target = document.getElementById(jumpTarget.current);
    jumpTarget.current = null;
    target?.focus({ preventScroll: true });
    target?.scrollIntoView({ block: "start" });
  }, [view]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedSlug, setSelectedSlug] = useState<string | null>(
    () => view.slug || localStorage.getItem("the-ticket-project")
  );
  const [board, setBoard] = useState<BoardData | null>(null);
  const [failedProject, setFailedProject] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [liveStatus, setLiveStatus] = useState<"connected" | "reconnecting" | "idle">("idle");
  const [liveVersion, setLiveVersion] = useState(0);
  const [recentlyUpdatedIds, setRecentlyUpdatedIds] = useState<Record<string, number>>({});
  const [liveActivity, setLiveActivity] = useState<{ text: string; at: number } | null>(null);

  const [projectMenuOpen, setProjectMenuOpen] = useState(false);
  const [showNewProject, setShowNewProject] = useState(false);
  const [showNewPlan, setShowNewPlan] = useState(false);
  const [ticketModal, setTicketModal] = useState<{ plan: Plan; milestoneKey?: string } | null>(null);
  const [selectedTicketKey, setSelectedTicketKey] = useState<string | null>(null);
  const [focusGraphTicketKey, setFocusGraphTicketKey] = useState<string | null>(null);

  const boardRef = useRef<BoardData | null>(null);
  const latestSeqRef = useRef<number>(0);
  const boardReqIdRef = useRef<number>(0);
  const refreshTimerRef = useRef<number | null>(null);

  useEffect(() => {
    function navigate() {
      const next = readView();
      if (next.slug) setSelectedSlug(next.slug);
      setShowNewPlan(false);
      setTicketModal(null);
      setSelectedTicketKey(null);
      setView(next);
    }
    window.addEventListener("hashchange", navigate);
    return () => window.removeEventListener("hashchange", navigate);
  }, []);

  function selectProject(slug: string) {
    if (tab === "milestones") window.location.hash = milestoneHref(slug);
    else setSelectedSlug(slug);
  }

  useEffect(() => {
    boardRef.current = board;
  }, [board]);

  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
    localStorage.setItem("the-ticket-theme", dark ? "dark" : "light");
  }, [dark]);

  const loadProjects = useCallback(async () => {
    try {
      const list = await api.listProjects();
      setProjects(list);
      setSelectedSlug((prev) => {
        if (prev && list.some((p) => p.slug === prev)) return prev;
        return list[0]?.slug ?? null;
      });
    } finally {
      setLoading(false);
    }
  }, []);

  const loadBoard = useCallback(async (slug: string | null) => {
    if (!slug) {
      setBoard(null);
      latestSeqRef.current = 0;
      return;
    }
    const reqId = ++boardReqIdRef.current;
    try {
      const data = await api.getBoard(slug);
      if (reqId !== boardReqIdRef.current) return;
      latestSeqRef.current = data.latest_event_seq ?? 0;
      setFailedProject(null);
      setBoard(data);
    } catch {
      if (reqId !== boardReqIdRef.current) return;
      setFailedProject(slug);
      setBoard(null);
    }
  }, []);

  const scheduleLiveRefresh = useCallback(
    (slug: string | null) => {
      if (refreshTimerRef.current !== null) {
        window.clearTimeout(refreshTimerRef.current);
      }
      refreshTimerRef.current = window.setTimeout(() => {
        refreshTimerRef.current = null;
        loadProjects();
        if (slug) {
          loadBoard(slug);
        }
      }, 90);
    },
    [loadBoard, loadProjects]
  );

  const markEntitiesUpdated = useCallback((ids: string[]) => {
    if (ids.length === 0) return;
    const now = Date.now();
    setRecentlyUpdatedIds((prev) => {
      const next = { ...prev };
      for (const id of ids) {
        next[id] = now;
      }
      return next;
    });
    window.setTimeout(() => {
      setRecentlyUpdatedIds((prev) => {
        const cutoff = Date.now() - 2500;
        const next: Record<string, number> = {};
        for (const [id, ts] of Object.entries(prev)) {
          if (ts > cutoff) next[id] = ts;
        }
        return next;
      });
    }, 2700);
  }, []);

  useEffect(() => {
    loadProjects();
  }, [loadProjects]);

  useEffect(() => {
    if (selectedSlug) {
      localStorage.setItem("the-ticket-project", selectedSlug);
      loadBoard(selectedSlug);
    } else {
      setBoard(null);
      latestSeqRef.current = 0;
    }
  }, [selectedSlug, loadBoard]);

  // Live SSE subscription (project-scoped or global when no project is selected yet)
  useEffect(() => {
    const url = selectedSlug
      ? `/api/projects/${encodeURIComponent(selectedSlug)}/events/stream`
      : "/api/events/stream";
    const source = new EventSource(url);

    source.addEventListener("ready", (evt) => {
      setLiveStatus("connected");
      try {
        const data = JSON.parse((evt as MessageEvent).data) as { seq?: number };
        if (typeof data.seq === "number" && data.seq !== latestSeqRef.current) {
          setLiveVersion((v) => v + 1);
          scheduleLiveRefresh(selectedSlug);
        }
      } catch {
        // ignore malformed ready payload
      }
    });

    source.addEventListener("board_update", (evt) => {
      setLiveStatus("connected");
      setLiveVersion((v) => v + 1);
      try {
        const data = JSON.parse((evt as MessageEvent).data) as {
          seq?: number;
          events?: SseEventItem[];
        };
        if (typeof data.seq === "number") {
          latestSeqRef.current = Math.max(latestSeqRef.current, data.seq);
        }
        const evList = Array.isArray(data.events) ? data.events : [];
        const touchedIds = evList
          .map((item) => item.entity_id)
          .filter((id): id is string => Boolean(id));
        markEntitiesUpdated(touchedIds);
        if (evList.length > 0) {
          const latest = evList[evList.length - 1];
          const text = formatLiveEventSummary(latest, boardRef.current);
          setLiveActivity({ text, at: Date.now() });
        }
      } catch {
        // ignore malformed update payload
      }
      scheduleLiveRefresh(selectedSlug);
    });

    source.onerror = () => {
      setLiveStatus("reconnecting");
    };

    return () => {
      source.close();
      if (refreshTimerRef.current !== null) {
        window.clearTimeout(refreshTimerRef.current);
        refreshTimerRef.current = null;
      }
      setLiveStatus("idle");
    };
  }, [selectedSlug, scheduleLiveRefresh, markEntitiesUpdated]);

  // Fallback polling while SSE is reconnecting
  useEffect(() => {
    if (liveStatus !== "reconnecting") return;
    const interval = window.setInterval(() => {
      loadProjects();
      if (selectedSlug) {
        loadBoard(selectedSlug);
        setLiveVersion((v) => v + 1);
      }
    }, 3000);
    return () => window.clearInterval(interval);
  }, [liveStatus, selectedSlug, loadProjects, loadBoard]);

  // Re-sync immediately when browser tab returns to foreground
  useEffect(() => {
    function onVisible() {
      if (document.visibilityState === "visible") {
        loadProjects();
        if (selectedSlug) {
          loadBoard(selectedSlug);
          setLiveVersion((v) => v + 1);
        }
      }
    }
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, [selectedSlug, loadProjects, loadBoard]);

  // Auto-clear transient live activity badge
  useEffect(() => {
    if (!liveActivity) return;
    const timer = window.setTimeout(() => setLiveActivity(null), 6000);
    return () => window.clearTimeout(timer);
  }, [liveActivity]);

  const activeProject = projects.find((p) => p.slug === selectedSlug) ?? null;

  function refreshAll() {
    loadProjects();
    if (selectedSlug) loadBoard(selectedSlug);
  }

  return (
    <div className="h-screen flex flex-col bg-[#f4f6f9] dark:bg-[#0b1120] text-slate-900 dark:text-slate-100 overflow-hidden">
      {/* Top Navigation Shell */}
      <header className="min-h-14 shrink-0 bg-white dark:bg-slate-900 border-b border-slate-200/90 dark:border-slate-800 px-4 py-2 flex flex-wrap sm:flex-nowrap items-center justify-between gap-2 z-30">
        {/* Left: Brand + Project Switcher */}
        <div className="flex items-center gap-3 min-w-0 max-sm:max-w-[calc(100%-6rem)]">
          <div className="flex items-center gap-2 shrink-0">
            <div className="h-8 w-8 rounded-xl bg-gradient-to-br from-indigo-600 to-violet-600 flex items-center justify-center text-white shadow-sm">
              <TicketIcon className="h-4 w-4" />
            </div>
            <div className="hidden md:block">
              <div className="text-sm font-extrabold tracking-tight leading-none">the-ticket</div>
              <div className="flex items-center gap-1 mt-0.5 text-[10px] text-slate-400">
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    liveStatus === "connected"
                      ? "bg-emerald-500 animate-pulse"
                      : liveStatus === "reconnecting"
                      ? "bg-amber-500 animate-pulse"
                      : "bg-slate-300 dark:bg-slate-700"
                  }`}
                />
                {liveStatus === "connected"
                  ? "Live Sync"
                  : liveStatus === "reconnecting"
                  ? "Reconnecting…"
                  : "Local Hub"}
              </div>
            </div>
          </div>

          <div className="h-6 w-px bg-slate-200 dark:bg-slate-800 hidden md:block" />

          {/* Project Switcher Dropdown */}
          <div className="relative min-w-0">
            <button
              onClick={() => setProjectMenuOpen((v) => !v)}
              className="inline-flex w-full items-center gap-2 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-950 hover:border-indigo-400 px-3 py-1.5 text-xs font-semibold max-w-[230px]"
            >
              <FolderGit2 className="h-3.5 w-3.5 text-indigo-500 shrink-0" />
              <span className="truncate">
                {activeProject ? activeProject.name : "Select Project"}
              </span>
              <ChevronDown className="h-3.5 w-3.5 text-slate-400 shrink-0" />
            </button>

            {projectMenuOpen && (
              <div
                className="absolute left-0 mt-1.5 w-72 max-sm:max-w-[calc(100vw-5rem)] rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-xl py-2 z-50"
                onMouseLeave={() => setProjectMenuOpen(false)}
              >
                <div className="px-3 py-1 text-[10px] font-bold uppercase tracking-wider text-slate-400">
                  Local Boards ({projects.length})
                </div>
                {projects.map((p) => (
                  <button
                    key={p.id}
                    onClick={() => {
                      selectProject(p.slug);
                      setProjectMenuOpen(false);
                    }}
                    className={`w-full text-left px-3 py-2 hover:bg-slate-50 dark:hover:bg-slate-800/70 transition-colors ${
                      p.slug === selectedSlug ? "bg-indigo-50/70 dark:bg-indigo-950/40" : ""
                    }`}
                  >
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-semibold text-slate-900 dark:text-slate-100">{p.name}</span>
                      {p.stats && (
                        <span className="text-[10px] font-mono text-slate-400">
                          {p.stats.done_count}/{p.stats.ticket_count}
                        </span>
                      )}
                    </div>
                    <div className="text-[10px] font-mono text-slate-400 truncate mt-0.5">{p.repo_path}</div>
                  </button>
                ))}
                <div className="border-t border-slate-100 dark:border-slate-800 mt-1 pt-1 px-2">
                  <button
                    onClick={() => {
                      setProjectMenuOpen(false);
                      setShowNewProject(true);
                    }}
                    className="w-full inline-flex items-center gap-1.5 rounded-xl px-2.5 py-2 text-xs font-semibold text-indigo-600 dark:text-indigo-400 hover:bg-indigo-50 dark:hover:bg-indigo-950/50"
                  >
                    <Plus className="h-3.5 w-3.5" /> Register New Local Project
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>

        {/* Center: View Tabs */}
        <nav className="order-last w-full sm:order-none sm:w-auto shrink-0 flex justify-around items-center gap-1 rounded-xl bg-slate-100 dark:bg-slate-950 p-1">
          {(
            [
              { id: "board", label: "Board", icon: Kanban },
              { id: "graph", label: "Dependencies", icon: GitBranch },
              { id: "roadmap", label: "Roadmap", icon: Map },
              { id: "milestones", label: "Milestones", icon: Flag },
              { id: "plans", label: "Plans", icon: Layers },
              {
                id: "matrix",
                label: "Model Matrix",
                icon: Cpu,
                badge: board?.unmapped_sighting_count || 0,
              },
              { id: "playbooks", label: "Playbooks & Connect", icon: BookOpen },
            ] as const
          ).map((item) => (
            <button
              key={item.id}
              title={item.label}
              aria-label={item.label}
              aria-pressed={tab === item.id}
              onClick={() => setTab(item.id)}
              className={`inline-flex items-center gap-1.5 rounded-lg px-2 2xl:px-3 py-1.5 text-xs font-semibold transition-all ${
                tab === item.id
                  ? "bg-white dark:bg-slate-800 text-indigo-600 dark:text-indigo-300 shadow-2xs"
                  : "text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-200"
              }`}
            >
              <item.icon className="h-3.5 w-3.5" />
              <span className={item.id === "matrix" || item.id === "playbooks" ? "hidden xl:inline" : "hidden lg:inline"}>{item.label}</span>
              {"badge" in item && item.badge > 0 && (
                <span className="rounded-full bg-amber-500 text-white text-[10px] font-bold px-1.5 py-0.2 leading-tight">
                  {item.badge}
                </span>
              )}
            </button>
          ))}
        </nav>

        {/* Right: Actions */}
        <div className="flex items-center gap-2 shrink-0">
          {liveActivity && (
            <div
              data-testid="live-activity-pill"
              className="hidden xl:inline-flex items-center gap-1.5 rounded-full bg-emerald-50 dark:bg-emerald-950/60 border border-emerald-200 dark:border-emerald-800 px-2.5 py-1 text-[11px] font-medium text-emerald-700 dark:text-emerald-300 max-w-32 2xl:max-w-[230px]"
            >
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-500 animate-pulse shrink-0" />
              <span className="truncate">{liveActivity.text}</span>
            </div>
          )}
          {activeProject && (
            <button
              onClick={() => setShowNewPlan(true)}
              aria-label="New Plan"
              className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 px-3.5 py-1.5 text-xs font-semibold text-white shadow-xs"
            >
              <Plus className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">New Plan</span>
            </button>
          )}
          <button
            onClick={() => setDark((d) => !d)}
            className="rounded-xl p-2 text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800 hover:text-slate-800 dark:hover:text-slate-200"
            aria-label="Toggle color theme"
          >
            {dark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </button>
        </div>
      </header>

      {/* Main Content Area */}
      <main ref={main} className={`flex-1 min-h-0 ${tab === "board" || tab === "graph" ? "overflow-hidden" : "overflow-y-auto"}`}>
        {loading ? (
          <div className="h-full flex items-center justify-center text-sm text-slate-400">
            Loading the-ticket hub...
          </div>
        ) : tab === "matrix" ? (
          <MatrixView onMatrixChanged={refreshAll} />
        ) : tab === "playbooks" ? (
          <PlaybooksConnectView project={activeProject} />
        ) : view.slug && (view.slug !== selectedSlug || !activeProject) ? (
          <div className="p-8 text-center text-sm">This project is unavailable. Select a project to view its milestones.</div>
        ) : activeProject && failedProject === activeProject.slug ? (
          <div className="p-8 text-center text-sm" role="alert">
            Could not load {activeProject.name}.{" "}
            <button onClick={refreshAll} className="font-semibold text-indigo-600 dark:text-indigo-400 hover:underline">Retry</button>
          </div>
        ) : activeProject && board?.project.id !== activeProject.id ? (
          <div className="p-8 text-center text-sm text-slate-500">Loading project…</div>
        ) : !activeProject || !board ? (
          <div className="h-full flex items-center justify-center p-6">
            <div className="max-w-md w-full rounded-3xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 p-8 text-center shadow-sm space-y-4">
              <div className="h-12 w-12 rounded-2xl bg-indigo-100 dark:bg-indigo-950 text-indigo-600 dark:text-indigo-400 flex items-center justify-center mx-auto">
                <TicketIcon className="h-6 w-6" />
              </div>
              <div>
                <h1 className="text-lg font-bold text-slate-900 dark:text-slate-100">
                  Welcome to the-ticket
                </h1>
                <p className="text-xs text-slate-500 dark:text-slate-400 mt-1 leading-relaxed">
                  Register your first local project repository to spin up a Trello-style Kanban board that
                  Antigravity, Claude Code, Codex CLI, Cursor, and OpenCode agents can connect to immediately.
                </p>
              </div>
              <button
                onClick={() => setShowNewProject(true)}
                className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 px-5 py-2.5 text-xs font-semibold text-white shadow-sm"
              >
                <Plus className="h-4 w-4" /> Register First Project
              </button>
            </div>
          </div>
        ) : tab === "board" ? (
          <BoardView
            key={board.project.id}
            board={board}
            onSelectTicket={(key) => setSelectedTicketKey(key)}
            onNewPlan={() => setShowNewPlan(true)}
            onAddTicketForPlan={(plan, milestoneKey) => setTicketModal({ plan, milestoneKey })}
            onRefresh={refreshAll}
            recentlyUpdatedIds={recentlyUpdatedIds}
          />
        ) : tab === "roadmap" ? (
          <RoadmapView
            key={board.project.id}
            board={board}
            onSelectPlan={showPlan}
            onSelectTicket={setSelectedTicketKey}
            onRefresh={refreshAll}
          />
        ) : tab === "milestones" ? (
          <MilestonesView
            key={board.project.id}
            board={board}
            milestoneKey={view.milestoneKey}
            onSelectPlan={showPlan}
            onSelectTicket={setSelectedTicketKey}
            onRefresh={refreshAll}
          />
        ) : tab === "graph" ? (
          <DependencyGraphView
            board={board}
            onSelectTicket={(key) => setSelectedTicketKey(key)}
            onNewPlan={() => setShowNewPlan(true)}
            recentlyUpdatedIds={recentlyUpdatedIds}
            focusTicketKey={focusGraphTicketKey}
            onClearFocusTicket={() => setFocusGraphTicketKey(null)}
          />
        ) : (
          <PlansView
            board={board}
            onSelectTicket={(key) => setSelectedTicketKey(key)}
            onNewPlan={() => setShowNewPlan(true)}
            onAddTicketForPlan={(plan) => setTicketModal({ plan })}
            onRefresh={refreshAll}
          />
        )}
      </main>

      {/* Modals & Drawer */}
      {showNewProject && (
        <NewProjectModal
          onClose={() => setShowNewProject(false)}
          onCreated={(proj) => {
            loadProjects();
            selectProject(proj.slug);
          }}
        />
      )}
      {showNewPlan && activeProject && (
        <NewPlanModal
          projectSlug={activeProject.slug}
          milestones={board?.project_plan.milestones || []}
          onClose={() => setShowNewPlan(false)}
          onCreated={refreshAll}
        />
      )}
      {ticketModal && activeProject && board && (
        <NewTicketModal
          projectSlug={activeProject.slug}
          plan={ticketModal.plan}
          initialMilestoneKey={ticketModal.milestoneKey}
          milestones={board.project_plan.milestones}
          tiers={board.tiers}
          allTickets={board.tickets}
          onClose={() => setTicketModal(null)}
          onCreated={refreshAll}
        />
      )}
      {selectedTicketKey && activeProject && board && (
        <CardDrawer
          projectSlug={activeProject.slug}
          ticketKey={selectedTicketKey}
          milestones={board.project_plan.milestones}
          tiers={board.tiers}
          allTickets={board.tickets}
          onSelectTicket={(key) => setSelectedTicketKey(key)}
          onClose={() => setSelectedTicketKey(null)}
          onUpdated={refreshAll}
          liveVersion={liveVersion}
          onViewInGraph={(key) => {
            setSelectedTicketKey(null);
            setFocusGraphTicketKey(key);
            setTab("graph");
          }}
        />
      )}
    </div>
  );
}
