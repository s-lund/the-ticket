import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  CheckCircle2,
  CheckSquare,
  Eye,
  EyeOff,
  GitBranch,
  Lock,
  Maximize2,
  Minus,
  Plus,
  Search,
  Sparkles,
} from "lucide-react";
import type { BoardData, Ticket } from "../types";
import { TierPill } from "../components/Badges";
import {
  computeDependencyLayout,
  getRelatedChain,
  NODE_H,
  NODE_W,
  PADDING,
  STAGE_META,
  STAGE_ORDER,
} from "../utils/dependencyGraph";

const LEGEND_CORE_STAGES: Ticket["status"][] = [
  "ready",
  "in_dev",
  "ready_for_qa",
  "in_qa",
  "qa_passed",
  "done",
];

export function DependencyGraphView({
  board,
  onSelectTicket,
  onNewPlan,
  recentlyUpdatedIds,
  focusTicketKey,
  onClearFocusTicket,
}: {
  board: BoardData;
  onSelectTicket: (ticketKey: string) => void;
  onNewPlan: () => void;
  recentlyUpdatedIds?: Record<string, number>;
  focusTicketKey?: string | null;
  onClearFocusTicket?: () => void;
}) {
  const [filterPlanId, setFilterPlanId] = useState<string>("ALL");
  const [search, setSearch] = useState("");
  const [showStandalone, setShowStandalone] = useState(true);
  const [activeStageFilter, setActiveStageFilter] = useState<Ticket["status"] | null>(null);
  const [hoveredTicketId, setHoveredTicketId] = useState<string | null>(null);
  const [highlightedTicketId, setHighlightedTicketId] = useState<string | null>(null);

  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [isPanning, setIsPanning] = useState(false);

  const viewportRef = useRef<HTMLDivElement | null>(null);
  const panStartRef = useRef<{ x: number; y: number; origX: number; origY: number } | null>(null);
  const fittedContextRef = useRef<string>("");

  const scopedTickets = useMemo(() => {
    const q = search.trim().toLowerCase();
    return board.tickets.filter((t) => {
      if (filterPlanId !== "ALL" && t.plan_id !== filterPlanId) return false;
      if (
        q &&
        !`${t.key} ${t.title} ${t.subplan_title || ""} ${t.plan_title || ""}`
          .toLowerCase()
          .includes(q)
      ) {
        return false;
      }
      return true;
    });
  }, [board.tickets, filterPlanId, search]);

  const layout = useMemo(
    () => computeDependencyLayout(scopedTickets, { includeStandalone: showStandalone }),
    [scopedTickets, showStandalone]
  );

  const stageCounts = useMemo(() => {
    const counts: Partial<Record<Ticket["status"], number>> = {};
    for (const t of scopedTickets) {
      counts[t.status] = (counts[t.status] ?? 0) + 1;
    }
    return counts;
  }, [scopedTickets]);

  const visibleLegendStages = useMemo(() => {
    const core = new Set<Ticket["status"]>(LEGEND_CORE_STAGES);
    return STAGE_ORDER.filter((st) => core.has(st) || (stageCounts[st] ?? 0) > 0);
  }, [stageCounts]);

  const activeFocusId = hoveredTicketId ?? highlightedTicketId;

  const relatedChain = useMemo(() => {
    if (!activeFocusId) return null;
    return getRelatedChain(activeFocusId, layout.edges);
  }, [activeFocusId, layout.edges]);

  const fitToView = useCallback(() => {
    const vp = viewportRef.current;
    if (!vp) return;
    const rect = vp.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;

    const padX = 28;
    const padY = 24;
    const scaleX = (rect.width - padX * 2) / Math.max(layout.width, 1);
    const scaleY = (rect.height - padY * 2) / Math.max(layout.height, 1);
    const nextZoom = Math.max(0.35, Math.min(1, scaleX, scaleY));
    const contentW = layout.width * nextZoom;
    const contentH = layout.height * nextZoom;
    const nextX = contentW < rect.width ? (rect.width - contentW) / 2 : padX;
    const nextY = contentH < rect.height ? Math.max(16, (rect.height - contentH) / 2) : padY;

    setZoom(nextZoom);
    setPan({ x: Math.round(nextX), y: Math.round(nextY) });
  }, [layout.width, layout.height]);

  // Auto-fit when switching project, plan filter, search, or standalone toggle (not on live ticket updates)
  useEffect(() => {
    const ctxKey = `${board.project.slug}::${filterPlanId}::${showStandalone}::${search.trim()}`;
    if (fittedContextRef.current !== ctxKey && layout.nodes.length > 0) {
      fittedContextRef.current = ctxKey;
      const raf = requestAnimationFrame(() => fitToView());
      return () => cancelAnimationFrame(raf);
    }
  }, [board.project.slug, filterPlanId, showStandalone, search, layout.nodes.length, fitToView]);

  // Focus & center a specific ticket when jumped from CardDrawer
  useEffect(() => {
    if (!focusTicketKey) return;
    const targetNode = layout.nodes.find((n) => n.ticket.key === focusTicketKey);
    const vp = viewportRef.current;
    if (targetNode && vp) {
      const rect = vp.getBoundingClientRect();
      const targetZoom = Math.max(zoom, 0.9);
      const centerX = targetNode.x + NODE_W / 2;
      const centerY = targetNode.y + NODE_H / 2;
      setZoom(targetZoom);
      setPan({
        x: Math.round(rect.width / 2 - centerX * targetZoom),
        y: Math.round(rect.height / 2 - centerY * targetZoom),
      });
      setHighlightedTicketId(targetNode.ticket.id);
      const timer = window.setTimeout(() => setHighlightedTicketId(null), 3200);
      onClearFocusTicket?.();
      return () => window.clearTimeout(timer);
    }
    onClearFocusTicket?.();
  }, [focusTicketKey, layout.nodes, onClearFocusTicket, zoom]);

  const adjustZoom = useCallback((delta: number) => {
    setZoom((prev) => {
      const next = Math.max(0.35, Math.min(1.6, Number((prev + delta).toFixed(2))));
      const vp = viewportRef.current;
      if (!vp) return next;
      const rect = vp.getBoundingClientRect();
      const cx = rect.width / 2;
      const cy = rect.height / 2;
      setPan((p) => ({
        x: Math.round(cx - ((cx - p.x) / prev) * next),
        y: Math.round(cy - ((cy - p.y) / prev) * next),
      }));
      return next;
    });
  }, []);

  function handleCanvasMouseDown(e: React.MouseEvent<HTMLDivElement>) {
    if (e.button !== 0) return;
    if ((e.target as HTMLElement).closest("[data-graph-node='true']")) return;
    setIsPanning(true);
    panStartRef.current = {
      x: e.clientX,
      y: e.clientY,
      origX: pan.x,
      origY: pan.y,
    };
  }

  function handleCanvasMouseMove(e: React.MouseEvent<HTMLDivElement>) {
    if (!isPanning || !panStartRef.current) return;
    const dx = e.clientX - panStartRef.current.x;
    const dy = e.clientY - panStartRef.current.y;
    setPan({ x: panStartRef.current.origX + dx, y: panStartRef.current.origY + dy });
  }

  function handleCanvasMouseUp() {
    setIsPanning(false);
    panStartRef.current = null;
  }

  function handleWheel(e: React.WheelEvent<HTMLDivElement>) {
    if (e.ctrlKey || e.metaKey) {
      e.preventDefault();
      adjustZoom(e.deltaY < 0 ? 0.1 : -0.1);
    } else {
      setPan((p) => ({ x: p.x - e.deltaX, y: p.y - e.deltaY }));
    }
  }

  return (
    <div className="flex flex-col h-full min-h-0 bg-slate-50 dark:bg-[#080d1a]">
      {/* Top Toolbar */}
      <div className="px-5 py-3 bg-white dark:bg-slate-900 border-b border-slate-200/90 dark:border-slate-800 shrink-0 space-y-2.5">
        <div className="flex items-center justify-between gap-3 flex-wrap">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="h-7 w-7 rounded-lg bg-indigo-50 dark:bg-indigo-950/70 text-indigo-600 dark:text-indigo-400 flex items-center justify-center shrink-0">
              <GitBranch className="h-4 w-4" />
            </div>
            <div>
              <h1 className="text-sm font-bold text-slate-900 dark:text-slate-100 leading-tight">
                Ticket Dependency Graph
              </h1>
              <p className="text-[11px] text-slate-500 dark:text-slate-400">
                {layout.connectedCount} linked · {layout.edges.length} dependencies ·{" "}
                {stageCounts.done ?? 0}/{scopedTickets.length} done
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2 flex-wrap">
            <select
              value={filterPlanId}
              onChange={(e) => setFilterPlanId(e.target.value)}
              aria-label="Filter dependency graph by plan"
              className="rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-950 px-3 py-1.5 text-xs font-medium text-slate-700 dark:text-slate-200 focus:outline-none focus:ring-2 focus:ring-indigo-500 max-w-[230px]"
            >
              <option value="ALL">All Plans ({board.plans.length})</option>
              {board.plans.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.key} · {p.title}
                </option>
              ))}
            </select>

            <div className="relative">
              <Search className="h-3.5 w-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
              <input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Filter tickets..."
                className="w-36 sm:w-44 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-950 pl-8 pr-3 py-1.5 text-xs focus:outline-none focus:ring-2 focus:ring-indigo-500"
              />
            </div>

            <button
              type="button"
              onClick={() => setShowStandalone((v) => !v)}
              className={`inline-flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs font-semibold transition-colors ${
                showStandalone
                  ? "border-indigo-200 dark:border-indigo-800 bg-indigo-50/70 dark:bg-indigo-950/50 text-indigo-700 dark:text-indigo-300"
                  : "border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-400"
              }`}
            >
              {showStandalone ? <Eye className="h-3.5 w-3.5" /> : <EyeOff className="h-3.5 w-3.5" />}
              <span>Independent ({layout.standaloneCount})</span>
            </button>

            <div className="inline-flex items-center rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-950 p-0.5 text-xs">
              <button
                type="button"
                onClick={() => adjustZoom(-0.15)}
                aria-label="Zoom out"
                className="rounded-lg p-1.5 text-slate-600 dark:text-slate-300 hover:bg-white dark:hover:bg-slate-800"
              >
                <Minus className="h-3.5 w-3.5" />
              </button>
              <span className="px-2 font-mono text-[11px] font-semibold text-slate-600 dark:text-slate-300 min-w-[44px] text-center">
                {Math.round(zoom * 100)}%
              </span>
              <button
                type="button"
                onClick={() => adjustZoom(0.15)}
                aria-label="Zoom in"
                className="rounded-lg p-1.5 text-slate-600 dark:text-slate-300 hover:bg-white dark:hover:bg-slate-800"
              >
                <Plus className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                onClick={fitToView}
                title="Fit graph to screen"
                className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-semibold text-slate-600 dark:text-slate-300 hover:bg-white dark:hover:bg-slate-800 border-l border-slate-200 dark:border-slate-800 ml-0.5"
              >
                <Maximize2 className="h-3 w-3" />
                Fit
              </button>
            </div>
          </div>
        </div>

        {/* Interactive Stage Color Legend + Edge Key */}
        <div className="flex items-center justify-between gap-3 flex-wrap pt-0.5">
          <div className="flex items-center gap-1.5 flex-wrap">
            <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400 mr-1">
              Stages:
            </span>
            {visibleLegendStages.map((status) => {
              const meta = STAGE_META[status];
              const count = stageCounts[status] ?? 0;
              const isActive = activeStageFilter === status;
              return (
                <button
                  key={status}
                  type="button"
                  onClick={() => setActiveStageFilter((prev) => (prev === status ? null : status))}
                  className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold transition-all ${
                    isActive
                      ? `${meta.pillClass} ring-2 ring-offset-1 ring-slate-400 dark:ring-slate-500`
                      : status === "done"
                      ? "bg-emerald-50 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300 border-emerald-300 dark:border-emerald-700 hover:bg-emerald-100"
                      : "bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:border-slate-300"
                  }`}
                >
                  <span className={`h-2 w-2 rounded-full ${meta.swatchClass}`} />
                  <span>{meta.label}</span>
                  <span className="font-mono text-[10px] opacity-75">{count}</span>
                </button>
              );
            })}
            {activeStageFilter && (
              <button
                type="button"
                onClick={() => setActiveStageFilter(null)}
                className="text-[11px] font-semibold text-indigo-600 dark:text-indigo-400 hover:underline px-1.5"
              >
                Clear stage highlight
              </button>
            )}
          </div>

          <div className="flex items-center gap-3 text-[11px] text-slate-500 dark:text-slate-400">
            <span className="inline-flex items-center gap-1.5">
              <span className="h-0.5 w-4 rounded-full bg-emerald-500" />
              <span>Precondition Met</span>
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="h-0.5 w-4 rounded-full bg-amber-500" />
              <span>Blocking</span>
            </span>
          </div>
        </div>
      </div>

      {/* Main Graph Viewport */}
      <div
        ref={viewportRef}
        onMouseDown={handleCanvasMouseDown}
        onMouseMove={handleCanvasMouseMove}
        onMouseUp={handleCanvasMouseUp}
        onMouseLeave={handleCanvasMouseUp}
        onWheel={handleWheel}
        className={`flex-1 min-h-0 relative overflow-hidden graph-dot-grid select-none ${
          isPanning ? "cursor-grabbing" : "cursor-grab"
        }`}
      >
        {board.tickets.length === 0 ? (
          <div className="h-full flex items-center justify-center p-6">
            <div className="max-w-md rounded-2xl border border-dashed border-slate-300 dark:border-slate-700 bg-white/90 dark:bg-slate-900/90 p-8 text-center space-y-3">
              <GitBranch className="h-8 w-8 text-indigo-400 mx-auto" />
              <div className="text-sm font-bold text-slate-800 dark:text-slate-100">
                No tickets on this project yet
              </div>
              <p className="text-xs text-slate-500 dark:text-slate-400 leading-relaxed">
                Create a Plan and decompose it into tickets with preconditions to visualize the live
                dependency DAG here.
              </p>
              <button
                type="button"
                onClick={onNewPlan}
                className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 px-4 py-2 text-xs font-semibold text-white"
              >
                <Plus className="h-3.5 w-3.5" /> New Plan / Idea
              </button>
            </div>
          </div>
        ) : layout.nodes.length === 0 ? (
          <div className="h-full flex items-center justify-center p-6">
            <div className="max-w-md rounded-2xl border border-dashed border-slate-300 dark:border-slate-700 bg-white/90 dark:bg-slate-900/90 p-6 text-center space-y-2">
              <div className="text-sm font-semibold text-slate-800 dark:text-slate-100">
                No tickets match the current view
              </div>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                {!showStandalone && layout.standaloneCount > 0
                  ? `${layout.standaloneCount} independent ticket(s) are hidden. Enable "Independent" to view them.`
                  : "Adjust the plan filter or search query."}
              </p>
              {!showStandalone && layout.standaloneCount > 0 && (
                <button
                  type="button"
                  onClick={() => setShowStandalone(true)}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 px-3.5 py-1.5 text-xs font-semibold text-white"
                >
                  <Eye className="h-3.5 w-3.5" /> Show Independent Tickets
                </button>
              )}
            </div>
          </div>
        ) : (
          <div
            style={{
              width: layout.width,
              height: layout.height,
              transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})`,
              transformOrigin: "0 0",
            }}
            className="relative will-change-transform"
          >
            {/* SVG Edges Layer */}
            <svg
              width={layout.width}
              height={layout.height}
              className="absolute inset-0 pointer-events-none overflow-visible"
            >
              <defs>
                <marker
                  id="arrow-met"
                  viewBox="0 0 10 10"
                  refX="8.5"
                  refY="5"
                  markerWidth="6.5"
                  markerHeight="6.5"
                  orient="auto-start-reverse"
                >
                  <path d="M 0 1.5 L 8.5 5 L 0 8.5 z" fill="#10b981" />
                </marker>
                <marker
                  id="arrow-blocking"
                  viewBox="0 0 10 10"
                  refX="8.5"
                  refY="5"
                  markerWidth="6.5"
                  markerHeight="6.5"
                  orient="auto-start-reverse"
                >
                  <path d="M 0 1.5 L 8.5 5 L 0 8.5 z" fill="#f59e0b" />
                </marker>
                <marker
                  id="arrow-highlight"
                  viewBox="0 0 10 10"
                  refX="8.5"
                  refY="5"
                  markerWidth="7"
                  markerHeight="7"
                  orient="auto-start-reverse"
                >
                  <path d="M 0 1.5 L 8.5 5 L 0 8.5 z" fill="#6366f1" />
                </marker>
                <marker
                  id="arrow-dimmed"
                  viewBox="0 0 10 10"
                  refX="8.5"
                  refY="5"
                  markerWidth="6"
                  markerHeight="6"
                  orient="auto-start-reverse"
                >
                  <path d="M 0 1.5 L 8.5 5 L 0 8.5 z" fill="#94a3b8" />
                </marker>
              </defs>

              {layout.edges.map((edge) => {
                const isChainHighlighted = relatedChain?.highlightedEdgeIds.has(edge.id) ?? false;
                const dimmedByChain = Boolean(relatedChain) && !isChainHighlighted;
                const dimmedByStage = Boolean(activeStageFilter) && !isChainHighlighted;
                const dimmed = dimmedByChain || dimmedByStage;

                const stroke = isChainHighlighted
                  ? edge.satisfied
                    ? "#10b981"
                    : "#6366f1"
                  : dimmed
                  ? "#94a3b8"
                  : edge.satisfied
                  ? "#10b981"
                  : "#f59e0b";

                const markerEnd = isChainHighlighted
                  ? edge.satisfied
                    ? "url(#arrow-met)"
                    : "url(#arrow-highlight)"
                  : dimmed
                  ? "url(#arrow-dimmed)"
                  : edge.satisfied
                  ? "url(#arrow-met)"
                  : "url(#arrow-blocking)";

                return (
                  <path
                    key={edge.id}
                    d={edge.path}
                    fill="none"
                    stroke={stroke}
                    strokeWidth={isChainHighlighted ? 3 : 2}
                    strokeDasharray={edge.isBlocking && !isChainHighlighted ? "6 4" : undefined}
                    strokeOpacity={dimmed ? 0.22 : isChainHighlighted ? 0.98 : 0.78}
                    markerEnd={markerEnd}
                    className="transition-all duration-200"
                  />
                );
              })}
            </svg>

            {/* Standalone Section Divider */}
            {layout.standaloneSectionY !== null && (
              <div
                style={{
                  left: PADDING,
                  top: layout.standaloneSectionY - 10,
                  width: Math.max(layout.width - PADDING * 2, 320),
                }}
                className="absolute flex items-center gap-3 pointer-events-none"
              >
                <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400 dark:text-slate-500 whitespace-nowrap">
                  Independent Tickets (no dependencies)
                </span>
                <div className="h-px flex-1 bg-slate-200/90 dark:bg-slate-800" />
              </div>
            )}

            {/* Ticket Nodes */}
            {layout.nodes.map((node) => {
              const t = node.ticket;
              const stage = STAGE_META[t.status] || STAGE_META.ready;
              const isLiveUpdated = Boolean(recentlyUpdatedIds?.[t.id]);
              const isHovered = activeFocusId === t.id;
              const isRelated =
                Boolean(relatedChain) &&
                (isHovered ||
                  relatedChain!.upstreamIds.has(t.id) ||
                  relatedChain!.downstreamIds.has(t.id));
              const matchesStage = !activeStageFilter || t.status === activeStageFilter;
              const isDimmed =
                (Boolean(relatedChain) && !isRelated) ||
                (Boolean(activeStageFilter) && !matchesStage && !isRelated);

              return (
                <button
                  key={t.id}
                  type="button"
                  data-graph-node="true"
                  data-ticket-key={t.key}
                  data-ticket-status={t.status}
                  onMouseEnter={() => setHoveredTicketId(t.id)}
                  onMouseLeave={() => setHoveredTicketId((prev) => (prev === t.id ? null : prev))}
                  onClick={() => onSelectTicket(t.key)}
                  style={{
                    left: node.x,
                    top: node.y,
                    width: NODE_W,
                    height: NODE_H,
                  }}
                  className={`absolute text-left rounded-xl border shadow-xs hover:shadow-md transition-all duration-200 overflow-hidden flex cursor-pointer ${
                    stage.cardClass
                  } ${isLiveUpdated ? "live-flash-ring" : ""} ${
                    isHovered
                      ? "ring-2 ring-indigo-500 shadow-lg -translate-y-0.5 z-20"
                      : isRelated
                      ? "ring-2 ring-indigo-400/70 z-10"
                      : ""
                  } ${isDimmed ? "opacity-30" : "opacity-100"}`}
                >
                  {/* Stage Color Accent Rail (Green for Done) */}
                  <div
                    className="w-1.5 shrink-0 h-full"
                    style={{ backgroundColor: stage.accent }}
                  />

                  <div className="flex-1 min-w-0 p-2.5 flex flex-col justify-between">
                    {/* Header: Key + Stage Pill + Tier */}
                    <div className="flex items-center justify-between gap-1.5">
                      <div className="flex items-center gap-1.5 min-w-0">
                        <span className="font-mono text-[11px] font-bold text-slate-800 dark:text-slate-100 shrink-0">
                          {t.key}
                        </span>
                        <span
                          className={`inline-flex items-center gap-1 rounded-full border px-1.5 py-0.2 text-[10px] font-bold leading-tight whitespace-nowrap ${stage.pillClass}`}
                        >
                          {t.status === "done" && <CheckCircle2 className="h-2.5 w-2.5" />}
                          {stage.label}
                        </span>
                      </div>
                      <TierPill
                        code={t.tier.code}
                        name={t.tier.name}
                        color={t.tier.color}
                        escalated={t.escalated}
                        initialCode={t.initial_tier_code}
                        compact
                      />
                    </div>

                    {/* Title */}
                    <div className="text-xs font-semibold text-slate-900 dark:text-slate-100 leading-snug line-clamp-2">
                      {t.title}
                    </div>

                    {/* Footer: Criteria + Active Worker / Blocker */}
                    <div className="flex items-center justify-between gap-2 text-[10px] pt-0.5">
                      <span
                        className={`inline-flex items-center gap-1 font-mono ${
                          t.all_acceptance_criteria_checked
                            ? "text-emerald-700 dark:text-emerald-300 font-semibold"
                            : "text-slate-500 dark:text-slate-400"
                        }`}
                      >
                        <CheckSquare className="h-3 w-3" />
                        {t.acceptance_criteria_checked}/{t.acceptance_criteria_total}
                      </span>

                      {t.active_lease ? (
                        <span className="inline-flex items-center gap-1 rounded-md bg-indigo-600/10 dark:bg-indigo-400/15 text-indigo-700 dark:text-indigo-300 px-1.5 py-0.5 font-semibold truncate max-w-[140px]">
                          <span className="h-1.5 w-1.5 rounded-full bg-indigo-500 animate-pulse shrink-0" />
                          <span className="truncate">
                            {t.active_lease.worker_label ||
                              t.active_lease.reported_model ||
                              t.active_lease.tier_code ||
                              "Working"}
                          </span>
                        </span>
                      ) : t.is_blocked && t.status !== "done" ? (
                        <span className="inline-flex items-center gap-1 rounded-md bg-amber-100/90 dark:bg-amber-950/70 text-amber-800 dark:text-amber-300 px-1.5 py-0.5 font-semibold shrink-0">
                          <Lock className="h-2.5 w-2.5" />
                          Blocked ({t.blockers.length})
                        </span>
                      ) : node.externalPreconditionCount > 0 ? (
                        <span className="inline-flex items-center gap-1 text-slate-400 dark:text-slate-500 font-mono">
                          +{node.externalPreconditionCount} hidden dep
                        </span>
                      ) : t.kind === "alignment_fix" ? (
                        <span className="inline-flex items-center gap-0.5 text-violet-600 dark:text-violet-300 font-semibold">
                          <Sparkles className="h-2.5 w-2.5" /> Fix
                        </span>
                      ) : (
                        <span className="text-slate-400 dark:text-slate-500 font-mono truncate">
                          {t.subplan_key || t.plan_key || ""}
                        </span>
                      )}
                    </div>
                  </div>
                </button>
              );
            })}
          </div>
        )}

        {/* Bottom-right helpful interaction hint */}
        {layout.nodes.length > 0 && (
          <div className="pointer-events-none absolute bottom-3 right-4 rounded-xl bg-white/85 dark:bg-slate-900/85 backdrop-blur-xs border border-slate-200/80 dark:border-slate-800 px-3 py-1.5 text-[10px] text-slate-500 dark:text-slate-400 shadow-xs">
            Drag to pan · Ctrl+Scroll to zoom · Hover node to trace chain · Click node for details
          </div>
        )}
      </div>
    </div>
  );
}
