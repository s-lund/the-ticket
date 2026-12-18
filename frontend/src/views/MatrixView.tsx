import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, Check, Cpu, Plus, RotateCcw, Save, Search, Trash2, X } from "lucide-react";
import { api } from "../api";
import type { CapabilityTier, ModelCategory, ModelMapping, UnmappedSighting } from "../types";
import { TierPill } from "../components/Badges";

const GRID_EFFORTS = ["low", "medium", "high", "xhigh", "max"] as const;

type CategoryFilter = "all" | ModelCategory;

const CATEGORY_META: Record<ModelCategory, { label: string; badgeClass: string }> = {
  proprietary: {
    label: "Proprietary",
    badgeClass:
      "bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 border border-slate-200/80 dark:border-slate-700",
  },
  open_source: {
    label: "Open Weights",
    badgeClass:
      "bg-emerald-50 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300 border border-emerald-200/80 dark:border-emerald-800",
  },
  custom: {
    label: "Custom",
    badgeClass:
      "bg-indigo-50 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-300 border border-indigo-200/80 dark:border-indigo-800",
  },
};

export function MatrixView({ onMatrixChanged }: { onMatrixChanged: () => void }) {
  const [tiers, setTiers] = useState<CapabilityTier[]>([]);
  const [mappings, setMappings] = useState<ModelMapping[]>([]);
  const [sightings, setSightings] = useState<UnmappedSighting[]>([]);
  const [sightingTiers, setSightingTiers] = useState<Record<string, string>>({});
  const [categoryFilter, setCategoryFilter] = useState<CategoryFilter>("all");
  const [searchQuery, setSearchQuery] = useState("");
  const [confirmReset, setConfirmReset] = useState(false);
  const [newName, setNewName] = useState("");
  const [newPattern, setNewPattern] = useState("");
  const [newCategory, setNewCategory] = useState<ModelCategory>("open_source");
  const [newEffort, setNewEffort] = useState<string>("medium");
  const [newTier, setNewTier] = useState("T2");
  const [editingCell, setEditingCell] = useState<string | null>(null);
  const [tierDrafts, setTierDrafts] = useState<Record<string, string>>({});
  const [savedNotice, setSavedNotice] = useState<string | null>(null);
  const [errorNotice, setErrorNotice] = useState<string | null>(null);

  async function load() {
    const [t, m, s] = await Promise.all([api.listTiers(), api.listMatrix(), api.listSightings()]);
    setTiers(t);
    setMappings(m);
    setSightings(s);
    const drafts: Record<string, string> = {};
    for (const tier of t) drafts[tier.code] = tier.sizing_guidance;
    setTierDrafts(drafts);
  }

  useEffect(() => {
    load();
  }, []);

  // Dismiss inline tier picker (or reset confirmation) on Escape or clicking outside
  useEffect(() => {
    if (!editingCell && !confirmReset) return;

    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setEditingCell(null);
        setConfirmReset(false);
      }
    }

    function handlePointerDown(e: MouseEvent) {
      const target = e.target as HTMLElement | null;
      if (!target) return;
      if (editingCell && !target.closest("[data-matrix-editor]") && !target.closest("[data-matrix-cell-trigger]")) {
        setEditingCell(null);
      }
      if (confirmReset && !target.closest("[data-matrix-reset]")) {
        setConfirmReset(false);
      }
    }

    document.addEventListener("keydown", handleKeyDown);
    document.addEventListener("mousedown", handlePointerDown);
    return () => {
      document.removeEventListener("keydown", handleKeyDown);
      document.removeEventListener("mousedown", handlePointerDown);
    };
  }, [editingCell, confirmReset]);

  // Group rows by model_pattern
  const allRows = useMemo(() => {
    const byPattern = new Map<
      string,
      {
        model_pattern: string;
        display_name: string;
        category: ModelCategory;
        priority: number;
        byEffort: Record<string, ModelMapping>;
      }
    >();
    for (const m of mappings) {
      if (!byPattern.has(m.model_pattern)) {
        byPattern.set(m.model_pattern, {
          model_pattern: m.model_pattern,
          display_name: m.display_name,
          category: (m.category as ModelCategory) || "custom",
          priority: m.priority,
          byEffort: {},
        });
      }
      byPattern.get(m.model_pattern)!.byEffort[m.effort_level] = m;
    }
    const categoryOrder: Record<ModelCategory, number> = {
      proprietary: 0,
      open_source: 1,
      custom: 2,
    };
    return Array.from(byPattern.values()).sort((a, b) => {
      const catDiff = categoryOrder[a.category] - categoryOrder[b.category];
      if (catDiff !== 0) return catDiff;
      return a.display_name.localeCompare(b.display_name);
    });
  }, [mappings]);

  const categoryCounts = useMemo(() => {
    const counts: Record<CategoryFilter, number> = {
      all: allRows.length,
      proprietary: 0,
      open_source: 0,
      custom: 0,
    };
    for (const r of allRows) {
      counts[r.category] = (counts[r.category] || 0) + 1;
    }
    return counts;
  }, [allRows]);

  const rows = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return allRows.filter((r) => {
      if (categoryFilter !== "all" && r.category !== categoryFilter) return false;
      if (!q) return true;
      return (
        r.display_name.toLowerCase().includes(q) || r.model_pattern.toLowerCase().includes(q)
      );
    });
  }, [allRows, categoryFilter, searchQuery]);

  function flash(msg: string) {
    setErrorNotice(null);
    setSavedNotice(msg);
    setTimeout(() => setSavedNotice(null), 2200);
  }

  function flashError(err: unknown) {
    setSavedNotice(null);
    const msg = err instanceof Error ? err.message : "Failed to save change";
    setErrorNotice(msg);
    setTimeout(() => setErrorNotice(null), 3500);
  }

  async function setCellTier(
    modelPattern: string,
    displayName: string,
    effort: string,
    tierCode: string,
    priority = 100,
    category: ModelCategory = "custom",
    currentTierCode?: string
  ) {
    if (currentTierCode && currentTierCode === tierCode) {
      setEditingCell(null);
      return;
    }
    setEditingCell(null);
    try {
      await api.upsertMatrix({
        model_pattern: modelPattern,
        display_name: displayName,
        effort_level: effort,
        tier_code: tierCode,
        priority,
        category,
      });
      await load();
      onMatrixChanged();
      flash(`Mapped ${displayName} (${effort}) -> ${tierCode}`);
    } catch (err) {
      flashError(err);
    }
  }

  async function clearCell(mappingId: string) {
    setEditingCell(null);
    try {
      await api.deleteMatrix(mappingId);
      await load();
      onMatrixChanged();
    } catch (err) {
      flashError(err);
    }
  }

  async function addModelRow(e: React.FormEvent) {
    e.preventDefault();
    if (!newPattern.trim()) return;
    await api.upsertMatrix({
      model_pattern: newPattern.trim(),
      display_name: newName.trim() || newPattern.trim(),
      effort_level: newEffort,
      tier_code: newTier,
      priority: 110,
      category: newCategory,
    });
    setNewName("");
    setNewPattern("");
    await load();
    onMatrixChanged();
    flash("Added model capability mapping");
  }

  async function handleResetDefaults(replaceAll: boolean) {
    await api.resetMatrix(replaceAll);
    setConfirmReset(false);
    setEditingCell(null);
    await load();
    onMatrixChanged();
    flash(replaceAll ? "Reset matrix to built-in defaults" : "Merged latest built-in defaults");
  }

  async function resolveSighting(s: UnmappedSighting) {
    const tierCode = sightingTiers[s.id] || "T2";
    await api.resolveSighting(s.id, { tier_code: tierCode });
    await load();
    onMatrixChanged();
    flash(`Assigned ${s.reported_model} (${s.reported_effort}) -> ${tierCode}`);
  }

  async function saveTierGuidance(tier: CapabilityTier) {
    await api.updateTier(tier.code, { sizing_guidance: tierDrafts[tier.code] ?? tier.sizing_guidance });
    await load();
    flash(`Saved sizing guidance for ${tier.code} ${tier.name}`);
  }

  return (
    <div className="max-w-6xl mx-auto px-6 py-6 space-y-6">
      <div className="flex items-start justify-between gap-4 flex-wrap">
        <div>
          <h1 className="text-xl font-bold text-slate-900 dark:text-slate-100 flex items-center gap-2">
            <Cpu className="h-5 w-5 text-indigo-500" />
            (Model, Thinking Effort) Capability Matrix
          </h1>
          <p className="text-xs text-slate-500 dark:text-slate-400 mt-1 max-w-2xl">
            Rows match version-agnostic <strong>model classes</strong> (e.g.{" "}
            <code className="font-mono">gpt-*-astra*</code>, <code className="font-mono">claude-opus*</code>,{" "}
            <code className="font-mono">deepseek-v*</code>) so newer releases work automatically, while provider prefixes
            like <code className="font-mono">deepseek/</code> or <code className="font-mono">anthropic/</code> strip
            cleanly. Click any cell to adjust its tier, or add version-pinned overrides below.
          </p>
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          {savedNotice && (
            <div className="inline-flex items-center gap-1.5 rounded-full bg-emerald-100 dark:bg-emerald-950 text-emerald-700 dark:text-emerald-300 px-3 py-1.5 text-xs font-semibold">
              <Check className="h-3.5 w-3.5" /> {savedNotice}
            </div>
          )}
          {errorNotice && (
            <div className="inline-flex items-center gap-1.5 rounded-full bg-rose-100 dark:bg-rose-950 text-rose-700 dark:text-rose-300 px-3 py-1.5 text-xs font-semibold">
              <AlertTriangle className="h-3.5 w-3.5" /> {errorNotice}
            </div>
          )}
          {confirmReset ? (
            <div
              data-matrix-reset="true"
              className="inline-flex items-center gap-1.5 rounded-xl bg-slate-100 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 p-1 text-xs"
            >
              <button
                onClick={() => handleResetDefaults(false)}
                className="rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white px-2.5 py-1 font-semibold"
                title="Add/update default models while keeping your custom rows"
              >
                Sync Defaults
              </button>
              <button
                onClick={() => handleResetDefaults(true)}
                className="rounded-lg bg-rose-600 hover:bg-rose-500 text-white px-2.5 py-1 font-semibold"
                title="Replace entire table with built-in defaults"
              >
                Replace All
              </button>
              <button
                onClick={() => setConfirmReset(false)}
                className="rounded-lg px-2 py-1 text-slate-500 hover:text-slate-800 dark:hover:text-slate-200 font-medium"
              >
                Cancel
              </button>
            </div>
          ) : (
            <button
              onClick={() => setConfirmReset(true)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 hover:bg-slate-50 dark:hover:bg-slate-800 px-3 py-1.5 text-xs font-semibold text-slate-600 dark:text-slate-300"
            >
              <RotateCcw className="h-3.5 w-3.5" /> Reset Defaults
            </button>
          )}
        </div>
      </div>

      {/* Unmapped Sightings Alert Banner */}
      {sightings.length > 0 && (
        <div className="rounded-2xl bg-amber-50 dark:bg-amber-950/40 border border-amber-200 dark:border-amber-800 p-4 space-y-3">
          <div className="flex items-center gap-2 text-sm font-bold text-amber-900 dark:text-amber-200">
            <AlertTriangle className="h-4 w-4 text-amber-500" />
            Unmapped (Model, Effort) Pairs Spotted ({sightings.length})
          </div>
          <div className="space-y-2">
            {sightings.map((s) => (
              <div
                key={s.id}
                className="flex items-center justify-between gap-3 flex-wrap rounded-xl bg-white dark:bg-slate-900 border border-amber-200/80 dark:border-amber-900 px-3.5 py-2.5"
              >
                <div className="text-xs">
                  <span className="font-mono font-bold text-slate-800 dark:text-slate-100">{s.reported_model}</span>
                  <span className="mx-1.5 text-slate-400">@</span>
                  <span className="font-mono px-1.5 py-0.5 rounded bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300">
                    {s.reported_effort}
                  </span>
                  {s.harness && <span className="ml-2 text-slate-400">via {s.harness}</span>}
                  <span className="ml-2 text-slate-400">({s.hit_count}×)</span>
                </div>
                <div className="flex items-center gap-2">
                  <select
                    value={sightingTiers[s.id] || "T2"}
                    onChange={(e) => setSightingTiers((prev) => ({ ...prev, [s.id]: e.target.value }))}
                    className="rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-2.5 py-1 text-xs"
                  >
                    {tiers.map((t) => (
                      <option key={t.code} value={t.code}>
                        {t.code} · {t.name}
                      </option>
                    ))}
                  </select>
                  <button
                    onClick={() => resolveSighting(s)}
                    className="rounded-lg bg-amber-600 hover:bg-amber-500 text-white px-3 py-1 text-xs font-semibold"
                  >
                    Assign Tier
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Interactive Model x Effort Grid */}
      <div className="rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-xs overflow-hidden">
        {/* Filter & Search Toolbar */}
        <div className="px-4 py-3 border-b border-slate-200 dark:border-slate-800 bg-slate-50/50 dark:bg-slate-950/40 flex items-center justify-between gap-3 flex-wrap">
          <div className="flex items-center gap-1.5 flex-wrap">
            {(
              [
                { id: "all", label: "All Models" },
                { id: "proprietary", label: "Proprietary" },
                { id: "open_source", label: "Open Weights" },
                ...(categoryCounts.custom > 0 ? [{ id: "custom" as const, label: "Custom" }] : []),
              ] as { id: CategoryFilter; label: string }[]
            ).map((f) => (
              <button
                key={f.id}
                onClick={() => setCategoryFilter(f.id)}
                className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-semibold transition-colors ${
                  categoryFilter === f.id
                    ? "bg-indigo-600 text-white shadow-2xs"
                    : "bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-300 border border-slate-200 dark:border-slate-700 hover:border-indigo-400"
                }`}
              >
                {f.label}
                <span
                  className={`text-[10px] font-mono px-1.5 py-0.2 rounded-full ${
                    categoryFilter === f.id
                      ? "bg-white/20 text-white"
                      : "bg-slate-100 dark:bg-slate-800 text-slate-500 dark:text-slate-400"
                  }`}
                >
                  {categoryCounts[f.id]}
                </span>
              </button>
            ))}
          </div>
          <div className="relative min-w-[200px] flex-1 max-w-xs">
            <Search className="h-3.5 w-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Filter model classes or patterns..."
              className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 pl-8 pr-3 py-1.5 text-xs focus:outline-none focus:ring-2 focus:ring-indigo-500"
            />
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-200 dark:border-slate-800 bg-slate-50/80 dark:bg-slate-950/60">
                <th className="py-3 px-4 text-xs font-bold uppercase tracking-wider text-slate-500">
                  Model Class / Pattern
                </th>
                {GRID_EFFORTS.map((eff) => (
                  <th
                    key={eff}
                    className="py-3 px-3 text-center text-xs font-bold uppercase tracking-wider text-slate-500 font-mono"
                  >
                    {eff}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800/80">
              {rows.length === 0 ? (
                <tr>
                  <td colSpan={GRID_EFFORTS.length + 1} className="py-8 text-center text-xs text-slate-400">
                    No models match the current filter.
                  </td>
                </tr>
              ) : (
                rows.map((row) => {
                  const catMeta = CATEGORY_META[row.category] ?? CATEGORY_META.custom;
                  return (
                    <tr key={row.model_pattern} className="hover:bg-slate-50/50 dark:hover:bg-slate-800/30">
                      <td className="py-3 px-4">
                        <div className="flex items-center gap-2 flex-wrap">
                          <span className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                            {row.display_name}
                          </span>
                          <span
                            className={`inline-flex items-center rounded-full px-2 py-0.5 text-[10px] font-semibold ${catMeta.badgeClass}`}
                          >
                            {catMeta.label}
                          </span>
                        </div>
                        <code className="text-[11px] text-slate-400">{row.model_pattern}</code>
                      </td>
                      {GRID_EFFORTS.map((eff) => {
                        const cellKey = `${row.model_pattern}::${eff}`;
                        const entry = row.byEffort[eff];
                        const isOpen = editingCell === cellKey;
                        return (
                          <td key={eff} className="py-2.5 px-2 text-center relative">
                            {isOpen ? (
                              <div
                                data-matrix-editor="true"
                                className="inline-flex items-center gap-1 rounded-xl bg-slate-100 dark:bg-slate-800 p-1 shadow-md border border-slate-200/80 dark:border-slate-700"
                              >
                                {tiers.map((t) => {
                                  const isSelected = entry?.tier_code === t.code;
                                  return (
                                    <button
                                      key={t.code}
                                      type="button"
                                      onClick={() =>
                                        setCellTier(
                                          row.model_pattern,
                                          row.display_name,
                                          eff,
                                          t.code,
                                          row.priority,
                                          row.category,
                                          entry?.tier_code
                                        )
                                      }
                                      className={`rounded-lg px-2 py-1 text-[11px] font-bold text-white hover:opacity-90 ${
                                        isSelected ? "ring-2 ring-slate-900/40 dark:ring-white/70" : ""
                                      }`}
                                      style={{ backgroundColor: t.color }}
                                      title={
                                        isSelected
                                          ? `${t.code} ${t.name} (current — click to keep)`
                                          : `Set to ${t.code} ${t.name}`
                                      }
                                    >
                                      {t.code}
                                    </button>
                                  );
                                })}
                                {entry && (
                                  <button
                                    type="button"
                                    onClick={() => clearCell(entry.id)}
                                    className="rounded-lg p-1 text-slate-400 hover:text-rose-500"
                                    title="Remove mapping"
                                    aria-label="Remove mapping"
                                  >
                                    <Trash2 className="h-3.5 w-3.5" />
                                  </button>
                                )}
                                <button
                                  type="button"
                                  onClick={() => setEditingCell(null)}
                                  className="rounded-lg p-1 text-slate-400 hover:text-slate-700 dark:hover:text-slate-200"
                                  title="Cancel (Esc)"
                                  aria-label="Cancel editing"
                                >
                                  <X className="h-3.5 w-3.5" />
                                </button>
                              </div>
                            ) : entry ? (
                              <button
                                type="button"
                                data-matrix-cell-trigger="true"
                                onClick={() => setEditingCell(cellKey)}
                                className="hover:scale-105 transition-transform"
                                title={entry.notes ? `${entry.notes} (click to change)` : "Click to change tier"}
                              >
                                <TierPill code={entry.tier_code} name={entry.tier_name} color={entry.tier_color} />
                              </button>
                            ) : (
                              <button
                                type="button"
                                data-matrix-cell-trigger="true"
                                onClick={() => setEditingCell(cellKey)}
                                className="inline-flex items-center justify-center h-7 w-10 rounded-lg border border-dashed border-slate-200 dark:border-slate-700 text-slate-300 dark:text-slate-600 hover:border-indigo-400 hover:text-indigo-500 text-xs"
                                title={`Assign tier for ${row.display_name} @ ${eff}`}
                              >
                                +
                              </button>
                            )}
                          </td>
                        );
                      })}
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        {/* Add Model Row bar */}
        <form
          onSubmit={addModelRow}
          className="p-4 border-t border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-950/50 flex items-center gap-2.5 flex-wrap"
        >
          <input
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            placeholder="Display Name (e.g. Custom Local Coder)"
            className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-1.5 text-xs flex-1 min-w-[160px]"
          />
          <input
            required
            value={newPattern}
            onChange={(e) => setNewPattern(e.target.value)}
            placeholder="Model Glob Pattern (e.g. my-local-coder*)"
            className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-1.5 text-xs font-mono flex-1 min-w-[180px]"
          />
          <select
            value={newCategory}
            onChange={(e) => setNewCategory(e.target.value as ModelCategory)}
            className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5 text-xs"
          >
            <option value="open_source">Open Weights</option>
            <option value="proprietary">Proprietary</option>
            <option value="custom">Custom</option>
          </select>
          <select
            value={newEffort}
            onChange={(e) => setNewEffort(e.target.value)}
            className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5 text-xs font-mono"
          >
            {GRID_EFFORTS.map((eff) => (
              <option key={eff} value={eff}>
                {eff}
              </option>
            ))}
          </select>
          <select
            value={newTier}
            onChange={(e) => setNewTier(e.target.value)}
            className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5 text-xs"
          >
            {tiers.map((t) => (
              <option key={t.code} value={t.code}>
                {t.code} · {t.name}
              </option>
            ))}
          </select>
          <button
            type="submit"
            className="inline-flex items-center gap-1 rounded-xl bg-indigo-600 hover:bg-indigo-500 px-3.5 py-1.5 text-xs font-semibold text-white"
          >
            <Plus className="h-3.5 w-3.5" /> Add Mapping
          </button>
        </form>
      </div>

      {/* Capability Tier Definitions & Sizing Guidance */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {tiers.map((tier) => (
          <div
            key={tier.id}
            className="rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 p-4 space-y-2.5"
          >
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <TierPill code={tier.code} name={tier.name} color={tier.color} />
                <span className="text-[11px] text-slate-400">Rank {tier.rank}</span>
              </div>
              <button
                onClick={() => saveTierGuidance(tier)}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-200 dark:border-slate-700 px-2.5 py-1 text-[11px] font-semibold text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800"
              >
                <Save className="h-3 w-3" /> Save Rubric
              </button>
            </div>
            <p className="text-xs text-slate-500">{tier.description}</p>
            <textarea
              rows={3}
              value={tierDrafts[tier.code] ?? tier.sizing_guidance}
              onChange={(e) => setTierDrafts((prev) => ({ ...prev, [tier.code]: e.target.value }))}
              className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-3 py-2 text-xs text-slate-700 dark:text-slate-300 focus:outline-none focus:ring-2 focus:ring-indigo-500"
            />
          </div>
        ))}
      </div>
    </div>
  );
}
