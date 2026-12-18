import { useCallback, useEffect, useState } from "react";
import {
  BookOpen,
  ChevronDown,
  Cpu,
  FolderGit2,
  Kanban,
  Layers,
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
import { MatrixView } from "./views/MatrixView";
import { PlansView } from "./views/PlansView";
import { PlaybooksConnectView } from "./views/PlaybooksConnectView";

type TabId = "board" | "plans" | "matrix" | "playbooks";

export default function App() {
  const [dark, setDark] = useState(() => localStorage.getItem("the-ticket-theme") === "dark");
  const [tab, setTab] = useState<TabId>("board");
  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedSlug, setSelectedSlug] = useState<string | null>(
    () => localStorage.getItem("the-ticket-project")
  );
  const [board, setBoard] = useState<BoardData | null>(null);
  const [loading, setLoading] = useState(true);
  const [liveConnected, setLiveConnected] = useState(false);

  const [projectMenuOpen, setProjectMenuOpen] = useState(false);
  const [showNewProject, setShowNewProject] = useState(false);
  const [showNewPlan, setShowNewPlan] = useState(false);
  const [ticketModalPlan, setTicketModalPlan] = useState<Plan | null>(null);
  const [selectedTicketKey, setSelectedTicketKey] = useState<string | null>(null);

  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
    localStorage.setItem("the-ticket-theme", dark ? "dark" : "light");
  }, [dark]);

  const loadProjects = useCallback(async () => {
    const list = await api.listProjects();
    setProjects(list);
    setSelectedSlug((prev) => {
      if (prev && list.some((p) => p.slug === prev)) return prev;
      return list[0]?.slug ?? null;
    });
    setLoading(false);
  }, []);

  const loadBoard = useCallback(async (slug: string | null) => {
    if (!slug) {
      setBoard(null);
      return;
    }
    try {
      const data = await api.getBoard(slug);
      setBoard(data);
    } catch {
      setBoard(null);
    }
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
    }
  }, [selectedSlug, loadBoard]);

  // Live SSE subscription so CLI & MCP agent mutations update the board automatically
  useEffect(() => {
    if (!selectedSlug) {
      setLiveConnected(false);
      return;
    }
    const source = new EventSource(`/api/projects/${encodeURIComponent(selectedSlug)}/events/stream`);
    source.addEventListener("ready", () => setLiveConnected(true));
    source.addEventListener("board_update", () => {
      loadBoard(selectedSlug);
      loadProjects();
    });
    source.onerror = () => setLiveConnected(false);
    return () => {
      source.close();
      setLiveConnected(false);
    };
  }, [selectedSlug, loadBoard, loadProjects]);

  const activeProject = projects.find((p) => p.slug === selectedSlug) ?? null;

  function refreshAll() {
    loadProjects();
    if (selectedSlug) loadBoard(selectedSlug);
  }

  return (
    <div className="h-screen flex flex-col bg-[#f4f6f9] dark:bg-[#0b1120] text-slate-900 dark:text-slate-100 overflow-hidden">
      {/* Top Navigation Shell */}
      <header className="h-14 shrink-0 bg-white dark:bg-slate-900 border-b border-slate-200/90 dark:border-slate-800 px-4 flex items-center justify-between gap-3 z-30">
        {/* Left: Brand + Project Switcher */}
        <div className="flex items-center gap-3 min-w-0">
          <div className="flex items-center gap-2 shrink-0">
            <div className="h-8 w-8 rounded-xl bg-gradient-to-br from-indigo-600 to-violet-600 flex items-center justify-center text-white shadow-sm">
              <TicketIcon className="h-4 w-4" />
            </div>
            <div className="hidden sm:block">
              <div className="text-sm font-extrabold tracking-tight leading-none">the-ticket</div>
              <div className="flex items-center gap-1 mt-0.5 text-[10px] text-slate-400">
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    liveConnected ? "bg-emerald-500 animate-pulse" : "bg-slate-300 dark:bg-slate-700"
                  }`}
                />
                {liveConnected ? "Live Sync" : "Local Hub"}
              </div>
            </div>
          </div>

          <div className="h-6 w-px bg-slate-200 dark:bg-slate-800 hidden sm:block" />

          {/* Project Switcher Dropdown */}
          <div className="relative">
            <button
              onClick={() => setProjectMenuOpen((v) => !v)}
              className="inline-flex items-center gap-2 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-950 hover:border-indigo-400 px-3 py-1.5 text-xs font-semibold max-w-[230px]"
            >
              <FolderGit2 className="h-3.5 w-3.5 text-indigo-500 shrink-0" />
              <span className="truncate">
                {activeProject ? activeProject.name : "Select Project"}
              </span>
              <ChevronDown className="h-3.5 w-3.5 text-slate-400 shrink-0" />
            </button>

            {projectMenuOpen && (
              <div
                className="absolute left-0 mt-1.5 w-72 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-xl py-2 z-50"
                onMouseLeave={() => setProjectMenuOpen(false)}
              >
                <div className="px-3 py-1 text-[10px] font-bold uppercase tracking-wider text-slate-400">
                  Local Boards ({projects.length})
                </div>
                {projects.map((p) => (
                  <button
                    key={p.id}
                    onClick={() => {
                      setSelectedSlug(p.slug);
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

        {/* Center: 4 Clean View Tabs */}
        <nav className="flex items-center gap-1 rounded-xl bg-slate-100 dark:bg-slate-950 p-1">
          {(
            [
              { id: "board", label: "Board", icon: Kanban },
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
              onClick={() => setTab(item.id)}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-all ${
                tab === item.id
                  ? "bg-white dark:bg-slate-800 text-indigo-600 dark:text-indigo-300 shadow-2xs"
                  : "text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-200"
              }`}
            >
              <item.icon className="h-3.5 w-3.5" />
              <span className="hidden md:inline">{item.label}</span>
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
          {activeProject && (
            <button
              onClick={() => setShowNewPlan(true)}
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
      <main className={`flex-1 min-h-0 ${tab === "board" ? "overflow-hidden" : "overflow-y-auto"}`}>
        {loading ? (
          <div className="h-full flex items-center justify-center text-sm text-slate-400">
            Loading the-ticket hub...
          </div>
        ) : tab === "matrix" ? (
          <MatrixView onMatrixChanged={refreshAll} />
        ) : tab === "playbooks" ? (
          <PlaybooksConnectView project={activeProject} />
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
            board={board}
            onSelectTicket={(key) => setSelectedTicketKey(key)}
            onNewPlan={() => setShowNewPlan(true)}
            onAddTicketForPlan={(plan) => setTicketModalPlan(plan)}
            onRefresh={refreshAll}
          />
        ) : (
          <PlansView
            board={board}
            onSelectTicket={(key) => setSelectedTicketKey(key)}
            onNewPlan={() => setShowNewPlan(true)}
            onAddTicketForPlan={(plan) => setTicketModalPlan(plan)}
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
            setSelectedSlug(proj.slug);
          }}
        />
      )}
      {showNewPlan && activeProject && (
        <NewPlanModal
          projectSlug={activeProject.slug}
          onClose={() => setShowNewPlan(false)}
          onCreated={refreshAll}
        />
      )}
      {ticketModalPlan && activeProject && board && (
        <NewTicketModal
          projectSlug={activeProject.slug}
          plan={ticketModalPlan}
          tiers={board.tiers}
          allTickets={board.tickets}
          onClose={() => setTicketModalPlan(null)}
          onCreated={refreshAll}
        />
      )}
      {selectedTicketKey && activeProject && board && (
        <CardDrawer
          projectSlug={activeProject.slug}
          ticketKey={selectedTicketKey}
          tiers={board.tiers}
          allTickets={board.tickets}
          onSelectTicket={(key) => setSelectedTicketKey(key)}
          onClose={() => setSelectedTicketKey(null)}
          onUpdated={refreshAll}
        />
      )}
    </div>
  );
}
