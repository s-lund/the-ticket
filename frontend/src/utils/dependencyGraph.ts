import type { Ticket } from "../types";

export const NODE_W = 248;
export const NODE_H = 114;
export const COL_GAP = 92;
export const ROW_GAP = 22;
export const COMP_GAP = 44;
export const PADDING = 36;

export interface StageVisualMeta {
  status: Ticket["status"];
  label: string;
  accent: string;
  swatchClass: string;
  cardClass: string;
  pillClass: string;
}

export const STAGE_ORDER: Ticket["status"][] = [
  "draft",
  "ready",
  "in_dev",
  "rework",
  "ready_for_qa",
  "in_qa",
  "qa_passed",
  "done",
  "blocked_human",
];

export const STAGE_META: Record<Ticket["status"], StageVisualMeta> = {
  done: {
    status: "done",
    label: "Done",
    accent: "#10b981",
    swatchClass: "bg-emerald-500",
    cardClass:
      "bg-emerald-50/90 dark:bg-emerald-950/55 border-emerald-400/90 dark:border-emerald-700",
    pillClass:
      "bg-emerald-500 text-white border-emerald-600 dark:bg-emerald-600 dark:text-white dark:border-emerald-500",
  },
  qa_passed: {
    status: "qa_passed",
    label: "QA Passed",
    accent: "#14b8a6",
    swatchClass: "bg-teal-500",
    cardClass:
      "bg-teal-50/90 dark:bg-teal-950/45 border-teal-400/80 dark:border-teal-700",
    pillClass:
      "bg-teal-100 text-teal-800 border-teal-300 dark:bg-teal-900/70 dark:text-teal-200 dark:border-teal-700",
  },
  in_qa: {
    status: "in_qa",
    label: "In QA",
    accent: "#8b5cf6",
    swatchClass: "bg-violet-500",
    cardClass:
      "bg-violet-50/90 dark:bg-violet-950/45 border-violet-400/80 dark:border-violet-700",
    pillClass:
      "bg-violet-100 text-violet-800 border-violet-300 dark:bg-violet-900/70 dark:text-violet-200 dark:border-violet-700",
  },
  ready_for_qa: {
    status: "ready_for_qa",
    label: "Ready for QA",
    accent: "#a855f7",
    swatchClass: "bg-purple-500",
    cardClass:
      "bg-purple-50/85 dark:bg-purple-950/40 border-purple-300 dark:border-purple-700",
    pillClass:
      "bg-purple-100 text-purple-800 border-purple-300 dark:bg-purple-900/70 dark:text-purple-200 dark:border-purple-700",
  },
  in_dev: {
    status: "in_dev",
    label: "In Dev",
    accent: "#6366f1",
    swatchClass: "bg-indigo-500",
    cardClass:
      "bg-indigo-50/90 dark:bg-indigo-950/45 border-indigo-400/85 dark:border-indigo-700",
    pillClass:
      "bg-indigo-100 text-indigo-800 border-indigo-300 dark:bg-indigo-900/70 dark:text-indigo-200 dark:border-indigo-700",
  },
  rework: {
    status: "rework",
    label: "Rework",
    accent: "#f97316",
    swatchClass: "bg-orange-500",
    cardClass:
      "bg-orange-50/90 dark:bg-orange-950/45 border-orange-400/85 dark:border-orange-700",
    pillClass:
      "bg-orange-100 text-orange-800 border-orange-300 dark:bg-orange-900/70 dark:text-orange-200 dark:border-orange-700",
  },
  blocked_human: {
    status: "blocked_human",
    label: "Needs Human",
    accent: "#f43f5e",
    swatchClass: "bg-rose-500",
    cardClass:
      "bg-rose-50/90 dark:bg-rose-950/45 border-rose-400/85 dark:border-rose-700",
    pillClass:
      "bg-rose-100 text-rose-800 border-rose-300 dark:bg-rose-900/70 dark:text-rose-200 dark:border-rose-700",
  },
  ready: {
    status: "ready",
    label: "Ready",
    accent: "#0ea5e9",
    swatchClass: "bg-sky-500",
    cardClass:
      "bg-sky-50/80 dark:bg-sky-950/40 border-sky-300 dark:border-sky-700",
    pillClass:
      "bg-sky-100 text-sky-800 border-sky-300 dark:bg-sky-900/70 dark:text-sky-200 dark:border-sky-700",
  },
  draft: {
    status: "draft",
    label: "Draft",
    accent: "#94a3b8",
    swatchClass: "bg-slate-400",
    cardClass:
      "bg-slate-100/85 dark:bg-slate-900/75 border-slate-300 dark:border-slate-700 border-dashed",
    pillClass:
      "bg-slate-200/80 text-slate-700 border-slate-300 dark:bg-slate-800 dark:text-slate-300 dark:border-slate-700",
  },
};

export interface GraphNode {
  ticket: Ticket;
  x: number;
  y: number;
  layer: number;
  isStandalone: boolean;
  externalPreconditionCount: number;
}

export interface GraphEdge {
  id: string;
  fromId: string;
  toId: string;
  fromKey: string;
  toKey: string;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  path: string;
  satisfied: boolean;
  isBlocking: boolean;
}

export interface GraphLayout {
  nodes: GraphNode[];
  edges: GraphEdge[];
  width: number;
  height: number;
  connectedCount: number;
  standaloneCount: number;
  standaloneSectionY: number | null;
  maxLayer: number;
}

function compareTickets(a: Ticket, b: Ticket): number {
  const planCmp = (a.plan_key || "").localeCompare(b.plan_key || "", undefined, { numeric: true });
  if (planCmp !== 0) return planCmp;
  if (a.sort_order !== b.sort_order) return a.sort_order - b.sort_order;
  return a.key.localeCompare(b.key, undefined, { numeric: true });
}

export function computeDependencyLayout(
  tickets: Ticket[],
  options: { includeStandalone?: boolean } = {}
): GraphLayout {
  const includeStandalone = options.includeStandalone ?? true;
  const ticketById = new Map<string, Ticket>();
  for (const t of tickets) {
    ticketById.set(t.id, t);
  }

  // Directed edges: prerequisite -> dependent ticket
  const incoming = new Map<string, string[]>();
  const outgoing = new Map<string, string[]>();
  const externalCount = new Map<string, number>();

  for (const t of tickets) {
    incoming.set(t.id, []);
    outgoing.set(t.id, []);
    externalCount.set(t.id, 0);
  }

  const rawEdges: Array<{ fromId: string; toId: string }> = [];
  for (const t of tickets) {
    let ext = 0;
    for (const pre of t.preconditions) {
      if (ticketById.has(pre.id)) {
        incoming.get(t.id)!.push(pre.id);
        outgoing.get(pre.id)!.push(t.id);
        rawEdges.push({ fromId: pre.id, toId: t.id });
      } else {
        ext += 1;
      }
    }
    externalCount.set(t.id, ext);
  }

  const connectedTickets: Ticket[] = [];
  const standaloneTickets: Ticket[] = [];
  for (const t of tickets) {
    const hasEdges =
      (incoming.get(t.id)?.length || 0) > 0 || (outgoing.get(t.id)?.length || 0) > 0;
    if (hasEdges) {
      connectedTickets.push(t);
    } else {
      standaloneTickets.push(t);
    }
  }
  standaloneTickets.sort(compareTickets);

  // Split connectedTickets into weakly connected components
  const visited = new Set<string>();
  const components: Ticket[][] = [];
  for (const start of connectedTickets) {
    if (visited.has(start.id)) continue;
    const queue = [start.id];
    visited.add(start.id);
    const comp: Ticket[] = [];
    while (queue.length > 0) {
      const id = queue.shift()!;
      const t = ticketById.get(id);
      if (t) comp.push(t);
      for (const prev of incoming.get(id) || []) {
        if (!visited.has(prev)) {
          visited.add(prev);
          queue.push(prev);
        }
      }
      for (const nxt of outgoing.get(id) || []) {
        if (!visited.has(nxt)) {
          visited.add(nxt);
          queue.push(nxt);
        }
      }
    }
    comp.sort(compareTickets);
    components.push(comp);
  }

  components.sort((a, b) => {
    const pCmp = (a[0]?.plan_key || "").localeCompare(b[0]?.plan_key || "", undefined, {
      numeric: true,
    });
    if (pCmp !== 0) return pCmp;
    if (b.length !== a.length) return b.length - a.length;
    return compareTickets(a[0], b[0]);
  });

  const nodes: GraphNode[] = [];
  const nodeById = new Map<string, GraphNode>();
  let cursorY = PADDING;
  let globalMaxLayer = 0;

  for (const comp of components) {
    const compIds = new Set(comp.map((t) => t.id));
    const layerMemo = new Map<string, number>();
    const activeStack = new Set<string>();

    const computeLayer = (id: string): number => {
      const cached = layerMemo.get(id);
      if (cached !== undefined) return cached;
      if (activeStack.has(id)) return 0;
      activeStack.add(id);
      let maxPre = -1;
      for (const preId of incoming.get(id) || []) {
        if (compIds.has(preId)) {
          maxPre = Math.max(maxPre, computeLayer(preId));
        }
      }
      activeStack.delete(id);
      const layer = maxPre + 1;
      layerMemo.set(id, layer);
      return layer;
    };

    let compMaxLayer = 0;
    for (const t of comp) {
      const l = computeLayer(t.id);
      compMaxLayer = Math.max(compMaxLayer, l);
    }
    globalMaxLayer = Math.max(globalMaxLayer, compMaxLayer);

    const layers: Ticket[][] = Array.from({ length: compMaxLayer + 1 }, () => []);
    for (const t of comp) {
      layers[layerMemo.get(t.id) ?? 0].push(t);
    }
    for (const bucket of layers) {
      bucket.sort(compareTickets);
    }

    // 3 forward + backward barycenter sweeps to reduce edge crossings
    const posInLayer = () => {
      const m = new Map<string, number>();
      for (const bucket of layers) {
        bucket.forEach((t, idx) => m.set(t.id, idx));
      }
      return m;
    };

    for (let pass = 0; pass < 3; pass++) {
      // Forward sweep
      for (let l = 1; l <= compMaxLayer; l++) {
        const pos = posInLayer();
        layers[l].sort((a, b) => {
          const aPres = (incoming.get(a.id) || []).filter((id) => pos.has(id));
          const bPres = (incoming.get(b.id) || []).filter((id) => pos.has(id));
          const aAvg =
            aPres.length > 0
              ? aPres.reduce((sum, id) => sum + (pos.get(id) ?? 0), 0) / aPres.length
              : pos.get(a.id) ?? 0;
          const bAvg =
            bPres.length > 0
              ? bPres.reduce((sum, id) => sum + (pos.get(id) ?? 0), 0) / bPres.length
              : pos.get(b.id) ?? 0;
          if (Math.abs(aAvg - bAvg) > 0.001) return aAvg - bAvg;
          return compareTickets(a, b);
        });
      }
      // Backward sweep
      for (let l = compMaxLayer - 1; l >= 0; l--) {
        const pos = posInLayer();
        layers[l].sort((a, b) => {
          const aOuts = (outgoing.get(a.id) || []).filter((id) => pos.has(id));
          const bOuts = (outgoing.get(b.id) || []).filter((id) => pos.has(id));
          const aAvg =
            aOuts.length > 0
              ? aOuts.reduce((sum, id) => sum + (pos.get(id) ?? 0), 0) / aOuts.length
              : pos.get(a.id) ?? 0;
          const bAvg =
            bOuts.length > 0
              ? bOuts.reduce((sum, id) => sum + (pos.get(id) ?? 0), 0) / bOuts.length
              : pos.get(b.id) ?? 0;
          if (Math.abs(aAvg - bAvg) > 0.001) return aAvg - bAvg;
          return compareTickets(a, b);
        });
      }
    }

    let maxRows = 1;
    for (let l = 0; l <= compMaxLayer; l++) {
      maxRows = Math.max(maxRows, layers[l].length);
    }

    for (let l = 0; l <= compMaxLayer; l++) {
      const bucket = layers[l];
      // Vertically center smaller layers within the component block
      const blockH = bucket.length * NODE_H + Math.max(0, bucket.length - 1) * ROW_GAP;
      const totalH = maxRows * NODE_H + Math.max(0, maxRows - 1) * ROW_GAP;
      const topOffset = Math.round((totalH - blockH) / 2);
      bucket.forEach((t, rowIdx) => {
        const x = PADDING + l * (NODE_W + COL_GAP);
        const y = cursorY + topOffset + rowIdx * (NODE_H + ROW_GAP);
        const node: GraphNode = {
          ticket: t,
          x,
          y,
          layer: l,
          isStandalone: false,
          externalPreconditionCount: externalCount.get(t.id) || 0,
        };
        nodes.push(node);
        nodeById.set(t.id, node);
      });
    }

    cursorY += maxRows * NODE_H + Math.max(0, maxRows - 1) * ROW_GAP + COMP_GAP;
  }

  let standaloneSectionY: number | null = null;
  let maxRight =
    connectedTickets.length > 0
      ? PADDING + (globalMaxLayer + 1) * NODE_W + globalMaxLayer * COL_GAP + PADDING
      : PADDING * 2 + NODE_W;

  if (includeStandalone && standaloneTickets.length > 0) {
    standaloneSectionY = connectedTickets.length > 0 ? cursorY + 12 : PADDING + 28;
    const cols = Math.max(3, Math.min(4, Math.max(globalMaxLayer + 1, 3)));
    const gridTop = standaloneSectionY + 28;
    standaloneTickets.forEach((t, idx) => {
      const col = idx % cols;
      const row = Math.floor(idx / cols);
      const x = PADDING + col * (NODE_W + 24);
      const y = gridTop + row * (NODE_H + ROW_GAP);
      const node: GraphNode = {
        ticket: t,
        x,
        y,
        layer: 0,
        isStandalone: true,
        externalPreconditionCount: externalCount.get(t.id) || 0,
      };
      nodes.push(node);
      nodeById.set(t.id, node);
      maxRight = Math.max(maxRight, x + NODE_W + PADDING);
    });
    const totalRows = Math.ceil(standaloneTickets.length / cols);
    cursorY = gridTop + totalRows * NODE_H + Math.max(0, totalRows - 1) * ROW_GAP + PADDING;
  } else if (connectedTickets.length > 0) {
    cursorY = cursorY - COMP_GAP + PADDING;
  }

  const edges: GraphEdge[] = [];
  for (const raw of rawEdges) {
    const from = nodeById.get(raw.fromId);
    const to = nodeById.get(raw.toId);
    if (!from || !to) continue;
    const x1 = from.x + NODE_W;
    const y1 = from.y + NODE_H / 2;
    const x2 = to.x;
    const y2 = to.y + NODE_H / 2;
    const dx = Math.max(44, Math.abs(x2 - x1) * 0.5);

    let path: string;
    const span = to.layer - from.layer;
    if (span > 1 && Math.abs(y2 - y1) < 28) {
      // Gently arc long-span edges over intermediate nodes on the same row
      const bow = -38;
      path = `M ${x1} ${y1} C ${x1 + dx} ${y1 + bow}, ${x2 - dx} ${y2 + bow}, ${x2} ${y2}`;
    } else if (x2 <= x1) {
      // Fallback back-edge curve if a non-DAG order occurs
      const bow = -56;
      path = `M ${x1} ${y1} C ${x1 + 60} ${y1 + bow}, ${x2 - 60} ${y2 + bow}, ${x2} ${y2}`;
    } else {
      path = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
    }

    const satisfied = from.ticket.status === "done" || from.ticket.status === "qa_passed";
    const isBlocking = !satisfied && to.ticket.status !== "done";
    edges.push({
      id: `${raw.fromId}->${raw.toId}`,
      fromId: raw.fromId,
      toId: raw.toId,
      fromKey: from.ticket.key,
      toKey: to.ticket.key,
      x1,
      y1,
      x2,
      y2,
      path,
      satisfied,
      isBlocking,
    });
  }

  return {
    nodes,
    edges,
    width: Math.max(maxRight, 640),
    height: Math.max(cursorY, 320),
    connectedCount: connectedTickets.length,
    standaloneCount: standaloneTickets.length,
    standaloneSectionY,
    maxLayer: globalMaxLayer,
  };
}

export function getRelatedChain(
  targetId: string,
  edges: GraphEdge[]
): {
  upstreamIds: Set<string>;
  downstreamIds: Set<string>;
  highlightedEdgeIds: Set<string>;
} {
  const upstreamIds = new Set<string>();
  const downstreamIds = new Set<string>();
  const highlightedEdgeIds = new Set<string>();

  const upQueue = [targetId];
  while (upQueue.length > 0) {
    const cur = upQueue.shift()!;
    for (const edge of edges) {
      if (edge.toId === cur) {
        highlightedEdgeIds.add(edge.id);
        if (!upstreamIds.has(edge.fromId)) {
          upstreamIds.add(edge.fromId);
          upQueue.push(edge.fromId);
        }
      }
    }
  }

  const downQueue = [targetId];
  while (downQueue.length > 0) {
    const cur = downQueue.shift()!;
    for (const edge of edges) {
      if (edge.fromId === cur) {
        highlightedEdgeIds.add(edge.id);
        if (!downstreamIds.has(edge.toId)) {
          downstreamIds.add(edge.toId);
          downQueue.push(edge.toId);
        }
      }
    }
  }

  return { upstreamIds, downstreamIds, highlightedEdgeIds };
}
