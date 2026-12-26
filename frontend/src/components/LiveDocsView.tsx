import {
  FileCode2,
  Plus,
  RefreshCw,
  Save,
  Trash2,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import type {
  DocumentContentResponse,
  DocumentItem,
  DocumentsListResponse,
  PathwayStats,
} from "../types/trace";

interface LiveDocsViewProps {
  onIndexUpdated: () => void;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  return `${(bytes / 1024).toFixed(1)} KB`;
}

export function LiveDocsView({ onIndexUpdated }: LiveDocsViewProps) {
  const [docs, setDocs] = useState<DocumentItem[]>([]);
  const [indexStats, setIndexStats] = useState<PathwayStats | null>(null);
  const [selectedName, setSelectedName] = useState<string>("");
  const [filenameInput, setFilenameInput] = useState<string>("");
  const [content, setContent] = useState<string>("");
  const [isNew, setIsNew] = useState(false);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [syncWatching, setSyncWatching] = useState(false);
  const syncTimerRef = useRef<number | null>(null);

  const loadList = useCallback(async () => {
    const resp = await fetch("/api/v1/documents");
    if (!resp.ok) throw new Error(`Failed to list documents (${resp.status})`);
    const data = (await resp.json()) as DocumentsListResponse;
    setDocs(data.documents);
    setIndexStats(data.index_stats);
    return data;
  }, []);

  const loadDoc = useCallback(async (name: string) => {
    setLoading(true);
    setMessage(null);
    try {
      const resp = await fetch(`/api/v1/documents/${encodeURIComponent(name)}`);
      if (!resp.ok) {
        const txt = await resp.text();
        throw new Error(txt || `HTTP ${resp.status}`);
      }
      const data = (await resp.json()) as DocumentContentResponse;
      setIsNew(false);
      setSelectedName(data.filename);
      setFilenameInput(data.filename);
      setContent(data.content);
    } catch (err) {
      setMessage({
        kind: "err",
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadList()
      .then((data) => {
        if (data.documents.length > 0) {
          void loadDoc(data.documents[0].filename);
        }
      })
      .catch((err) => {
        setMessage({
          kind: "err",
          text: err instanceof Error ? err.message : String(err),
        });
      });

    return () => {
      if (syncTimerRef.current !== null) {
        window.clearInterval(syncTimerRef.current);
      }
    };
  }, [loadList, loadDoc]);

  const startLiveSyncWatch = useCallback(
    (previousVersion: string | undefined) => {
      if (syncTimerRef.current !== null) {
        window.clearInterval(syncTimerRef.current);
      }
      setSyncWatching(true);
      let ticks = 0;
      syncTimerRef.current = window.setInterval(async () => {
        ticks += 1;
        try {
          const data = await loadList();
          onIndexUpdated();
          const newVersion = data.index_stats?.index_version;
          if ((newVersion && newVersion !== previousVersion) || ticks >= 6) {
            if (syncTimerRef.current !== null) {
              window.clearInterval(syncTimerRef.current);
              syncTimerRef.current = null;
            }
            setSyncWatching(false);
          }
        } catch {
          if (ticks >= 6 && syncTimerRef.current !== null) {
            window.clearInterval(syncTimerRef.current);
            syncTimerRef.current = null;
            setSyncWatching(false);
          }
        }
      }, 2000);
    },
    [loadList, onIndexUpdated]
  );

  const handleNew = () => {
    setIsNew(true);
    setSelectedName("");
    setFilenameInput("live_note.md");
    setContent("# New Operational Note\n\nAdd technical facts here — Pathway indexes changes in <3 seconds.\n");
    setMessage(null);
  };

  const handleSave = async () => {
    const cleanName = filenameInput.trim();
    if (!cleanName) return;
    setSaving(true);
    setMessage(null);
    const prevVersion = indexStats?.index_version;
    try {
      const resp = await fetch("/api/v1/documents", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ filename: cleanName, content }),
      });
      if (!resp.ok) {
        const body = await resp.json().catch(() => ({ detail: resp.statusText }));
        throw new Error(body.detail || `HTTP ${resp.status}`);
      }
      const res = (await resp.json()) as { filename: string; created: boolean };
      setIsNew(false);
      setSelectedName(res.filename);
      setMessage({
        kind: "ok",
        text: `${res.created ? "Created" : "Updated"} ${res.filename} — watching Pathway index sync…`,
      });
      await loadList();
      startLiveSyncWatch(prevVersion);
    } catch (err) {
      setMessage({
        kind: "err",
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (name: string) => {
    if (!window.confirm(`Delete "${name}" from live_docs? Pathway will remove its chunks live.`)) {
      return;
    }
    setMessage(null);
    const prevVersion = indexStats?.index_version;
    try {
      const resp = await fetch(`/api/v1/documents/${encodeURIComponent(name)}`, {
        method: "DELETE",
      });
      if (!resp.ok) {
        const body = await resp.json().catch(() => ({ detail: resp.statusText }));
        throw new Error(body.detail || `HTTP ${resp.status}`);
      }
      setMessage({
        kind: "ok",
        text: `Deleted ${name} — watching Pathway index sync…`,
      });
      const updated = await loadList();
      if (selectedName === name) {
        if (updated.documents.length > 0) {
          void loadDoc(updated.documents[0].filename);
        } else {
          handleNew();
        }
      }
      startLiveSyncWatch(prevVersion);
    } catch (err) {
      setMessage({
        kind: "err",
        text: err instanceof Error ? err.message : String(err),
      });
    }
  };

  return (
    <div className="flex flex-col gap-4">
      {/* Live Pathway Sync Status Strip */}
      <div className="panel-card flex flex-wrap items-center justify-between gap-3 rounded-lg px-4 py-3">
        <div className="flex flex-wrap items-center gap-3 font-mono text-xs">
          <span
            className={`inline-flex items-center gap-1.5 rounded border px-2 py-0.5 text-[11px] ${
              syncWatching
                ? "border-cyan-400/50 bg-cyan-500/15 text-cyan-200"
                : "border-emerald-500/35 bg-emerald-500/10 text-emerald-300"
            }`}
          >
            <RefreshCw className={`h-3 w-3 ${syncWatching ? "animate-spin" : ""}`} />
            {syncWatching ? "SYNCING PATHWAY…" : "WATCHING /app/data/live_docs"}
          </span>
          <span className="text-slate-400">
            files: <strong className="text-slate-100">{indexStats?.file_count ?? docs.length}</strong>
          </span>
          <span className="text-slate-400">
            index_version:{" "}
            <strong className="text-cyan-300">
              {indexStats?.index_version ?? "unavailable"}
            </strong>
          </span>
        </div>

        <button
          type="button"
          onClick={() => void loadList()}
          className="flex items-center gap-1.5 rounded border border-border bg-surface px-2.5 py-1 text-xs text-slate-300 hover:border-cyan-500/40 hover:text-cyan-200"
        >
          <RefreshCw className="h-3 w-3" />
          Refresh Stats
        </button>
      </div>

      {message && (
        <div
          className={`rounded-md border px-3 py-2 text-xs ${
            message.kind === "ok"
              ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-200"
              : "border-rose-500/40 bg-rose-500/10 text-rose-200"
          }`}
        >
          {message.text}
        </div>
      )}

      <div className="grid gap-4 lg:grid-cols-12">
        {/* File List */}
        <section className="panel-card rounded-lg p-3 lg:col-span-4">
          <div className="mb-3 flex items-center justify-between border-b border-border/80 pb-2">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-200">
              Indexed Documents ({docs.length})
            </h2>
            <button
              type="button"
              onClick={handleNew}
              className="flex items-center gap-1 rounded border border-cyan-500/40 bg-cyan-500/15 px-2 py-1 text-[11px] font-medium text-cyan-200 hover:bg-cyan-500/25"
            >
              <Plus className="h-3 w-3" /> New .md
            </button>
          </div>

          <div className="space-y-1.5">
            {docs.map((doc) => {
              const active = !isNew && selectedName === doc.filename;
              return (
                <div
                  key={doc.filename}
                  className={`flex items-center justify-between gap-2 rounded-md border px-2.5 py-2 transition ${
                    active
                      ? "border-cyan-500/50 bg-cyan-500/10"
                      : "border-border bg-surface/70 hover:border-slate-600"
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => void loadDoc(doc.filename)}
                    className="flex min-w-0 flex-1 items-center gap-2 text-left"
                  >
                    <FileCode2 className="h-3.5 w-3.5 shrink-0 text-cyan-400" />
                    <div className="min-w-0">
                      <div className="truncate font-mono text-xs text-slate-100">
                        {doc.filename}
                      </div>
                      <div className="font-mono text-[10px] text-slate-500">
                        {formatBytes(doc.size_bytes)} ·{" "}
                        {new Date(doc.modified_at * 1000).toLocaleString()}
                      </div>
                    </div>
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleDelete(doc.filename)}
                    className="rounded p-1 text-slate-500 transition hover:bg-rose-500/15 hover:text-rose-300"
                    title={`Delete ${doc.filename}`}
                    aria-label={`Delete ${doc.filename}`}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              );
            })}
          </div>
        </section>

        {/* Markdown Editor */}
        <section className="panel-card flex flex-col rounded-lg p-4 lg:col-span-8">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2 border-b border-border/80 pb-2.5">
            <div className="flex flex-1 items-center gap-2 min-w-[200px]">
              <span className="font-mono text-[11px] text-slate-500">file:</span>
              <input
                type="text"
                value={filenameInput}
                onChange={(e) => setFilenameInput(e.target.value)}
                disabled={!isNew && Boolean(selectedName)}
                placeholder="new_doc.md"
                className="w-full max-w-xs rounded border border-border bg-canvas px-2 py-1 font-mono text-xs text-slate-100 focus:border-cyan-500/60 focus:outline-none disabled:opacity-70"
              />
            </div>

            <div className="flex items-center gap-2">
              <span className="font-mono text-[10px] text-slate-500">
                {new Blob([content]).size} B
              </span>
              <button
                type="button"
                onClick={() => void handleSave()}
                disabled={saving || loading || !filenameInput.trim()}
                className="flex items-center gap-1.5 rounded border border-emerald-500/40 bg-emerald-500/15 px-3 py-1.5 text-xs font-medium text-emerald-200 transition hover:bg-emerald-500/25 disabled:opacity-40"
              >
                <Save className="h-3.5 w-3.5" />
                {saving ? "Saving…" : "Save & Sync Live"}
              </button>
            </div>
          </div>

          <textarea
            value={loading ? "Loading document…" : content}
            onChange={(e) => setContent(e.target.value)}
            disabled={loading}
            spellCheck={false}
            className="min-h-[460px] w-full flex-1 resize-y rounded-md border border-border bg-canvas p-3 font-mono text-xs leading-relaxed text-slate-200 focus:border-cyan-500/60 focus:outline-none"
          />
        </section>
      </div>
    </div>
  );
}
