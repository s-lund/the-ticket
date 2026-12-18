import { useEffect, useState } from "react";
import { BookOpen, Check, Copy, Plug, RotateCcw, Save, Terminal } from "lucide-react";
import { api } from "../api";
import type { HarnessSnippet, Playbook, Project } from "../types";

const STAGE_ORDER: Record<string, { order: number; label: string }> = {
  planning: { order: 1, label: "Planning" },
  sizing_rubric: { order: 2, label: "Sizing Rubric" },
  dev: { order: 3, label: "Dev" },
  qa: { order: 4, label: "QA" },
  alignment: { order: 5, label: "Plan Alignment" },
};

export function PlaybooksConnectView({ project }: { project: Project | null }) {
  const [subTab, setSubTab] = useState<"connect" | "playbooks">("connect");
  const [snippets, setSnippets] = useState<HarnessSnippet[]>([]);
  const [selectedHarness, setSelectedHarness] = useState("antigravity");
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const [scope, setScope] = useState<"global" | "project">("global");
  const [playbooks, setPlaybooks] = useState<Playbook[]>([]);
  const [activeStage, setActiveStage] = useState("planning");
  const [editorText, setEditorText] = useState("");
  const [saveMsg, setSaveMsg] = useState<string | null>(null);

  useEffect(() => {
    api.getHarnessSetup(project?.repo_path).then(setSnippets);
  }, [project?.repo_path]);

  async function loadPlaybooks() {
    const list = await api.listPlaybooks(scope === "project" && project ? project.slug : null);
    list.sort(
      (a, b) =>
        (STAGE_ORDER[a.stage_key]?.order ?? 99) - (STAGE_ORDER[b.stage_key]?.order ?? 99) ||
        a.stage_key.localeCompare(b.stage_key)
    );
    setPlaybooks(list);
    const cur = list.find((p) => p.stage_key === activeStage) || list[0];
    if (cur) {
      setActiveStage(cur.stage_key);
      setEditorText(cur.content_md);
    }
  }

  useEffect(() => {
    loadPlaybooks();
  }, [scope, project?.slug]);

  function selectStage(stageKey: string) {
    setActiveStage(stageKey);
    const found = playbooks.find((p) => p.stage_key === stageKey);
    if (found) setEditorText(found.content_md);
  }

  async function savePlaybook() {
    await api.upsertPlaybook(activeStage, {
      content_md: editorText,
      project_ref: scope === "project" && project ? project.slug : null,
    });
    await loadPlaybooks();
    setSaveMsg("Playbook saved — agents receive this immediately on their next claim.");
    setTimeout(() => setSaveMsg(null), 2600);
  }

  async function resetOverride() {
    if (!project) return;
    await api.resetProjectPlaybook(activeStage, project.slug);
    await loadPlaybooks();
    setSaveMsg("Reset project override back to Global Default.");
    setTimeout(() => setSaveMsg(null), 2600);
  }

  function copyText(id: string, text: string) {
    navigator.clipboard?.writeText(text);
    setCopiedId(id);
    setTimeout(() => setCopiedId(null), 1800);
  }

  const currentHarness = snippets.find((s) => s.id === selectedHarness) || snippets[0];
  const currentPlaybook = playbooks.find((p) => p.stage_key === activeStage);

  return (
    <div className="max-w-6xl mx-auto px-6 py-6 space-y-6">
      <div className="flex items-center justify-between gap-4 flex-wrap">
        <div>
          <h1 className="text-xl font-bold text-slate-900 dark:text-slate-100">Playbooks &amp; Agent Connect</h1>
          <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
            Connect external coding agents in 30 seconds and customize the self-teaching playbooks served on claim.
          </p>
        </div>

        <div className="inline-flex rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 p-1">
          <button
            onClick={() => setSubTab("connect")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-semibold transition-colors ${
              subTab === "connect"
                ? "bg-indigo-600 text-white"
                : "text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800"
            }`}
          >
            <Plug className="h-3.5 w-3.5" /> Connect Harnesses
          </button>
          <button
            onClick={() => setSubTab("playbooks")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-semibold transition-colors ${
              subTab === "playbooks"
                ? "bg-indigo-600 text-white"
                : "text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800"
            }`}
          >
            <BookOpen className="h-3.5 w-3.5" /> Workflow Playbooks
          </button>
        </div>
      </div>

      {subTab === "connect" && (
        <div className="space-y-5">
          <div className="flex items-center gap-2 flex-wrap">
            {snippets.map((h) => (
              <button
                key={h.id}
                onClick={() => setSelectedHarness(h.id)}
                className={`rounded-xl px-4 py-2 text-xs font-semibold border transition-all ${
                  selectedHarness === h.id
                    ? "bg-indigo-600 text-white border-indigo-600 shadow-sm"
                    : "bg-white dark:bg-slate-900 text-slate-700 dark:text-slate-300 border-slate-200 dark:border-slate-800 hover:border-indigo-400"
                }`}
              >
                {h.name}
              </button>
            ))}
          </div>

          {currentHarness && (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              <CodeSnippetCard
                title={`1. MCP Server Config — ${currentHarness.mcp_target}`}
                subtitle={currentHarness.summary}
                code={currentHarness.mcp_snippet}
                copied={copiedId === "mcp"}
                onCopy={() => copyText("mcp", currentHarness.mcp_snippet)}
              />
              <CodeSnippetCard
                title={`2. Tiny Bootstrap Pointer — ${currentHarness.instruction_target}`}
                subtitle="Paste once — all detailed workflow rules & tier rubrics are pulled live from the-ticket."
                code={currentHarness.instruction_snippet}
                copied={copiedId === "inst"}
                onCopy={() => copyText("inst", currentHarness.instruction_snippet)}
                wrap
              />
              <div className="lg:col-span-2">
                <CodeSnippetCard
                  title="3. Universal CLI Fallback (Any Shell-Capable Agent)"
                  subtitle="Works directly against SQLite even when the Web UI server is stopped."
                  code={currentHarness.cli_fallback}
                  copied={copiedId === "cli"}
                  onCopy={() => copyText("cli", currentHarness.cli_fallback)}
                  icon={<Terminal className="h-4 w-4 text-emerald-500" />}
                  wrap
                />
              </div>
            </div>
          )}
        </div>
      )}

      {subTab === "playbooks" && (
        <div className="grid grid-cols-1 md:grid-cols-4 gap-5">
          {/* Sidebar */}
          <div className="space-y-3">
            {project && (
              <div className="rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 p-1.5 flex text-xs">
                <button
                  onClick={() => setScope("global")}
                  className={`flex-1 rounded-lg py-1.5 font-semibold ${
                    scope === "global"
                      ? "bg-slate-900 dark:bg-slate-100 text-white dark:text-slate-900"
                      : "text-slate-500"
                  }`}
                >
                  Global
                </button>
                <button
                  onClick={() => setScope("project")}
                  className={`flex-1 rounded-lg py-1.5 font-semibold truncate px-1 ${
                    scope === "project"
                      ? "bg-slate-900 dark:bg-slate-100 text-white dark:text-slate-900"
                      : "text-slate-500"
                  }`}
                >
                  {project.name}
                </button>
              </div>
            )}

            <div className="rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 p-2 space-y-1">
              {playbooks.map((pb) => (
                <button
                  key={pb.stage_key}
                  onClick={() => selectStage(pb.stage_key)}
                  className={`w-full text-left rounded-xl px-3 py-2.5 transition-colors ${
                    activeStage === pb.stage_key
                      ? "bg-indigo-50 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-300"
                      : "text-slate-700 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800"
                  }`}
                >
                  <div className="text-xs font-bold">
                    {STAGE_ORDER[pb.stage_key]?.label || pb.stage_key.replace(/_/g, " ")}
                  </div>
                  <div className="text-[11px] text-slate-400 flex items-center justify-between mt-0.5">
                    <span>v{pb.version}</span>
                    {pb.is_project_override && (
                      <span className="text-[10px] font-semibold text-indigo-500">Override</span>
                    )}
                  </div>
                </button>
              ))}
            </div>
          </div>

          {/* Markdown Editor */}
          <div className="md:col-span-3 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 p-5 space-y-3">
            <div className="flex items-center justify-between gap-3 flex-wrap">
              <div>
                <h2 className="text-sm font-bold text-slate-900 dark:text-slate-100">
                  {currentPlaybook?.title || activeStage}
                </h2>
                <div className="text-[11px] text-slate-400">
                  Served automatically to agents when they claim work in this stage.
                </div>
              </div>
              <div className="flex items-center gap-2">
                {scope === "project" && currentPlaybook?.is_project_override && (
                  <button
                    onClick={resetOverride}
                    className="inline-flex items-center gap-1 rounded-xl border border-slate-200 dark:border-slate-700 px-3 py-1.5 text-xs font-semibold text-slate-600 dark:text-slate-300 hover:bg-slate-50"
                  >
                    <RotateCcw className="h-3.5 w-3.5" /> Reset to Global
                  </button>
                )}
                <button
                  onClick={savePlaybook}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 px-4 py-1.5 text-xs font-semibold text-white"
                >
                  <Save className="h-3.5 w-3.5" /> Save Playbook
                </button>
              </div>
            </div>
            {saveMsg && (
              <div className="rounded-xl bg-emerald-50 dark:bg-emerald-950/60 border border-emerald-200 dark:border-emerald-800 px-3 py-2 text-xs text-emerald-700 dark:text-emerald-300">
                {saveMsg}
              </div>
            )}
            <textarea
              rows={18}
              value={editorText}
              onChange={(e) => setEditorText(e.target.value)}
              className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 p-4 font-mono text-xs leading-relaxed text-slate-800 dark:text-slate-200 focus:outline-none focus:ring-2 focus:ring-indigo-500"
            />
          </div>
        </div>
      )}
    </div>
  );
}

function CodeSnippetCard({
  title,
  subtitle,
  code,
  copied,
  onCopy,
  icon,
  wrap = false,
}: {
  title: string;
  subtitle: string;
  code: string;
  copied: boolean;
  onCopy: () => void;
  icon?: React.ReactNode;
  wrap?: boolean;
}) {
  return (
    <div className="rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 overflow-hidden flex flex-col">
      <div className="px-4 py-3 border-b border-slate-100 dark:border-slate-800 flex items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-1.5 text-xs font-bold text-slate-900 dark:text-slate-100">
            {icon}
            {title}
          </div>
          <p className="text-[11px] text-slate-500 mt-0.5">{subtitle}</p>
        </div>
        <button
          onClick={onCopy}
          className="shrink-0 inline-flex items-center gap-1 rounded-lg border border-slate-200 dark:border-slate-700 px-2.5 py-1 text-[11px] font-semibold text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800"
        >
          {copied ? <Check className="h-3.5 w-3.5 text-emerald-500" /> : <Copy className="h-3.5 w-3.5" />}
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
      <pre
        className={`p-4 text-[11px] leading-relaxed font-mono bg-slate-950 text-slate-100 flex-1 ${
          wrap ? "whitespace-pre-wrap break-words" : "overflow-x-auto"
        }`}
      >
        <code>{code}</code>
      </pre>
    </div>
  );
}
