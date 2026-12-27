"use client";

import { FormEvent, useEffect, useState } from "react";
import Link from "next/link";
import AuthControls from "../components/auth-controls";
import {
  Activity, ArrowLeft, ArrowRight, Check, CheckCircle2, CircleAlert,
  BarChart3, ClipboardCheck, FileText, LoaderCircle, Play, ShieldCheck, Sparkles, Workflow, X
} from "lucide-react";

type Evidence = { source?: string; text?: string; score?: number };
type Stage = {
  name: string;
  agent: string;
  status: string;
  started_at: string;
  completed_at: string;
  duration_ms: number;
  details: string;
};
type WorkflowReview = { decision: "approved" | "rejected"; note: string; reviewed_at: string; reviewer_id: string };
type CurrentPrincipal = { tenant_id: string; subject: string; role: "admin" | "operator" | "reviewer" | "viewer"; auth_method?: string };
type RunSummary = {
  run_id: string;
  workflow: string;
  question: string;
  status: "completed" | "needs_review";
  started_at: string;
  completed_at: string;
  quality: { passed: boolean };
  metrics: { elapsed_ms: number; retrieved_chunks: number };
};

type ResearchRun = {
  run_id: string;
  workflow: string;
  status: "completed" | "needs_review";
  started_at: string;
  completed_at: string;
  answer: string;
  sources: Evidence[];
  stages: Stage[];
  plan?: { queries: string[]; used_fallback: boolean };
  quality: {
    passed: boolean;
    citations_found: string[];
    invalid_citations: string[];
    missing_citations: boolean;
    reviewer_type: string;
    grounding_review?: {
      verdict: "supported" | "unsupported" | "uncertain" | "unavailable" | "skipped";
      supported_claims: string[];
      unsupported_claims: string[];
      uncertain_claims: string[];
      reasoning: string;
      model: string | null;
    };
  };
  review?: WorkflowReview | null;
  metrics: {
    retrieved_chunks: number;
    elapsed_ms: number;
    token_usage: number | null;
    cost_usd: number | null;
    usage_note: string;
  };
};

const API_BASE = (process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000").replace(/\/$/, "");

const API_KEY = process.env.NEXT_PUBLIC_API_KEY || "";

function apiFetch(input: string, init?: RequestInit) {
  const headers = new Headers(init?.headers);
  if (API_KEY) headers.set("X-API-Key", API_KEY);
  return fetch(input, { ...init, headers, credentials: "include" });
}

function duration(value: number) {
  return value < 1000 ? `${Math.round(value)} ms` : `${(value / 1000).toFixed(2)} s`;
}

export default function AgentOperationsPage() {
  const [question, setQuestion] = useState("");
  const [topK, setTopK] = useState("4");
  const [run, setRun] = useState<ResearchRun | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [history, setHistory] = useState<RunSummary[]>([]);
  const [historyLoading, setHistoryLoading] = useState(true);
  const [pendingReviews, setPendingReviews] = useState<RunSummary[]>([]);
  const [reviewNote, setReviewNote] = useState("");
  const [reviewBusy, setReviewBusy] = useState(false);
  const [principal, setPrincipal] = useState<CurrentPrincipal | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function loadWorkspace() {
      try {
        const [identityResponse, historyResponse] = await Promise.all([
          apiFetch(`${API_BASE}/auth/me`),
          apiFetch(`${API_BASE}/workflows/runs?limit=20`)
        ]);
        if (!identityResponse.ok || !historyResponse.ok) {
          throw new Error("Could not load the authenticated workspace.");
        }
        const [identity, historyData] = await Promise.all([
          identityResponse.json() as Promise<CurrentPrincipal>,
          historyResponse.json() as Promise<{ runs: RunSummary[] }>
        ]);
        let reviewData: { runs: RunSummary[] } = { runs: [] };
        if (identity.role === "reviewer" || identity.role === "admin") {
          const reviewResponse = await apiFetch(`${API_BASE}/workflows/reviews/pending?limit=20`);
          if (!reviewResponse.ok) throw new Error("Could not load pending reviews.");
          reviewData = await reviewResponse.json() as { runs: RunSummary[] };
        }
        if (!cancelled) {
          setPrincipal(identity);
          setHistory(historyData.runs);
          setPendingReviews(reviewData.runs);
        }
      } catch {
        if (!cancelled) {
          setHistory([]);
          setPendingReviews([]);
        }
      } finally {
        if (!cancelled) setHistoryLoading(false);
      }
    }
    void loadWorkspace();
    return () => { cancelled = true; };
  }, []);

  async function openSavedRun(runId: string) {
    setError("");
    try {
      const response = await apiFetch(`${API_BASE}/workflows/runs/${encodeURIComponent(runId)}`);
      if (!response.ok) throw new Error("Could not load the selected workflow run.");
      setRun(await response.json() as ResearchRun);
      setReviewNote("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load the selected workflow run.");
    }
  }

  async function decideReview(decision: "approved" | "rejected") {
    if (!run || reviewBusy || run.review) return;
    setReviewBusy(true);
    setError("");
    try {
      const response = await apiFetch(`${API_BASE}/workflows/runs/${encodeURIComponent(run.run_id)}/review`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ decision, note: reviewNote.trim() })
      });
      const body = await response.json().catch(() => null);
      if (!response.ok) throw new Error(body?.detail || `Review decision failed (${response.status}).`);
      setRun({ ...run, review: body.review });
      setReviewNote("");
      const [historyResponse, pendingResponse] = await Promise.all([
        apiFetch(`${API_BASE}/workflows/runs?limit=20`),
        apiFetch(`${API_BASE}/workflows/reviews/pending?limit=20`)
      ]);
      if (historyResponse.ok) setHistory((await historyResponse.json()).runs as RunSummary[]);
      if (pendingResponse.ok) setPendingReviews((await pendingResponse.json()).runs as RunSummary[]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the review decision.");
    } finally {
      setReviewBusy(false);
    }
  }

  async function startRun(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!question.trim() || busy) return;
    setBusy(true);
    setError("");
    setRun(null);
    try {
      const response = await apiFetch(`${API_BASE}/workflows/research`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: question.trim(), top_k: Number(topK) })
      });
      if (!response.ok) {
        const body = await response.json().catch(() => null);
        throw new Error(body?.detail || `Workflow request failed (${response.status})`);
      }
      setRun(await response.json() as ResearchRun);
      const [historyResponse, pendingResponse] = await Promise.all([
        apiFetch(`${API_BASE}/workflows/runs?limit=20`),
        apiFetch(`${API_BASE}/workflows/reviews/pending?limit=20`)
      ]);
      if (historyResponse.ok) {
        const historyData = await historyResponse.json() as { runs: RunSummary[] };
        setHistory(historyData.runs);
      }
      if (pendingResponse.ok) {
        const pendingData = await pendingResponse.json() as { runs: RunSummary[] };
        setPendingReviews(pendingData.runs);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start the research workflow.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="min-h-screen bg-[#f6f8f5] text-[#17211d]">
      <header className="border-b border-[#e5ebe5] bg-white">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-5 py-5 sm:px-8">
          <div className="flex items-center gap-3">
            <span className="grid h-10 w-10 place-items-center rounded-xl bg-[#205b43] text-white"><Workflow size={19} /></span>
            <div><div className="text-sm font-bold">KnowledgeOps <span className="text-[#205b43]">AI</span></div><div className="text-[10px] font-semibold uppercase tracking-[.14em] text-[#87938a]">Agent operations</div></div>
          </div>
          <div className="flex items-center gap-2"><AuthControls /><Link href="/agents/evaluations" className="inline-flex items-center gap-2 rounded-lg bg-[#edf5ef] px-3 py-2 text-xs font-semibold text-[#205b43] hover:bg-[#e2efe5]"><BarChart3 size={14} /> Evaluation lab</Link><Link href="/" className="inline-flex items-center gap-2 rounded-lg border border-[#e3e9e3] px-3 py-2 text-xs font-semibold text-[#526157] hover:bg-[#f7faf7]"><ArrowLeft size={14} /> Workspace</Link></div>
        </div>
      </header>

      <div className="mx-auto max-w-6xl px-5 py-9 sm:px-8">
        <div className="mb-8">
          <div className="mb-2 flex items-center gap-2 text-[11px] font-bold uppercase tracking-[.16em] text-[#276348]"><Activity size={14} /> Workflow control plane</div>
          <h1 className="text-3xl font-bold tracking-[-.04em] sm:text-4xl">Agent operations</h1>
          <p className="mt-2 max-w-2xl text-sm leading-6 text-[#718076]">Run an evidence-grounded research workflow and inspect each stage, its supporting passages, and citation quality checks.</p>
          {principal && <p className="mt-2 text-[10px] text-[#87938a]">Signed in as {principal.subject} · {principal.role}</p>}
        </div>

        <section className="mb-5 rounded-2xl border border-[#e2e9e2] bg-white p-5 shadow-sm">
          <div className="mb-3 flex items-center justify-between gap-3">
            <div><h2 className="text-sm font-bold">Human review queue</h2><p className="mt-0.5 text-[11px] text-[#87938a]">Quality-flagged runs awaiting a decision</p></div>
            <span className="rounded-full bg-amber-50 px-2.5 py-1 text-[10px] font-bold text-amber-700">{pendingReviews.length} pending</span>
          </div>
          {pendingReviews.length ? <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
            {pendingReviews.map((item) => <button key={item.run_id} type="button" onClick={() => void openSavedRun(item.run_id)} className="rounded-xl border border-amber-100 bg-amber-50/40 p-3 text-left transition hover:border-amber-300 hover:bg-amber-50">
              <div className="flex items-center gap-2 text-[10px] font-bold text-amber-700"><ClipboardCheck size={13} /> Awaiting decision</div>
              <p className="mt-2 line-clamp-2 text-xs font-semibold leading-5 text-[#3d4c41]">{item.question}</p>
              <div className="mt-2 text-[10px] text-[#87938a]">{new Date(item.started_at).toLocaleString()} · {item.metrics.retrieved_chunks} passages</div>
            </button>)}
          </div> : <p className="rounded-xl bg-[#fbfcfa] px-4 py-5 text-center text-xs text-[#87938a]">{historyLoading ? "Loading pending reviews…" : "No workflow runs are waiting for a human decision."}</p>}
        </section>

        <section className="mb-5 rounded-2xl border border-[#e2e9e2] bg-white p-5 shadow-sm">
          <div className="mb-3 flex items-center justify-between gap-3">
            <div><h2 className="text-sm font-bold">Recent workflow runs</h2><p className="mt-0.5 text-[11px] text-[#87938a]">Saved executions from this knowledge workspace</p></div>
            <span className="text-[10px] font-semibold text-[#87938a]">{historyLoading ? "Loading…" : `${history.length} saved`}</span>
          </div>
          {history.length ? <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
            {history.map((item) => <button key={item.run_id} type="button" onClick={() => void openSavedRun(item.run_id)} className="rounded-xl border border-[#e5ebe5] bg-[#fbfcfa] p-3 text-left transition hover:border-[#a9c5b0] hover:bg-[#f5f9f5]">
              <div className="flex items-center justify-between gap-2"><span className="text-[10px] font-bold text-[#276348]">{item.status === "completed" ? "Completed" : "Needs review"}</span><span className="text-[10px] text-[#87938a]">{duration(item.metrics.elapsed_ms)}</span></div>
              <p className="mt-2 line-clamp-2 text-xs font-semibold leading-5 text-[#3d4c41]">{item.question}</p>
              <div className="mt-2 text-[10px] text-[#87938a]">{new Date(item.started_at).toLocaleString()} · {item.metrics.retrieved_chunks} passages</div>
            </button>)}
          </div> : <p className="rounded-xl bg-[#fbfcfa] px-4 py-5 text-center text-xs text-[#87938a]">{historyLoading ? "Loading saved runs…" : "No saved workflow runs yet. Launch a workflow to create the first one."}</p>}
        </section>

        <div className="grid gap-5 lg:grid-cols-[.85fr_1.15fr]">
          <section className="h-fit rounded-2xl border border-[#e2e9e2] bg-white p-5 shadow-sm sm:p-6">
            <div className="mb-5 flex items-center gap-2"><span className="rounded-lg bg-[#edf5ef] p-2 text-[#276348]"><Sparkles size={17} /></span><div><h2 className="text-sm font-bold">Launch research workflow</h2><p className="mt-0.5 text-[11px] text-[#87938a]">Configure and execute a new run</p></div></div>
            <form onSubmit={startRun} className="space-y-4">
              <label className="block"><span className="mb-2 block text-xs font-semibold text-[#48564c]">Research question</span><textarea value={question} onChange={(event) => setQuestion(event.target.value)} rows={5} maxLength={4000} placeholder="What do our documents say about..." className="w-full resize-y rounded-xl border border-[#dfe7df] bg-[#fbfcfa] p-3 text-sm leading-6 outline-none focus:border-[#80aa8e] focus:ring-4 focus:ring-[#eaf3ed]" /></label>
              <label className="block"><span className="mb-2 block text-xs font-semibold text-[#48564c]">Evidence passages</span><select value={topK} onChange={(event) => setTopK(event.target.value)} className="h-10 w-full rounded-lg border border-[#dfe7df] bg-white px-3 text-sm outline-none focus:border-[#80aa8e]"><option value="3">3 passages</option><option value="4">4 passages</option><option value="5">5 passages</option><option value="6">6 passages</option><option value="8">8 passages</option><option value="10">10 passages</option></select></label>
              <button type="submit" disabled={busy || !question.trim()} className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-[#205b43] px-4 py-3 text-xs font-bold text-white transition hover:bg-[#174a36] disabled:cursor-not-allowed disabled:opacity-50">{busy ? <><LoaderCircle size={15} className="animate-spin" /> Running workflow...</> : <><Play size={14} /> Run research workflow <ArrowRight size={14} /></>}</button>
            </form>
            {error && <div role="alert" className="mt-4 flex gap-2 rounded-xl border border-red-100 bg-red-50 p-3 text-xs leading-5 text-red-700"><CircleAlert size={15} className="mt-0.5 shrink-0" />{error}</div>}
            <div className="mt-5 rounded-xl bg-[#f6f8f5] p-3 text-[11px] leading-5 text-[#77847a]">Runs require at least one indexed document. Workflow executions are saved and can be reopened from Recent workflow runs.</div>
          </section>

          <section className="rounded-2xl border border-[#e2e9e2] bg-white p-5 shadow-sm sm:p-6">
            <div className="mb-5 flex items-center justify-between"><div><h2 className="text-sm font-bold">Execution trace</h2><p className="mt-0.5 text-[11px] text-[#87938a]">Stage-by-stage workflow visibility</p></div><span className="rounded-full bg-[#f1f4f1] px-2.5 py-1 text-[10px] font-semibold text-[#68766c]">{run ? "Latest run" : "Awaiting run"}</span></div>
            {!run && !busy ? <div className="grid min-h-[310px] place-items-center rounded-xl border border-dashed border-[#dce5dc] bg-[#fbfcfa] px-6 text-center"><div><div className="mx-auto mb-3 grid h-11 w-11 place-items-center rounded-xl bg-[#edf5ef] text-[#276348]"><Workflow size={20} /></div><div className="text-sm font-semibold">No workflow execution yet</div><p className="mt-1 max-w-xs text-xs leading-5 text-[#87938a]">Submit a research question to see agents, timings, evidence, and citation review results here.</p></div></div> : busy ? <div className="grid min-h-[310px] place-items-center text-center"><div><LoaderCircle size={28} className="mx-auto animate-spin text-[#276348]" /><p className="mt-3 text-xs font-semibold text-[#526157]">Executing research workflow</p><p className="mt-1 text-[11px] text-[#87938a]">Retrieving evidence and reviewing citations...</p></div></div> : run && <div>
              <div className="mb-4 flex flex-wrap items-center gap-2"><span className={`rounded-full px-2.5 py-1 text-[10px] font-bold ${run.status === "completed" ? "bg-emerald-50 text-emerald-700" : "bg-amber-50 text-amber-700"}`}>{run.status === "completed" ? "Completed" : "Needs review"}</span><span className="text-[10px] text-[#87938a]">Run ID · {run.run_id}</span></div>
              <div className="mb-5 grid grid-cols-3 gap-2">
                <MiniMetric label="Duration" value={duration(run.metrics.elapsed_ms)} />
                <MiniMetric label="Evidence" value={String(run.metrics.retrieved_chunks)} />
                <MiniMetric label="Citations" value={String(run.quality.citations_found.length)} />
              </div>
              {run.plan && <div className="mb-4 rounded-xl border border-[#e4ebe4] bg-[#fbfcfa] p-3.5"><div className="mb-2 text-[10px] font-bold uppercase tracking-wider text-[#718076]">Research plan {run.plan.used_fallback ? "· original-question fallback" : ""}</div><div className="flex flex-wrap gap-2">{run.plan.queries.map((query) => <span key={query} className="rounded-lg bg-[#edf5ef] px-2.5 py-1.5 text-[10px] font-medium text-[#276348]">{query}</span>)}</div></div>}
              <div className="space-y-3">
                {run.stages.map((stage, index) => <div key={stage.name} className="relative rounded-xl border border-[#e4ebe4] p-3.5"><div className="flex items-start gap-3"><span className={`grid h-8 w-8 shrink-0 place-items-center rounded-lg ${stage.status === "completed" || stage.status === "passed" ? "bg-[#edf5ef] text-[#276348]" : "bg-amber-50 text-amber-700"}`}>{stage.status === "completed" || stage.status === "passed" ? <CheckCircle2 size={16} /> : <CircleAlert size={16} />}</span><div className="min-w-0 flex-1"><div className="flex flex-wrap items-center justify-between gap-2"><div className="text-xs font-bold">{stage.agent}</div><span className="text-[10px] font-semibold text-[#87938a]">{duration(stage.duration_ms)}</span></div><div className="mt-1 text-[10px] font-medium text-[#718076]">{stage.name.replaceAll("_", " ")} · {stage.status.replaceAll("_", " ")}</div><p className="mt-2 text-[11px] leading-5 text-[#647168]">{stage.details}</p></div></div>{index < run.stages.length - 1 && <div className="absolute -bottom-3 left-[27px] z-10 h-3 w-px bg-[#dce5dc]" />}</div>)}
              </div>
            </div>}
          </section>
        </div>

        {run && <div className="mt-5 grid gap-5 lg:grid-cols-[1.15fr_.85fr]">
          <section className="rounded-2xl border border-[#e2e9e2] bg-white p-5 shadow-sm sm:p-6"><div className="mb-4 flex items-center gap-2"><Sparkles size={16} className="text-[#276348]" /><h2 className="text-sm font-bold">Synthesized answer</h2></div><p className="whitespace-pre-wrap text-sm leading-7 text-[#3d4c41]">{run.answer}</p></section>
          <section className="rounded-2xl border border-[#e2e9e2] bg-white p-5 shadow-sm sm:p-6"><div className="mb-4 flex items-center gap-2"><ShieldCheck size={16} className="text-[#276348]" /><h2 className="text-sm font-bold">Citation quality review</h2></div><div className="flex items-center gap-2 text-xs font-semibold">{run.quality.passed ? <CheckCircle2 size={15} className="text-emerald-600" /> : <CircleAlert size={15} className="text-amber-600" />}{run.quality.passed ? "All citations matched retrieved evidence" : "Review recommended"}</div><div className="mt-3 space-y-2 text-[11px] text-[#718076]"><p>Reviewer: <span className="font-semibold text-[#3d4c41]">{run.quality.reviewer_type}</span></p><p>Missing citations: <span className="font-semibold text-[#3d4c41]">{run.quality.missing_citations ? "Yes" : "No"}</span></p>{run.quality.citations_found.length > 0 && <p>Verified sources: <span className="font-semibold text-[#3d4c41]">{run.quality.citations_found.join(", ")}</span></p>}{run.quality.invalid_citations.length > 0 && <p className="text-amber-700">Unverified: {run.quality.invalid_citations.join(", ")}</p>}</div>{run.quality.grounding_review && <div className="mt-4 rounded-xl border border-[#e4ebe4] bg-[#fbfcfa] p-3"><div className="flex items-center justify-between gap-2"><span className="text-[10px] font-bold uppercase tracking-wider text-[#718076]">Semantic grounding</span><span className="text-[10px] font-bold capitalize text-[#3d4c41]">{run.quality.grounding_review.verdict.replaceAll("_", " ")}</span></div><p className="mt-2 text-[11px] leading-5 text-[#647168]">{run.quality.grounding_review.reasoning}</p>{run.quality.grounding_review.unsupported_claims.length > 0 && <div className="mt-2"><p className="text-[10px] font-bold text-amber-700">Unsupported claims</p><ul className="mt-1 list-disc space-y-1 pl-4 text-[11px] text-[#647168]">{run.quality.grounding_review.unsupported_claims.map((claim, index) => <li key={index}>{claim}</li>)}</ul></div>}{run.quality.grounding_review.uncertain_claims.length > 0 && <div className="mt-2"><p className="text-[10px] font-bold text-amber-700">Uncertain claims</p><ul className="mt-1 list-disc space-y-1 pl-4 text-[11px] text-[#647168]">{run.quality.grounding_review.uncertain_claims.map((claim, index) => <li key={index}>{claim}</li>)}</ul></div>}<p className="mt-2 text-[10px] text-[#87938a]">Model: {run.quality.grounding_review.model || "Unavailable"}. This is an advisory model review, not proof of correctness.</p></div>}<div className="mt-4 border-t border-[#e8eee8] pt-3 text-[10px] leading-5 text-[#87938a]">{run.metrics.usage_note}</div>
            {run.status === "needs_review" && <div className="mt-4 rounded-xl border border-amber-200 bg-amber-50/50 p-3">
              <div className="flex items-center gap-2 text-xs font-bold text-amber-800"><ClipboardCheck size={15} /> Human review decision</div>
              {run.review ? <div className="mt-2">
                <div className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[10px] font-bold ${run.review.decision === "approved" ? "bg-emerald-50 text-emerald-700" : "bg-red-50 text-red-700"}`}>{run.review.decision === "approved" ? <Check size={12} /> : <X size={12} />}{run.review.decision === "approved" ? "Approved" : "Rejected"}</div>
                {run.review.note && <p className="mt-2 text-[11px] leading-5 text-[#647168]">{run.review.note}</p>}
                <p className="mt-2 text-[10px] text-[#87938a]">Reviewed by {run.review.reviewer_id} · Recorded {new Date(run.review.reviewed_at).toLocaleString()}</p>
              </div> : principal?.role !== "reviewer" && principal?.role !== "admin" ? <p className="mt-2 text-[10px] leading-5 text-amber-800">A reviewer or admin principal must record this decision. Your current role is {principal?.role || "not available"}.</p> : <>
                <p className="mt-1 text-[10px] leading-5 text-amber-800">The automated citation check flagged this run. Inspect the answer and evidence before recording a decision.</p>
                <textarea value={reviewNote} onChange={(event) => setReviewNote(event.target.value)} maxLength={2000} rows={3} placeholder="Optional review note..." className="mt-3 w-full rounded-lg border border-amber-200 bg-white p-2.5 text-xs outline-none focus:border-amber-400" />
                <div className="mt-2 grid grid-cols-2 gap-2">
                  <button type="button" disabled={reviewBusy} onClick={() => void decideReview("approved")} className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-[#205b43] px-3 py-2.5 text-[10px] font-bold text-white disabled:opacity-50">{reviewBusy ? <LoaderCircle size={13} className="animate-spin" /> : <Check size={13} />} Approve</button>
                  <button type="button" disabled={reviewBusy} onClick={() => void decideReview("rejected")} className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-red-200 bg-white px-3 py-2.5 text-[10px] font-bold text-red-700 disabled:opacity-50">{reviewBusy ? <LoaderCircle size={13} className="animate-spin" /> : <X size={13} />} Reject</button>
                </div>
              </>}
            </div>}</section>
        </div>}

        {run && <section className="mt-5 rounded-2xl border border-[#e2e9e2] bg-white p-5 shadow-sm sm:p-6"><div className="mb-4 flex items-center gap-2"><FileText size={16} className="text-[#276348]" /><h2 className="text-sm font-bold">Retrieved evidence</h2><span className="rounded-full bg-[#f1f4f1] px-2 py-0.5 text-[10px] font-semibold text-[#68766c]">{run.sources.length} passages</span></div>{run.sources.length ? <div className="grid gap-3 md:grid-cols-2">{run.sources.map((source, index) => <article key={index} className="rounded-xl border border-[#e5ebe5] bg-[#fbfcfa] p-4"><div className="mb-2 flex items-center justify-between gap-2"><span className="truncate text-[11px] font-bold text-[#276348]">{source.source || "Knowledge source"}</span>{typeof source.score === "number" && <span className="shrink-0 rounded-full bg-[#edf5ef] px-2 py-1 text-[9px] font-semibold text-[#276348]">{Math.round(source.score * 100)}% match</span>}</div><p className="text-xs leading-6 text-[#647168]">{source.text}</p></article>)}</div> : <p className="text-xs text-[#87938a]">No supporting passages were retrieved for this run.</p>}</section>}
        <footer className="py-8 text-center text-[10px] text-[#98a29a]">KnowledgeOps AI · Workflow execution traces are saved to the local SQLite history store.</footer>
      </div>
    </main>
  );
}

function MiniMetric({ label, value }: { label: string; value: string }) {
  return <div className="rounded-xl bg-[#f6f8f5] p-3"><div className="text-[9px] font-semibold uppercase tracking-wider text-[#87938a]">{label}</div><div className="mt-1 text-lg font-bold tracking-tight text-[#26372d]">{value}</div></div>;
}
