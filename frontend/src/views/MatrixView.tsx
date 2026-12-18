import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, Check, Cpu, Plus, Save, Trash2 } from "lucide-react";
import { api } from "../api";
import type { CapabilityTier, ModelMapping, UnmappedSighting } from "../types";
import { TierPill } from "../components/Badges";

const GRID_EFFORTS = ["low", "medium", "high", "xhigh", "max"] as const;

export function MatrixView({ onMatrixChanged }: { onMatrixChanged: () => void }) {
  const [tiers, setTiers] = useState<CapabilityTier[]>([]);
  const [mappings, setMappings] = useState<ModelMapping[]>([]);
  const [sightings, setSightings] = useState<UnmappedSighting[]>([]);
  const [sightingTiers, setSightingTiers] = useState<Record<string, string>>({});
  const [newName, setNewName] = useState("");
  const [newPattern, setNewPattern] = useState("");
  const [newEffort, setNewEffort] = useState<string>("medium");
  const [newTier, setNewTier] = useState("T2");
  const [editingCell, setEditingCell] = useState<string | null>(null);
  const [tierDrafts, setTierDrafts] = useState<Record<string, string>>({});
  const [savedNotice, setSavedNotice] = useState<string | null>(null);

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

  // Group rows by model_pattern
  const rows = useMemo(() => {
    const byPattern = new Map<
      string,
      { model_pattern: string; display_name: string; priority: number; byEffort: Record<string, ModelMapping> }
    >();
    for (const m of mappings) {
      if (!byPattern.has(m.model_pattern)) {
        byPattern.set(m.model_pattern, {
          model_pattern: m.model_pattern,
          display_name: m.display_name,
          priority: m.priority,
          byEffort: {},
        });
      }
      byPattern.get(m.model_pattern)!.byEffort[m.effort_level] = m;
    }
    return Array.from(byPattern.values()).sort((a, b) => a.display_name.localeCompare(b.display_name));
  }, [mappings]);

  function flash(msg: string) {
    setSavedNotice(msg);
    setTimeout(() => setSavedNotice(null), 2200);
  }

  async function setCellTier(
    modelPattern: string,
    displayName: string,
    effort: string,
    tierCode: string,
    priority = 100
  ) {
    await api.upsertMatrix({
      model_pattern: modelPattern,
      display_name: displayName,
      effort_level: effort,
      tier_code: tierCode,
      priority,
    });
    setEditingCell(null);
    await load();
    onMatrixChanged();
    flash(`Mapped ${displayName} (${effort}) -> ${tierCode}`);
  }

  async function clearCell(mappingId: string) {
    await api.deleteMatrix(mappingId);
    setEditingCell(null);
    await load();
    onMatrixChanged();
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
    });
    setNewName("");
    setNewPattern("");
    await load();
    onMatrixChanged();
    flash("Added model capability mapping");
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
            Click any cell to assign its effective capability tier. Small effort changes may keep a model in the same
            tier, while jumps like <code className="font-mono">low → xhigh</code> promote it to a higher tier. Strict
            matching ensures agents only claim tickets matching their resolved tier (Planning &amp; Alignment always
            require the top tier).
          </p>
        </div>
        {savedNotice && (
          <div className="inline-flex items-center gap-1.5 rounded-full bg-emerald-100 dark:bg-emerald-950 text-emerald-700 dark:text-emerald-300 px-3 py-1.5 text-xs font-semibold">
            <Check className="h-3.5 w-3.5" /> {savedNotice}
          </div>
        )}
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
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-200 dark:border-slate-800 bg-slate-50/80 dark:bg-slate-950/60">
                <th className="py-3 px-4 text-xs font-bold uppercase tracking-wider text-slate-500">
                  Model / Pattern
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
              {rows.map((row) => (
                <tr key={row.model_pattern} className="hover:bg-slate-50/50 dark:hover:bg-slate-800/30">
                  <td className="py-3 px-4">
                    <div className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                      {row.display_name}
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
                          <div className="inline-flex items-center gap-1 rounded-xl bg-slate-100 dark:bg-slate-800 p-1 shadow-md">
                            {tiers.map((t) => (
                              <button
                                key={t.code}
                                onClick={() =>
                                  setCellTier(row.model_pattern, row.display_name, eff, t.code, row.priority)
                                }
                                className="rounded-lg px-2 py-1 text-[11px] font-bold text-white hover:opacity-90"
                                style={{ backgroundColor: t.color }}
                                title={`Set to ${t.code} ${t.name}`}
                              >
                                {t.code}
                              </button>
                            ))}
                            {entry && (
                              <button
                                onClick={() => clearCell(entry.id)}
                                className="rounded-lg p-1 text-slate-400 hover:text-rose-500"
                                title="Remove mapping"
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                              </button>
                            )}
                          </div>
                        ) : entry ? (
                          <button
                            onClick={() => setEditingCell(cellKey)}
                            className="hover:scale-105 transition-transform"
                            title="Click to change tier"
                          >
                            <TierPill code={entry.tier_code} name={entry.tier_name} color={entry.tier_color} />
                          </button>
                        ) : (
                          <button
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
              ))}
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
            placeholder="Display Name (e.g. Qwen 3 Coder)"
            className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-1.5 text-xs flex-1 min-w-[160px]"
          />
          <input
            required
            value={newPattern}
            onChange={(e) => setNewPattern(e.target.value)}
            placeholder="Model Glob Pattern (e.g. qwen-3-coder*)"
            className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-1.5 text-xs font-mono flex-1 min-w-[180px]"
          />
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
