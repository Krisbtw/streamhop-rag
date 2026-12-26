import { FileText, Plus, Save, Trash2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import type {
  DocumentContentResponse,
  DocumentItem,
  DocumentsListResponse,
  PathwayStats,
} from "../types/trace";

interface KnowledgeBaseViewProps {
  onIndexUpdated: () => void;
}

function fmtBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  return `${(bytes / 1024).toFixed(1)} KB`;
}

export function KnowledgeBaseView({ onIndexUpdated }: KnowledgeBaseViewProps) {
  const [docs, setDocs] = useState<DocumentItem[]>([]);
  const [indexStats, setIndexStats] = useState<PathwayStats | null>(null);
  const [selectedName, setSelectedName] = useState("");
  const [filenameInput, setFilenameInput] = useState("");
  const [content, setContent] = useState("");
  const [savedContent, setSavedContent] = useState("");
  const [isNew, setIsNew] = useState(false);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [pulseSync, setPulseSync] = useState(false);
  const [statusMsg, setStatusMsg] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const syncTimerRef = useRef<number | null>(null);
  const prevVersionRef = useRef<string | undefined>(undefined);

  const isDirty = isNew || content !== savedContent;

  const loadList = useCallback(async () => {
    const resp = await fetch("/api/v1/documents");
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = (await resp.json()) as DocumentsListResponse;
    setDocs(data.documents);
    setIndexStats(data.index_stats);
    const ver = data.index_stats?.index_version;
    if (ver && prevVersionRef.current && ver !== prevVersionRef.current) {
      setPulseSync(true);
      window.setTimeout(() => setPulseSync(false), 2400);
    }
    if (ver) prevVersionRef.current = ver;
    return data;
  }, []);

  const loadDoc = useCallback(async (name: string) => {
    setLoading(true);
    setConfirmDelete(false);
    setStatusMsg(null);
    try {
      const resp = await fetch(`/api/v1/documents/${encodeURIComponent(name)}`);
      if (!resp.ok) throw new Error((await resp.text()) || `HTTP ${resp.status}`);
      const data = (await resp.json()) as DocumentContentResponse;
      setIsNew(false);
      setSelectedName(data.filename);
      setFilenameInput(data.filename);
      setContent(data.content);
      setSavedContent(data.content);
    } catch (err) {
      setStatusMsg({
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
        setStatusMsg({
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

  const watchSync = useCallback(
    (baselineVersion: string | undefined) => {
      if (syncTimerRef.current !== null) {
        window.clearInterval(syncTimerRef.current);
      }
      let ticks = 0;
      syncTimerRef.current = window.setInterval(async () => {
        ticks += 1;
        try {
          const data = await loadList();
          onIndexUpdated();
          if (
            (data.index_stats?.index_version &&
              data.index_stats.index_version !== baselineVersion) ||
            ticks >= 6
          ) {
            if (syncTimerRef.current !== null) {
              window.clearInterval(syncTimerRef.current);
              syncTimerRef.current = null;
            }
          }
        } catch {
          if (ticks >= 6 && syncTimerRef.current !== null) {
            window.clearInterval(syncTimerRef.current);
            syncTimerRef.current = null;
          }
        }
      }, 2000);
    },
    [loadList, onIndexUpdated]
  );

  const handleNew = () => {
    setIsNew(true);
    setConfirmDelete(false);
    setSelectedName("");
    setFilenameInput("new_note.md");
    const starter = "# New Note\n\nPathway watches this directory and indexes updates in under 3 seconds.\n";
    setContent(starter);
    setSavedContent("");
    setStatusMsg(null);
  };

  const handleSave = useCallback(async () => {
    const cleanName = filenameInput.trim();
    if (!cleanName || saving || loading) return;
    setSaving(true);
    setStatusMsg(null);
    const baseline = indexStats?.index_version;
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
      setSavedContent(content);
      setStatusMsg({
        kind: "ok",
        text: `${res.created ? "Created" : "Saved"} ${res.filename}. Syncing Pathway index...`,
      });
      await loadList();
      watchSync(baseline);
    } catch (err) {
      setStatusMsg({
        kind: "err",
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setSaving(false);
    }
  }, [filenameInput, content, saving, loading, indexStats, loadList, watchSync]);

  // Ctrl+S / Cmd+S shortcut
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        void handleSave();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [handleSave]);

  const handleDelete = async () => {
    if (!selectedName) return;
    const target = selectedName;
    const baseline = indexStats?.index_version;
    setConfirmDelete(false);
    setStatusMsg(null);
    try {
      const resp = await fetch(`/api/v1/documents/${encodeURIComponent(target)}`, {
        method: "DELETE",
      });
      if (!resp.ok) {
        const body = await resp.json().catch(() => ({ detail: resp.statusText }));
        throw new Error(body.detail || `HTTP ${resp.status}`);
      }
      setStatusMsg({ kind: "ok", text: `Deleted ${target}. Updating Pathway index...` });
      const updated = await loadList();
      if (updated.documents.length > 0) {
        void loadDoc(updated.documents[0].filename);
      } else {
        handleNew();
      }
      watchSync(baseline);
    } catch (err) {
      setStatusMsg({
        kind: "err",
        text: err instanceof Error ? err.message : String(err),
      });
    }
  };

  return (
    <div className="h-[calc(100vh-48px)] overflow-hidden bg-bg p-4">
      <div className="mx-auto flex h-full w-full max-w-[1440px] gap-4 overflow-hidden">
        {/* Boxed Left Documents Sidebar Panel */}
        <aside className="panel flex w-[268px] shrink-0 flex-col overflow-hidden">
          <div className="panel-header">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-fg-secondary">
              Live Documents
            </span>
            <button
              type="button"
              onClick={handleNew}
              className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] font-medium text-fg-secondary transition-colors hover:bg-zinc-200/70 hover:text-fg dark:hover:bg-zinc-800"
            >
              <Plus className="h-3.5 w-3.5" />
              New
            </button>
          </div>

          <div className="flex-1 divide-y divide-zinc-100 overflow-y-auto py-1 dark:divide-zinc-800/60">
            {docs.map((doc) => {
              const active = !isNew && selectedName === doc.filename;
              return (
                <button
                  key={doc.filename}
                  type="button"
                  onClick={() => void loadDoc(doc.filename)}
                  className={`flex w-full items-center justify-between gap-2 border-l-2 px-3 py-2.5 text-left transition-colors ${
                    active
                      ? "border-l-zinc-950 bg-zinc-100/90 text-fg dark:border-l-zinc-100 dark:bg-zinc-800/70"
                      : "border-l-transparent text-fg-secondary hover:bg-zinc-50 hover:text-fg dark:hover:bg-zinc-900/50"
                  }`}
                >
                  <span className="flex min-w-0 items-center gap-2">
                    <FileText className="h-3.5 w-3.5 shrink-0 text-fg-muted" />
                    <span className="truncate font-mono text-[12px]">
                      {doc.filename}
                    </span>
                  </span>
                  <span className="shrink-0 font-mono text-[10px] tabular-nums text-fg-muted">
                    {fmtBytes(doc.size_bytes)}
                  </span>
                </button>
              );
            })}
          </div>

          {/* Pinned Pathway Stream Status Footer */}
          <div className="shrink-0 rounded-b-lg border-t border-zinc-200 bg-zinc-50/90 px-3.5 py-3 font-mono text-[10.5px] dark:border-zinc-800 dark:bg-zinc-900/70">
            <div className="flex items-center gap-2 text-fg">
              <span
                className={`h-2 w-2 rounded-full bg-emerald-500 ${
                  pulseSync ? "sync-pulse" : ""
                }`}
              />
              <span className="font-medium">Pathway Stream</span>
              <span className="ml-auto tabular-nums text-fg-muted">
                {indexStats?.file_count ?? docs.length} files
              </span>
            </div>
            <div
              className="mt-1.5 truncate tabular-nums text-fg-muted"
              title={indexStats?.index_version}
            >
              v:{indexStats?.index_version ?? "unavailable"}
            </div>
          </div>
        </aside>

        {/* Boxed Right Markdown Editor Panel */}
        <section className="panel flex min-w-0 flex-1 flex-col overflow-hidden">
          <div className="panel-header">
            <div className="flex min-w-0 flex-1 items-center gap-2">
              <input
                id="doc-filename"
                name="filename"
                type="text"
                value={filenameInput}
                onChange={(e) => setFilenameInput(e.target.value)}
                disabled={!isNew && Boolean(selectedName)}
                placeholder="document.md"
                className="w-full max-w-[260px] rounded border border-transparent bg-transparent px-1.5 py-0.5 font-mono text-[12px] font-medium text-fg focus:border-zinc-300 focus:bg-surface focus:outline-none disabled:opacity-95 dark:focus:border-zinc-700"
              />
              {isDirty && (
                <span className="inline-flex items-center gap-1 font-mono text-[10px] text-amber-600 dark:text-amber-400">
                  <span className="h-1.5 w-1.5 rounded-full bg-amber-500" />
                  unsaved
                </span>
              )}
              <span className="hidden font-mono text-[10.5px] tabular-nums text-fg-muted sm:inline">
                {new Blob([content]).size} B
              </span>
            </div>

            <div className="flex shrink-0 items-center gap-2">
              {!isNew && selectedName && (
                confirmDelete ? (
                  <div className="flex items-center gap-1.5 font-mono text-[10.5px]">
                    <span className="text-fg-muted">Delete?</span>
                    <button
                      type="button"
                      onClick={() => void handleDelete()}
                      className="rounded bg-rose-600 px-2 py-0.5 text-white hover:bg-rose-700"
                    >
                      Confirm
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmDelete(false)}
                      className="rounded border border-zinc-300 px-2 py-0.5 text-fg-secondary hover:bg-zinc-200/70 dark:border-zinc-700 dark:hover:bg-zinc-800"
                    >
                      Cancel
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    onClick={() => setConfirmDelete(true)}
                    className="inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11.5px] text-fg-muted transition-colors hover:bg-rose-50 hover:text-rose-700 dark:hover:bg-rose-500/15 dark:hover:text-rose-300"
                  >
                    <Trash2 className="h-3 w-3" />
                    Delete
                  </button>
                )
              )}

              <button
                type="button"
                onClick={() => void handleSave()}
                disabled={saving || loading || !filenameInput.trim()}
                className="inline-flex items-center gap-1.5 rounded-md bg-zinc-950 px-2.5 py-1 text-[11.5px] font-medium text-white transition-colors hover:bg-zinc-800 disabled:opacity-40 dark:bg-zinc-100 dark:text-zinc-950 dark:hover:bg-zinc-200"
                title="Save and trigger live Pathway re-index (Ctrl+S)"
              >
                <Save className="h-3 w-3" />
                {saving ? "Saving..." : "Save & Index"}
              </button>
            </div>
          </div>

          {/* Inline Feedback Strip */}
          {statusMsg && (
            <div
              className={`shrink-0 border-b border-zinc-200 px-4 py-1.5 font-mono text-[11px] dark:border-zinc-800 ${
                statusMsg.kind === "ok"
                  ? "bg-emerald-50 text-emerald-800 dark:bg-emerald-500/10 dark:text-emerald-300"
                  : "bg-rose-50 text-rose-800 dark:bg-rose-500/10 dark:text-rose-300"
              }`}
            >
              {statusMsg.text}
            </div>
          )}

          {/* Full-Height Monospace Editor */}
          <textarea
            id="doc-content"
            name="content"
            value={loading ? "Loading document..." : content}
            onChange={(e) => setContent(e.target.value)}
            disabled={loading}
            spellCheck={false}
            aria-label="Markdown document editor"
            className="w-full flex-1 resize-none rounded-b-lg border-0 bg-surface px-5 py-4 font-mono text-[13px] leading-[1.7] text-fg focus:outline-none"
          />
        </section>
      </div>
    </div>
  );
}
