"use client";

import { ChangeEvent, FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import AuthControls from "./components/auth-controls";
import {
  Activity, ArrowUpRight, BookOpen, Check, ChevronDown, CircleHelp, Command,
  FileText, FileUp, FolderOpen, Gauge, Layers3, LoaderCircle, MessageSquare,
  MoreHorizontal, Search, Send, ShieldCheck, Sparkles, UploadCloud, X
} from "lucide-react";

type DocumentItem = { filename: string; chunk_count: number; can_manage: boolean };
type DocumentPermissionItem = {
  subject: string;
  permission: "owner" | "read" | "write";
  granted_by: string;
  created_at: string;
};
type SearchResult = { source?: string; text?: string; score?: number };
type ApiDocumentResponse = { documents: DocumentItem[]; total_documents: number; total_chunks: number };
type ChatTurn = { question: string; answer: string; sources: SearchResult[] };
type ChatConversation = { id: string; title: string; turns: ChatTurn[]; updatedAt: string };

const API_BASE = (process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000").replace(/\/$/, "");

const API_KEY = process.env.NEXT_PUBLIC_API_KEY || "";

function apiFetch(input: string, init?: RequestInit) {
  const headers = new Headers(init?.headers);
  if (API_KEY) headers.set("X-API-Key", API_KEY);
  return fetch(input, { ...init, headers, credentials: "include" });
}
const CONVERSATION_STORAGE_KEY = "knowledgeops-ai-conversation";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await apiFetch(`${API_BASE}${path}`, init);
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(body?.detail || `Request failed (${response.status})`);
  }
  return response.json() as Promise<T>;
}

function initials(filename: string) {
  return filename.split(/[._\s-]+/).filter(Boolean).slice(0, 2).map((part) => part[0].toUpperCase()).join("");
}

function formatScore(score?: number) {
  if (typeof score !== "number") return "Matched";
  return `${Math.round(score * 100)}% match`;
}

export default function Home() {
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [totalChunks, setTotalChunks] = useState(0);
  const [apiOnline, setApiOnline] = useState(false);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [query, setQuery] = useState("");
  const [searchResults, setSearchResults] = useState<SearchResult[]>([]);
  const [question, setQuestion] = useState("");
  const [conversations, setConversations] = useState<ChatConversation[]>([]);
  const [activeConversationId, setActiveConversationId] = useState("");
  const [conversationHydrated, setConversationHydrated] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [accessDocument, setAccessDocument] = useState<string | null>(null);
  const [accessPermissions, setAccessPermissions] = useState<DocumentPermissionItem[]>([]);
  const [accessSubject, setAccessSubject] = useState("");
  const [accessLevel, setAccessLevel] = useState<"read" | "write">("read");
  const [accessLoading, setAccessLoading] = useState(false);
  const [activeTab, setActiveTab] = useState<"overview" | "search">("overview");
  const fileInput = useRef<HTMLInputElement>(null);

  const refreshDocuments = useCallback(async () => {
    try {
      const [health, data] = await Promise.all([
        request<{ status: string }>("/health"),
        request<ApiDocumentResponse>("/documents")
      ]);
      setApiOnline(health.status === "ok");
      setDocuments(data.documents || []);
      setTotalChunks(data.total_chunks || 0);
    } catch (err) {
      setApiOnline(false);
      setError(err instanceof Error ? err.message : "Could not connect to the API.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void refreshDocuments(); }, [refreshDocuments]);

  useEffect(() => {
    try {
      const saved = window.localStorage.getItem(CONVERSATION_STORAGE_KEY);
      if (saved) {
        const parsed: unknown = JSON.parse(saved);
        if (Array.isArray(parsed)) {
          const turns = parsed.filter((turn): turn is ChatTurn =>
            turn && typeof turn.question === "string" &&
            typeof turn.answer === "string" && Array.isArray(turn.sources)
          ).slice(-30);
          const migrated: ChatConversation = {
            id: window.crypto.randomUUID(),
            title: turns[0]?.question.slice(0, 42) || "New conversation",
            turns,
            updatedAt: new Date().toISOString()
          };
          setConversations([migrated]);
          setActiveConversationId(migrated.id);
        } else if (parsed && typeof parsed === "object" && "conversations" in parsed && Array.isArray(parsed.conversations)) {
          const savedState = parsed as { conversations: unknown[]; activeConversationId?: unknown };
          const restored = savedState.conversations.filter((value): value is ChatConversation => {
            if (!value || typeof value !== "object") return false;
            const item = value as Record<string, unknown>;
            return typeof item.id === "string" && typeof item.title === "string" &&
              Array.isArray(item.turns) && typeof item.updatedAt === "string";
          }).map((item) => ({
            ...item,
            turns: (item.turns as unknown[]).filter((value): value is ChatTurn => {
              if (!value || typeof value !== "object") return false;
              const turn = value as Record<string, unknown>;
              return typeof turn.question === "string" && typeof turn.answer === "string" &&
                Array.isArray(turn.sources);
            }).slice(-30)
          })).slice(0, 30);
          if (restored.length) {
            setConversations(restored);
            setActiveConversationId(
              restored.some((item) => item.id === savedState.activeConversationId)
                ? savedState.activeConversationId as string : restored[0].id
            );
          }
        }
      }
    } catch {
      window.localStorage.removeItem(CONVERSATION_STORAGE_KEY);
    } finally {
      setConversationHydrated(true);
    }
  }, []);

  useEffect(() => {
    if (!conversationHydrated) return;
    if (conversations.length === 0) {
      const initial: ChatConversation = {
        id: window.crypto.randomUUID(), title: "New conversation",
        turns: [], updatedAt: new Date().toISOString()
      };
      setConversations([initial]);
      setActiveConversationId(initial.id);
      return;
    }
    try {
      window.localStorage.setItem(CONVERSATION_STORAGE_KEY, JSON.stringify({
        conversations: conversations.slice(0, 30),
        activeConversationId
      }));
    } catch {
      setNotice("Conversation history could not be saved in this browser.");
    }
  }, [conversations, activeConversationId, conversationHydrated]);

  const conversation = conversations.find((item) => item.id === activeConversationId)?.turns || [];
  const setConversation = useCallback((update: React.SetStateAction<ChatTurn[]>) => {
    setConversations((previous) => previous.map((item) => {
      if (item.id !== activeConversationId) return item;
      const turns = typeof update === "function" ? update(item.turns) : update;
      return {
        ...item,
        turns: turns.slice(-30),
        title: item.title === "New conversation" && turns.length
          ? turns[0].question.slice(0, 42) || item.title : item.title,
        updatedAt: new Date().toISOString()
      };
    }));
  }, [activeConversationId]);

  function createConversation() {
    if (busy) return;
    const next: ChatConversation = {
      id: window.crypto.randomUUID(), title: "New conversation",
      turns: [], updatedAt: new Date().toISOString()
    };
    setConversations((previous) => [next, ...previous].slice(0, 30));
    setActiveConversationId(next.id);
    setQuestion("");
  }

  function renameConversation(id: string) {
    if (busy) return;
    const current = conversations.find((item) => item.id === id);
    if (!current) return;
    const title = window.prompt("Rename conversation", current.title)?.trim();
    if (title) setConversations((previous) => previous.map((item) =>
      item.id === id ? { ...item, title: title.slice(0, 60), updatedAt: new Date().toISOString() } : item
    ));
  }

  function deleteConversation(id: string) {
    if (busy || !window.confirm("Delete this conversation?")) return;
    const remaining = conversations.filter((item) => item.id !== id);
    if (!remaining.length) {
      const replacement: ChatConversation = {
        id: window.crypto.randomUUID(), title: "New conversation",
        turns: [], updatedAt: new Date().toISOString()
      };
      setConversations([replacement]);
      setActiveConversationId(replacement.id);
    } else {
      setConversations(remaining);
      if (activeConversationId === id) setActiveConversationId(remaining[0].id);
    }
  }

  const totalDocuments = documents.length;
  const recentDocuments = useMemo(() => documents.slice(0, 5), [documents]);

  async function uploadFiles(event: ChangeEvent<HTMLInputElement>) {
    const files = event.target.files;
    if (!files?.length) return;
    setBusy(true); setError(""); setNotice("");
    const form = new FormData();
    Array.from(files).forEach((file) => form.append("files", file));
    try {
      const result = await request<{ message: string; files: string[]; chunks_created: number }>("/documents", { method: "POST", body: form });
      setNotice(`Indexed ${result.files.length} file(s) into ${result.chunks_created} searchable chunks.`);
      await refreshDocuments();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload failed.");
    } finally {
      setBusy(false);
      if (fileInput.current) fileInput.current.value = "";
    }
  }

  async function runSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!query.trim()) return;
    setBusy(true); setError(""); setNotice(""); setActiveTab("search");
    try {
      const result = await request<{ results: SearchResult[] }>("/search", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: query.trim(), top_k: 5 })
      });
      setSearchResults(result.results || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Search failed.");
    } finally { setBusy(false); }
  }

  async function askQuestion(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!question.trim()) return;
    setBusy(true); setError(""); setNotice("");
    const currentQuestion = question.trim();
    const history = conversation.flatMap((turn) => [
      { role: "user" as const, content: turn.question },
      { role: "assistant" as const, content: turn.answer }
    ]).slice(-12);

    try {
      const response = await apiFetch(`${API_BASE}/ask/stream`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: currentQuestion, conversation_history: history })
      });
      if (!response.ok) {
        const body = await response.json().catch(() => null);
        throw new Error(body?.detail || `Request failed (${response.status})`);
      }
      if (!response.body) throw new Error("Streaming is not supported by this browser.");

      setConversation((previous) => [...previous, {
        question: currentQuestion, answer: "", sources: []
      }]);
      setQuestion("");

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let streamError = "";
      let receivedDone = false;

      const processFrame = (frame: string) => {
        const data = frame.split("\n")
          .filter((line) => line.startsWith("data:"))
          .map((line) => line.slice(5).trim())
          .join("\n");
        if (!data) return;
        const event = JSON.parse(data) as {
          event: "token" | "done" | "error";
          token?: string;
          sources?: SearchResult[];
          message?: string;
        };
        if (event.event === "token" && event.token) {
          const token = event.token;
          setConversation((previous) => previous.map((turn, index) =>
            index === previous.length - 1
              ? { ...turn, answer: turn.answer + token }
              : turn
          ));
        } else if (event.event === "done") {
          receivedDone = true;
          setConversation((previous) => previous.map((turn, index) =>
            index === previous.length - 1
              ? { ...turn, sources: event.sources || [] }
              : turn
          ));
        } else if (event.event === "error") {
          streamError = event.message || "The assistant could not finish the response.";
        }
      };

      while (true) {
        const { value, done } = await reader.read();
        buffer += decoder.decode(value, { stream: !done });
        const frames = buffer.split("\n\n");
        buffer = frames.pop() || "";
        frames.forEach(processFrame);
        if (done) break;
      }
      if (buffer.trim()) processFrame(buffer);
      if (streamError) throw new Error(streamError);
      if (!receivedDone) throw new Error("The response stream ended unexpectedly.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "The assistant could not answer.");
    } finally {
      setBusy(false);
    }
  }

  async function deleteDocument(filename: string) {
    if (!window.confirm(`Delete "${filename}" and its indexed content?`)) return;
    setBusy(true); setError(""); setNotice("");
    try {
      await request(`/documents/${encodeURIComponent(filename)}`, { method: "DELETE" });
      setNotice(`Deleted ${filename}.`);
      await refreshDocuments();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not delete document.");
    } finally { setBusy(false); }
  }

  async function openDocumentAccess(filename: string) {
    setAccessDocument(filename);
    setAccessLoading(true);
    setError("");
    try {
      const result = await request<{ permissions: DocumentPermissionItem[] }>(
        `/documents/${encodeURIComponent(filename)}/permissions`
      );
      setAccessPermissions(result.permissions || []);
    } catch (err) {
      setAccessDocument(null);
      setError(err instanceof Error ? err.message : "Could not load document permissions.");
    } finally {
      setAccessLoading(false);
    }
  }

  async function grantDocumentAccess() {
    if (!accessDocument || !accessSubject.trim()) return;
    setAccessLoading(true); setError(""); setNotice("");
    try {
      const result = await request<{ permissions: DocumentPermissionItem[] }>(
        `/documents/${encodeURIComponent(accessDocument)}/permissions`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ subject: accessSubject.trim(), permission: accessLevel })
        }
      );
      setAccessPermissions(result.permissions || []);
      setAccessSubject("");
      setNotice(`Access updated for ${accessDocument}.`);
      await refreshDocuments();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not grant document access.");
    } finally {
      setAccessLoading(false);
    }
  }

  async function revokeDocumentAccess(subject: string) {
    if (!accessDocument) return;
    setAccessLoading(true); setError(""); setNotice("");
    try {
      const result = await request<{ permissions: DocumentPermissionItem[] }>(
        `/documents/${encodeURIComponent(accessDocument)}/permissions/${encodeURIComponent(subject)}`,
        { method: "DELETE" }
      );
      setAccessPermissions(result.permissions || []);
      setNotice(`Removed access for ${subject}.`);
      await refreshDocuments();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not revoke document access.");
    } finally {
      setAccessLoading(false);
    }
  }

  return (
    <div className="min-h-screen bg-canvas">
      <aside className="fixed inset-y-0 left-0 z-20 hidden w-[248px] flex-col border-r border-line bg-white px-5 py-6 lg:flex">
        <a href="#" className="mb-10 flex items-center gap-3 px-2">
          <span className="grid h-9 w-9 place-items-center rounded-xl bg-forest text-white"><Layers3 size={19} /></span>
          <span><span className="block text-[15px] font-bold tracking-tight">KnowledgeOps</span><span className="text-[11px] font-medium text-muted">AI WORKSPACE</span></span>
        </a>
        <div className="mb-3 px-3 text-[10px] font-bold uppercase tracking-[.16em] text-[#a0aaa3]">Workspace</div>
        <nav className="space-y-1">
          <button onClick={() => setActiveTab("overview")} className={`flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left text-[13px] font-semibold ${activeTab === "overview" ? "bg-mint text-forest" : "text-[#69756e] hover:bg-canvas"}`}><Gauge size={17} /> Overview</button>
          <button onClick={() => setActiveTab("search")} className={`flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left text-[13px] font-semibold ${activeTab === "search" ? "bg-mint text-forest" : "text-[#69756e] hover:bg-canvas"}`}><Search size={17} /> Knowledge search</button>
          <button onClick={() => fileInput.current?.click()} className="flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left text-[13px] font-semibold text-[#69756e] hover:bg-canvas"><FolderOpen size={17} /> Documents</button>
        </nav>
        <div className="mb-3 mt-8 flex items-center justify-between px-3">
          <div className="text-[10px] font-bold uppercase tracking-[.16em] text-[#a0aaa3]">Your chats</div>
          <button onClick={createConversation} disabled={busy} className="rounded-md px-2 py-1 text-[10px] font-semibold text-forest hover:bg-mint disabled:opacity-40">+ New</button>
        </div>
        <div className="max-h-52 space-y-1 overflow-y-auto">
          {conversations.map((item) => <div key={item.id} className={`group flex items-center gap-1 rounded-lg ${item.id === activeConversationId ? "bg-mint" : "hover:bg-canvas"}`}>
            <button onClick={() => !busy && setActiveConversationId(item.id)} disabled={busy} title={item.title} className={`min-w-0 flex-1 truncate px-3 py-2 text-left text-[11px] font-medium ${item.id === activeConversationId ? "text-forest" : "text-[#69756e]"}`}>
              <MessageSquare size={12} className="mr-2 inline-block" />{item.title}
            </button>
            <button onClick={() => renameConversation(item.id)} disabled={busy} aria-label={`Rename ${item.title}`} className="hidden px-1 text-[10px] text-muted hover:text-forest group-hover:block">Edit</button>
            <button onClick={() => deleteConversation(item.id)} disabled={busy} aria-label={`Delete ${item.title}`} className="hidden px-2 text-[10px] text-muted hover:text-red-600 group-hover:block">×</button>
          </div>)}
        </div>
        <div className="mb-3 mt-7 px-3 text-[10px] font-bold uppercase tracking-[.16em] text-[#a0aaa3]">Operations</div>
        <div className="space-y-1 text-[13px] font-medium text-[#69756e]">
          <a href="/agents" className="flex items-center gap-3 rounded-xl px-3 py-2.5 font-semibold hover:bg-canvas"><Activity size={17} /> Agent operations <ArrowUpRight size={14} className="ml-auto text-muted" /></a>
          <div className="flex items-center gap-3 rounded-xl px-3 py-2.5 text-[#9aa49d]"><ShieldCheck size={17} /> Governance <span className="ml-auto rounded-md bg-canvas px-1.5 py-0.5 text-[9px]">SOON</span></div>
        </div>
        <div className="mt-auto rounded-2xl bg-[#f5f8f5] p-4">
          <div className="mb-2 flex items-center gap-2 text-xs font-semibold text-ink"><Sparkles size={14} className="text-forest" /> Built for trusted answers</div>
          <p className="text-[11px] leading-5 text-muted">Grounded responses, source context, and a clearer view of your team&apos;s knowledge.</p>
        </div>
        <div className="mt-5 flex items-center gap-2 border-t border-line px-2 pt-4">
          <div className="grid h-8 w-8 place-items-center rounded-full bg-[#e9eee9] text-xs font-bold text-[#56645a]">K</div>
          <div><div className="text-xs font-semibold">Knowledge workspace</div><div className="text-[10px] text-muted">Local development</div></div>
          <MoreHorizontal size={17} className="ml-auto text-muted" />
        </div>
      </aside>

      <main className="lg:pl-[248px]">
        <header className="sticky top-0 z-10 flex h-[68px] items-center justify-between border-b border-line bg-white/90 px-5 backdrop-blur-md sm:px-8">
          <div className="flex items-center gap-2 text-xs text-muted"><span>Workspace</span><span>/</span><span className="font-semibold text-ink">{activeTab === "overview" ? "Overview" : "Knowledge search"}</span></div>
          <div className="flex items-center gap-3">
            <AuthControls />
            <div className={`flex items-center gap-2 rounded-full px-3 py-1.5 text-[11px] font-semibold ${apiOnline ? "bg-mint text-forest" : "bg-amber-50 text-amber-700"}`}><span className={`h-1.5 w-1.5 rounded-full ${apiOnline ? "bg-forest" : "bg-amber-500"}`} />{apiOnline ? "API connected" : "API disconnected"}</div>
            <button aria-label="Help" className="hidden rounded-full p-2 text-muted hover:bg-canvas sm:block"><CircleHelp size={18} /></button>
            <div className="grid h-8 w-8 place-items-center rounded-full bg-[#e9eee9] text-xs font-bold text-[#56645a]">K</div>
          </div>
        </header>

        <div className="mx-auto max-w-[1380px] px-5 py-8 sm:px-8 lg:px-10">
          <div className="mb-8 flex flex-col justify-between gap-5 sm:flex-row sm:items-end">
            <div><div className="mb-2 flex items-center gap-2 text-[11px] font-bold uppercase tracking-[.15em] text-forest"><span className="h-px w-5 bg-forest" /> Knowledge intelligence</div><h1 className="text-[28px] font-bold tracking-[-.04em] text-ink sm:text-[34px]">Your knowledge, <span className="text-forest">in focus.</span></h1><p className="mt-2 max-w-xl text-[13px] leading-6 text-muted">Bring your documents together and get answers grounded in the information your team trusts.</p></div>
            <div className="flex gap-2">
              <button onClick={() => fileInput.current?.click()} disabled={busy} className="inline-flex items-center gap-2 rounded-xl bg-forest px-4 py-2.5 text-xs font-semibold text-white shadow-sm transition hover:bg-[#174f3a] disabled:opacity-50"><FileUp size={15} /> Add documents</button>
              <input ref={fileInput} type="file" accept=".pdf,.txt" multiple className="hidden" onChange={uploadFiles} />
            </div>
          </div>

          {error && <div role="alert" className="mb-5 flex items-start justify-between gap-3 rounded-xl border border-red-100 bg-red-50 px-4 py-3 text-xs text-red-700"><span>{error}</span><button onClick={() => setError("")} aria-label="Dismiss"><X size={15} /></button></div>}
          {notice && <div role="status" className="mb-5 flex items-center gap-2 rounded-xl border border-emerald-100 bg-emerald-50 px-4 py-3 text-xs text-emerald-800"><Check size={15} />{notice}</div>}

          <section className="grid gap-4 sm:grid-cols-3">
            <Metric icon={<FileText size={17} />} label="Indexed documents" value={loading ? "—" : totalDocuments.toString()} detail="Available in your workspace" />
            <Metric icon={<Layers3 size={17} />} label="Knowledge chunks" value={loading ? "—" : totalChunks.toLocaleString()} detail="Searchable content segments" />
            <Metric icon={<Activity size={17} />} label="Service status" value={apiOnline ? "Operational" : "Offline"} detail={apiOnline ? "Connected to your local API" : "Start the FastAPI server"} status={apiOnline} />
          </section>

          <section className="mt-6 grid gap-5 xl:grid-cols-[1.25fr_.75fr]">
            <div className="rounded-2xl border border-line bg-white p-5 shadow-soft sm:p-6">
              <div className="mb-5 flex items-center justify-between"><div><div className="text-sm font-bold tracking-tight">Ask your knowledge base</div><div className="mt-1 text-[11px] text-muted">Get a grounded answer with supporting sources.</div></div><div className="flex items-center gap-2"><button type="button" onClick={createConversation} disabled={busy} className="rounded-lg border border-line px-2.5 py-2 text-[10px] font-semibold text-muted hover:bg-canvas disabled:opacity-40">New chat</button><span className="rounded-lg bg-mint p-2 text-forest"><Sparkles size={17} /></span></div></div>
              <form onSubmit={askQuestion}>
                <textarea value={question} onChange={(e) => setQuestion(e.target.value)} placeholder="Ask something about your uploaded documents..." rows={3} className="w-full resize-none rounded-xl border border-line bg-[#fbfcfa] p-4 text-[13px] leading-6 outline-none transition placeholder:text-[#a1aaa3] focus:border-[#8bb49b] focus:ring-4 focus:ring-mint" />
                <div className="mt-3 flex items-center justify-between"><span className="text-[10px] text-muted">Answers use your indexed documents as context.</span><button disabled={busy || !question.trim() || !apiOnline} className="inline-flex items-center gap-2 rounded-lg bg-forest px-3.5 py-2 text-[11px] font-semibold text-white hover:bg-[#174f3a] disabled:cursor-not-allowed disabled:opacity-40">{busy ? <LoaderCircle size={14} className="animate-spin" /> : <Send size={13} />} Ask question</button></div>
              </form>
              {conversation.length > 0 && <div className="mt-5 space-y-4" aria-live="polite">{conversation.map((turn, index) => <div key={index} className="space-y-3"><div className="ml-auto max-w-[90%] rounded-xl bg-[#eef4ef] px-4 py-3"><div className="mb-1 text-[9px] font-bold uppercase tracking-wider text-muted">You</div><p className="whitespace-pre-wrap text-[13px] leading-5 text-ink">{turn.question}</p></div><div className="max-w-[96%] rounded-xl border border-[#dcebe1] bg-[#f8fbf8] p-4"><div className="mb-2 flex items-center gap-2 text-[10px] font-bold uppercase tracking-wider text-forest"><Sparkles size={13} /> KnowledgeOps answer</div><p className="whitespace-pre-wrap text-[13px] leading-6 text-[#33443a]">{turn.answer}</p>{turn.sources.length > 0 && <div className="mt-4 border-t border-[#e2ece5] pt-3"><div className="mb-2 text-[10px] font-bold uppercase tracking-wider text-muted">Sources</div><div className="space-y-2">{turn.sources.map((source, i) => <Source key={i} source={source} />)}</div></div>}</div></div>)}</div>}
            </div>

            <div className="rounded-2xl border border-line bg-white p-5 shadow-soft sm:p-6">
              <div className="mb-4 flex items-center justify-between"><div><div className="text-sm font-bold tracking-tight">Quick search</div><div className="mt-1 text-[11px] text-muted">Find relevant passages instantly.</div></div><Search size={17} className="text-muted" /></div>
              <form onSubmit={runSearch} className="flex gap-2"><div className="relative min-w-0 flex-1"><Search size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-[#a0aaa3]" /><input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search your knowledge..." className="h-10 w-full rounded-lg border border-line bg-[#fbfcfa] pl-9 pr-3 text-xs outline-none focus:border-[#8bb49b]" /></div><button disabled={busy || !query.trim() || !apiOnline} aria-label="Search" className="grid h-10 w-10 place-items-center rounded-lg bg-[#eaf3ed] text-forest hover:bg-mint disabled:opacity-40"><ArrowUpRight size={17} /></button></form>
              {searchResults.length > 0 ? <div className="mt-4 space-y-3">{searchResults.slice(0, 3).map((item, i) => <Source key={i} source={item} />)}</div> : <div className="mt-5 rounded-xl bg-[#f8faf7] px-4 py-5 text-center"><div className="mx-auto mb-2 grid h-9 w-9 place-items-center rounded-full bg-white text-muted"><Search size={16} /></div><p className="text-[11px] text-muted">Your search results will appear here.</p></div>}
              {searchResults.length > 0 && <button onClick={() => setActiveTab("search")} className="mt-3 text-[11px] font-semibold text-forest hover:underline">View search results</button>}
            </div>
          </section>

          <section className="mt-6 overflow-hidden rounded-2xl border border-line bg-white shadow-soft">
            <div className="flex flex-col justify-between gap-3 border-b border-line px-5 py-4 sm:flex-row sm:items-center sm:px-6"><div><div className="text-sm font-bold tracking-tight">Your documents</div><div className="mt-1 text-[11px] text-muted">The source material powering your knowledge base.</div></div><button onClick={() => fileInput.current?.click()} className="inline-flex items-center gap-2 self-start rounded-lg border border-line px-3 py-2 text-[11px] font-semibold text-[#4f5d53] hover:bg-canvas"><UploadCloud size={14} /> Upload files</button></div>
            {loading ? <div className="flex items-center justify-center gap-2 py-12 text-xs text-muted"><LoaderCircle size={16} className="animate-spin" /> Loading documents...</div> : recentDocuments.length === 0 ? <div className="px-5 py-12 text-center"><div className="mx-auto mb-3 grid h-11 w-11 place-items-center rounded-xl bg-mint text-forest"><BookOpen size={19} /></div><div className="text-sm font-semibold">Your knowledge base is ready for its first document</div><p className="mt-1 text-xs text-muted">Upload a PDF or TXT file to start searching your knowledge.</p><button onClick={() => fileInput.current?.click()} className="mt-4 rounded-lg bg-forest px-4 py-2 text-xs font-semibold text-white">Add your first document</button></div> : <div className="divide-y divide-line">{recentDocuments.map((doc) => <div key={doc.filename} className="flex items-center gap-3 px-5 py-3.5 sm:px-6"><div className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-[#f0f4ef] text-forest"><FileText size={16} /></div><div className="min-w-0 flex-1"><div className="truncate text-xs font-semibold text-ink">{doc.filename}</div><div className="mt-1 text-[10px] text-muted">{doc.chunk_count} indexed chunks</div></div><span className="hidden rounded-full bg-mint px-2.5 py-1 text-[10px] font-semibold text-forest sm:inline-flex">Indexed</span>{doc.can_manage && <button onClick={() => void openDocumentAccess(doc.filename)} disabled={busy} className="rounded-lg border border-line px-2.5 py-2 text-[10px] font-semibold text-[#526157] hover:bg-canvas disabled:opacity-40"><ShieldCheck size={13} className="mr-1 inline" />Access</button>}<button onClick={() => deleteDocument(doc.filename)} disabled={busy || !doc.can_manage} aria-label={`Delete ${doc.filename}`} className="rounded-lg p-2 text-muted hover:bg-red-50 hover:text-red-600 disabled:opacity-40"><X size={15} /></button></div>)}</div>}
            {documents.length > 5 && <div className="border-t border-line px-6 py-3 text-center text-[11px] text-muted">Showing 5 of {documents.length} documents</div>}
          </section>

          {activeTab === "search" && <section className="mt-6 rounded-2xl border border-line bg-white p-5 shadow-soft sm:p-6"><div className="mb-4 flex items-center gap-2"><Search size={17} className="text-forest" /><h2 className="text-sm font-bold">Knowledge search results</h2></div>{searchResults.length ? <div className="space-y-3">{searchResults.map((item, i) => <Source key={i} source={item} />)}</div> : <p className="text-xs text-muted">Enter a search above to retrieve matching passages.</p>}</section>}

          <footer className="flex flex-col justify-between gap-2 py-8 text-[10px] text-[#98a29a] sm:flex-row"><span>KnowledgeOps AI · Early access workspace</span><span className="flex items-center gap-1.5"><Command size={11} /> Built for explainable, grounded AI</span></footer>
        </div>
      </main>
      {accessDocument && <div className="fixed inset-0 z-40 flex items-center justify-center bg-black/40 p-4" role="dialog" aria-modal="true" aria-labelledby="document-access-title">
        <div className="w-full max-w-lg rounded-2xl border border-line bg-white p-5 shadow-2xl sm:p-6">
          <div className="flex items-start justify-between gap-4">
            <div><div className="flex items-center gap-2 text-sm font-bold" id="document-access-title"><ShieldCheck size={17} className="text-forest" /> Manage document access</div><p className="mt-1 break-all text-xs text-muted">{accessDocument}</p></div>
            <button onClick={() => setAccessDocument(null)} className="rounded-lg p-2 text-muted hover:bg-canvas" aria-label="Close access dialog"><X size={16} /></button>
          </div>
          <div className="mt-5 rounded-xl bg-[#f7faf7] p-4">
            <div className="text-xs font-semibold text-ink">Share with a tenant principal</div>
            <p className="mt-1 text-[10px] leading-5 text-muted">Enter the exact subject configured for that person in the API's tenant identity mapping.</p>
            <div className="mt-3 flex flex-col gap-2 sm:flex-row">
              <input value={accessSubject} onChange={(event) => setAccessSubject(event.target.value)} placeholder="Principal subject" className="min-w-0 flex-1 rounded-lg border border-line bg-white px-3 py-2 text-xs outline-none focus:border-forest" />
              <select value={accessLevel} onChange={(event) => setAccessLevel(event.target.value as "read" | "write")} className="rounded-lg border border-line bg-white px-3 py-2 text-xs">
                <option value="read">Can read</option>
                <option value="write">Can manage and share</option>
              </select>
              <button onClick={() => void grantDocumentAccess()} disabled={accessLoading || !accessSubject.trim()} className="rounded-lg bg-forest px-4 py-2 text-xs font-semibold text-white disabled:opacity-40">Share</button>
            </div>
          </div>
          <div className="mt-5">
            <div className="mb-2 text-xs font-semibold text-ink">Current access</div>
            {accessLoading && accessPermissions.length === 0 ? <div className="py-5 text-center text-xs text-muted">Loading permissions...</div> : accessPermissions.length === 0 ? <div className="rounded-lg border border-dashed border-line px-3 py-5 text-center text-xs text-muted">No explicit grants. This document may be a legacy tenant-shared item.</div> : <div className="divide-y divide-line rounded-xl border border-line">
              {accessPermissions.map((item) => <div key={item.subject} className="flex items-center gap-3 px-3 py-3">
                <div className="min-w-0 flex-1"><div className="truncate text-xs font-semibold text-ink">{item.subject}</div><div className="mt-0.5 text-[10px] capitalize text-muted">{item.permission} · granted by {item.granted_by}</div></div>
                {item.permission === "owner" ? <span className="rounded-full bg-mint px-2 py-1 text-[9px] font-bold text-forest">Owner</span> : <button onClick={() => void revokeDocumentAccess(item.subject)} disabled={accessLoading} className="rounded-lg px-2.5 py-1.5 text-[10px] font-semibold text-red-600 hover:bg-red-50 disabled:opacity-40">Revoke</button>}
              </div>)}
            </div>}
          </div>
          <div className="mt-5 flex justify-end"><button onClick={() => setAccessDocument(null)} className="rounded-lg border border-line px-4 py-2 text-xs font-semibold text-[#526157] hover:bg-canvas">Done</button></div>
        </div>
      </div>}
      {busy && <div className="fixed bottom-5 right-5 z-30 flex items-center gap-2 rounded-full border border-line bg-white px-4 py-2.5 text-xs font-semibold text-ink shadow-soft"><LoaderCircle size={14} className="animate-spin text-forest" /> Working...</div>}
    </div>
  );
}

function Metric({ icon, label, value, detail, status }: { icon: React.ReactNode; label: string; value: string; detail: string; status?: boolean }) {
  return <div className="rounded-2xl border border-line bg-white p-5 shadow-soft"><div className="mb-4 flex items-center justify-between"><span className="text-[11px] font-medium text-muted">{label}</span><span className="rounded-lg bg-[#f2f6f2] p-2 text-forest">{icon}</span></div><div className={`text-[25px] font-bold tracking-[-.04em] ${status === false ? "text-amber-600" : "text-ink"}`}>{value}</div><div className="mt-1 text-[10px] text-muted">{detail}</div></div>;
}

function Source({ source }: { source: SearchResult }) {
  return <div className="rounded-xl border border-line bg-white p-3"><div className="mb-1.5 flex items-center justify-between gap-2"><span className="flex min-w-0 items-center gap-1.5 truncate text-[10px] font-semibold text-forest"><FileText size={12} />{source.source || "Knowledge source"}</span><span className="shrink-0 rounded-full bg-mint px-2 py-0.5 text-[9px] font-semibold text-forest">{formatScore(source.score)}</span></div><p className="line-clamp-3 text-[11px] leading-5 text-[#647168]">{source.text || "Relevant passage retrieved from your documents."}</p></div>;
}
