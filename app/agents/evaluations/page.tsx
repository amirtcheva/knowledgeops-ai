"use client";

import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import AuthControls from "../../components/auth-controls";
import {
  Activity, ArrowLeft, BarChart3, CheckCircle2, CircleAlert,
  FileText, LoaderCircle, Play, RotateCcw, ShieldCheck
} from "lucide-react";

const API_BASE = (process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000").replace(/\/$/, "");

const API_KEY = process.env.NEXT_PUBLIC_API_KEY || "";

function apiFetch(input: string, init?: RequestInit) {
  const headers = new Headers(init?.headers);
  if (API_KEY) headers.set("X-API-Key", API_KEY);
  return fetch(input, { ...init, headers, credentials: "include" });
}

const retrievalExample = [
  {
    id: "replace-with-real-case",
    question: "What does the security policy require when a device is lost?",
    relevant_sources: ["security-policy.pdf"]
  },
  {
    id: "unanswerable-example",
    question: "What is the company's policy for lunar travel?",
    relevant_sources: []
  }
];

const groundingExample = [
  {
    id: "supported-example",
    question: "What authentication control is required?",
    answer: "Employees must use multi-factor authentication.",
    evidence: [{ source: "security-policy.pdf", text: "All employees must use multi-factor authentication when accessing company systems." }],
    expected_verdict: "supported"
  },
  {
    id: "unsupported-example",
    question: "What happens after a lost device is reported?",
    answer: "The employee is automatically terminated.",
    evidence: [{ source: "device-policy.pdf", text: "Employees must report lost devices to the security team immediately." }],
    expected_verdict: "unsupported"
  },
  {
    id: "uncertain-example",
    question: "How long are records retained?",
    answer: "Records are retained for seven years.",
    evidence: [{ source: "records-policy.pdf", text: "Records must be retained for the required statutory period." }],
    expected_verdict: "uncertain"
  }
];

const answerExample = [
  {
    id: "replace-with-real-case",
    question: "What does the security policy require when a device is lost?",
    relevant_sources: ["security-policy.pdf"],
    required_facts: ["Report lost devices immediately", "Notify the security team"],
    forbidden_facts: ["automatic termination"]
  },
  {
    id: "unanswerable-example",
    question: "What is the company's policy for lunar travel?",
    relevant_sources: [],
    required_facts: [],
    forbidden_facts: []
  }
];

type EvaluationResult = {
  id: string;
  question: string;
  passed: boolean;
  retrieved_sources?: string[];
  relevant_sources?: string[];
  first_relevant_rank?: number | null;
  missing_facts?: string[];
  forbidden_matches?: string[];
  invalid_citations?: string[];
  matched_facts?: string[];
  citations_found?: string[];
  abstained?: boolean;
  expected_unanswerable?: boolean;
  answer?: string;
  expected_verdict?: string;
  actual_verdict?: string;
  supported_claims?: string[];
  unsupported_claims?: string[];
  uncertain_claims?: string[];
  reasoning?: string;
  error_type?: string | null;
};

type EvaluationReport = {
  run_id?: string;
  evaluation_type: "retrieval" | "answer" | "grounding";
  dataset_size: number;
  top_k: number;
  metrics: Record<string, number | null>;
  confusion_matrix?: Record<string, Record<string, number>>;
  results: EvaluationResult[];
  evaluation_scope: string;
  notes: string[];
};

type EvaluationRunSummary = {
  run_id: string;
  evaluation_type: "retrieval" | "answer" | "grounding";
  status: string;
  started_at: string;
  completed_at: string;
  dataset_size: number;
  top_k: number;
  metrics: Record<string, number | null>;
};

function prettyMetric(key: string) {
  return key.replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function displayMetric(key: string, value: number | null) {
  if (value === null) return "N/A";
  const isRate = key.includes("rate") || key.includes("accuracy") || key.includes("coverage") || key.includes("pass_rate") || key.includes("precision") || key.includes("recall");
  if (isRate) return `${(value * 100).toFixed(1)}%`;
  return value.toLocaleString();
}

export default function EvaluationDashboardPage() {
  const [evaluationType, setEvaluationType] = useState<"retrieval" | "answer" | "grounding">("retrieval");
  const [topK, setTopK] = useState("5");
  const [dataset, setDataset] = useState(JSON.stringify(retrievalExample, null, 2));
  const [report, setReport] = useState<EvaluationReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [history, setHistory] = useState<EvaluationRunSummary[]>([]);
  const [historyBusy, setHistoryBusy] = useState(false);
  const [historyError, setHistoryError] = useState("");
  const [selectedRunId, setSelectedRunId] = useState("");

  const metricEntries = useMemo(
    () => report ? Object.entries(report.metrics).filter((entry): entry is [string, number | null] =>
      typeof entry[1] === "number" || entry[1] === null
    ) : [],
    [report]
  );

  const refreshHistory = useCallback(async () => {
    setHistoryBusy(true);
    setHistoryError("");
    try {
      const response = await apiFetch(`${API_BASE}/evaluations/runs?limit=20&offset=0`);
      const body = await response.json().catch(() => null);
      if (!response.ok) throw new Error(body?.detail || `History unavailable (${response.status}).`);
      setHistory(body.runs as EvaluationRunSummary[]);
    } catch (err) {
      setHistoryError(err instanceof Error ? err.message : "Could not load evaluation history.");
    } finally {
      setHistoryBusy(false);
    }
  }, []);

  useEffect(() => {
    void refreshHistory();
  }, [refreshHistory]);

  async function openSavedRun(runId: string) {
    setHistoryError("");
    setSelectedRunId(runId);
    try {
      const response = await apiFetch(`${API_BASE}/evaluations/runs/${encodeURIComponent(runId)}`);
      const body = await response.json().catch(() => null);
      if (!response.ok) throw new Error(body?.detail || `Could not load run (${response.status}).`);
      setReport({ ...body.report, evaluation_type: body.evaluation_type, run_id: body.run_id });
      setEvaluationType(body.evaluation_type);
      setTopK(String(body.top_k));
      setNotice(`Loaded saved evaluation ${runId.slice(0, 8)}.`);
    } catch (err) {
      setHistoryError(err instanceof Error ? err.message : "Could not load saved evaluation.");
    }
  }

  function changeEvaluationType(next: "retrieval" | "answer" | "grounding") {
    setEvaluationType(next);
    setDataset(JSON.stringify(next === "retrieval" ? retrievalExample : next === "answer" ? answerExample : groundingExample, null, 2));
    setReport(null);
    setError("");
    setNotice("");
  }

  async function runEvaluation(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setNotice("");
    setReport(null);

    let cases: unknown;
    try {
      cases = JSON.parse(dataset);
      if (!Array.isArray(cases) || cases.length === 0) {
        throw new Error("Dataset must be a non-empty JSON array.");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Dataset JSON is invalid.");
      return;
    }

    setBusy(true);
    try {
      const response = await apiFetch(`${API_BASE}/evaluations/run`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ evaluation_type: evaluationType, cases, top_k: Number(topK) })
      });
      const body = await response.json().catch(() => null);
      if (!response.ok) throw new Error(body?.detail || `Evaluation failed (${response.status}).`);
      setReport(body as EvaluationReport);
      setNotice("Evaluation completed. Review each case below, including any failed checks.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not run evaluation.");
    } finally {
      setBusy(false);
    }
  }

  function resetDataset() {
    setDataset(JSON.stringify(evaluationType === "retrieval" ? retrievalExample : evaluationType === "answer" ? answerExample : groundingExample, null, 2));
    setReport(null);
    setError("");
    setNotice("Restored the example dataset. Replace sample filenames and labels with your own corpus.");
  }

  return (
    <main className="min-h-screen bg-[#f6f8f5] text-[#17211d]">
      <header className="border-b border-[#e5ebe5] bg-white">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-5 py-5 sm:px-8">
          <div className="flex items-center gap-3">
            <span className="grid h-10 w-10 place-items-center rounded-xl bg-[#205b43] text-white"><BarChart3 size={19} /></span>
            <div><div className="text-sm font-bold">KnowledgeOps <span className="text-[#205b43]">AI</span></div><div className="text-[10px] font-semibold uppercase tracking-[.14em] text-[#87938a]">Evaluation lab</div></div>
          </div>
          <div className="flex items-center gap-2"><AuthControls /><Link href="/agents" className="inline-flex items-center gap-2 rounded-lg border border-[#e3e9e3] px-3 py-2 text-xs font-semibold text-[#526157] hover:bg-[#f7faf7]"><ArrowLeft size={14} /> Agent operations</Link></div>
        </div>
      </header>

      <div className="mx-auto max-w-6xl px-5 py-9 sm:px-8">
        <div className="mb-8">
          <div className="mb-2 flex items-center gap-2 text-[11px] font-bold uppercase tracking-[.16em] text-[#276348]"><Activity size={14} /> Quality and reliability</div>
          <h1 className="text-3xl font-bold tracking-[-.04em] sm:text-4xl">Evaluation lab</h1>
          <p className="mt-2 max-w-2xl text-sm leading-6 text-[#718076]">Run curated test cases against your indexed knowledge base. Inspect aggregate metrics and individual failures instead of relying on a single demo question.</p>
        </div>

        <div className="grid gap-5 lg:grid-cols-[.9fr_1.1fr]">
          <section className="h-fit rounded-2xl border border-[#e2e9e2] bg-white p-5 shadow-sm sm:p-6">
            <div className="mb-5 flex items-center gap-2"><span className="rounded-lg bg-[#edf5ef] p-2 text-[#276348]"><ShieldCheck size={17} /></span><div><h2 className="text-sm font-bold">Configure evaluation</h2><p className="mt-0.5 text-[11px] text-[#87938a]">Provide labels grounded in your own documents</p></div></div>
            <form onSubmit={runEvaluation} className="space-y-4">
              <div>
                <span className="mb-2 block text-xs font-semibold text-[#48564c]">Evaluation type</span>
                <div className="grid grid-cols-3 gap-2">
                  <button type="button" onClick={() => changeEvaluationType("retrieval")} className={`rounded-xl border px-3 py-3 text-left text-xs font-bold ${evaluationType === "retrieval" ? "border-[#80aa8e] bg-[#edf5ef] text-[#205b43]" : "border-[#dfe7df] text-[#718076] hover:bg-[#fbfcfa]"}`}>Retrieval quality<span className="mt-1 block text-[10px] font-normal">Did search find the expected source?</span></button>
                  <button type="button" onClick={() => changeEvaluationType("answer")} className={`rounded-xl border px-3 py-3 text-left text-xs font-bold ${evaluationType === "answer" ? "border-[#80aa8e] bg-[#edf5ef] text-[#205b43]" : "border-[#dfe7df] text-[#718076] hover:bg-[#fbfcfa]"}`}>Answer quality<span className="mt-1 block text-[10px] font-normal">Did the answer include expected facts?</span></button>
                  <button type="button" onClick={() => changeEvaluationType("grounding")} className={`rounded-xl border px-3 py-3 text-left text-xs font-bold ${evaluationType === "grounding" ? "border-[#80aa8e] bg-[#edf5ef] text-[#205b43]" : "border-[#dfe7df] text-[#718076] hover:bg-[#fbfcfa]"}`}>LLM judge<span className="mt-1 block text-[10px] font-normal">Does the judge match human labels?</span></button>
                </div>
              </div>
              {evaluationType === "grounding" ? <div className="rounded-lg bg-[#f6f8f5] px-3 py-3 text-[11px] leading-5 text-[#718076]">Grounding evaluation uses evidence embedded in each case; indexed documents and top-k retrieval are not used.</div> : <label className="block"><span className="mb-2 block text-xs font-semibold text-[#48564c]">Top-k passages</span><select value={topK} onChange={(event) => setTopK(event.target.value)} className="h-10 w-full rounded-lg border border-[#dfe7df] bg-white px-3 text-sm outline-none focus:border-[#80aa8e]"><option value="3">3 passages</option><option value="4">4 passages</option><option value="5">5 passages</option><option value="6">6 passages</option><option value="8">8 passages</option><option value="10">10 passages</option></select></label>}
              <label className="block"><span className="mb-2 block text-xs font-semibold text-[#48564c]">Evaluation dataset (JSON)</span><textarea value={dataset} onChange={(event) => setDataset(event.target.value)} rows={19} spellCheck={false} className="w-full resize-y rounded-xl border border-[#dfe7df] bg-[#fbfcfa] p-3 font-mono text-[11px] leading-5 outline-none focus:border-[#80aa8e] focus:ring-4 focus:ring-[#eaf3ed]" /></label>
              <div className="flex gap-2">
                <button type="submit" disabled={busy} className="inline-flex flex-1 items-center justify-center gap-2 rounded-xl bg-[#205b43] px-4 py-3 text-xs font-bold text-white transition hover:bg-[#174a36] disabled:cursor-not-allowed disabled:opacity-50">{busy ? <><LoaderCircle size={15} className="animate-spin" /> Running...</> : <><Play size={14} /> Run evaluation</>}</button>
                <button type="button" onClick={resetDataset} disabled={busy} aria-label="Reset example dataset" className="grid h-11 w-11 place-items-center rounded-xl border border-[#dfe7df] text-[#647168] hover:bg-[#fbfcfa]"><RotateCcw size={15} /></button>
              </div>
            </form>
            {error && <div role="alert" className="mt-4 flex gap-2 rounded-xl border border-red-100 bg-red-50 p-3 text-xs leading-5 text-red-700"><CircleAlert size={15} className="mt-0.5 shrink-0" />{error}</div>}
            {notice && <div role="status" className="mt-4 flex gap-2 rounded-xl border border-emerald-100 bg-emerald-50 p-3 text-xs leading-5 text-emerald-800"><CheckCircle2 size={15} className="mt-0.5 shrink-0" />{notice}</div>}
            <div className="mt-5 rounded-xl bg-[#f6f8f5] p-3 text-[11px] leading-5 text-[#77847a]">Replace the example source filename with an exact filename in your indexed documents. Answer-quality and LLM-judge runs call your configured LLM provider and may incur usage costs. The judge evaluation uses the evidence included in each case and does not require indexed documents.</div>
          </section>

          <section className="rounded-2xl border border-[#e2e9e2] bg-white p-5 shadow-sm sm:p-6">
            <div className="mb-5 flex items-center justify-between"><div><h2 className="text-sm font-bold">Evaluation report</h2><p className="mt-0.5 text-[11px] text-[#87938a]">Aggregate metrics and per-case diagnostics</p></div><span className="rounded-full bg-[#f1f4f1] px-2.5 py-1 text-[10px] font-semibold text-[#68766c]">{report ? `${report.dataset_size} cases` : "Awaiting run"}</span></div>
            {!report && !busy ? <div className="grid min-h-[320px] place-items-center rounded-xl border border-dashed border-[#dce5dc] bg-[#fbfcfa] px-6 text-center"><div><div className="mx-auto mb-3 grid h-11 w-11 place-items-center rounded-xl bg-[#edf5ef] text-[#276348]"><BarChart3 size={20} /></div><div className="text-sm font-semibold">No evaluation report yet</div><p className="mt-1 max-w-xs text-xs leading-5 text-[#87938a]">Choose an evaluation type, add test cases, and run the suite to inspect quality metrics.</p></div></div> : busy ? <div className="grid min-h-[320px] place-items-center text-center"><div><LoaderCircle size={28} className="mx-auto animate-spin text-[#276348]" /><p className="mt-3 text-xs font-semibold text-[#526157]">Evaluating your knowledge base</p><p className="mt-1 text-[11px] text-[#87938a]">Retrieving evidence{evaluationType === "answer" ? " and generating answers" : ""}...</p></div></div> : report && <div>
              <div className="mb-4 flex flex-wrap items-center gap-2"><span className="rounded-full bg-[#edf5ef] px-2.5 py-1 text-[10px] font-bold text-[#205b43]">{report.evaluation_type === "retrieval" ? "Retrieval evaluation" : report.evaluation_type === "answer" ? "Answer-quality proxy" : "LLM grounding judge"}</span><span className="text-[10px] text-[#87938a]">{report.evaluation_type === "grounding" ? "Top-k not used" : "Top " + report.top_k} · {report.dataset_size} cases</span></div>
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                {metricEntries.map(([key, value]) => <div key={key} className="rounded-xl bg-[#f6f8f5] p-3"><div className="text-[9px] font-semibold uppercase tracking-wider text-[#87938a]">{prettyMetric(key)}</div><div className="mt-1 text-xl font-bold tracking-tight text-[#26372d]">{displayMetric(key, value)}</div></div>)}
              </div>
              {report.confusion_matrix && <div className="mt-4 overflow-x-auto rounded-xl border border-[#e4ebe4] p-3"><div className="mb-2 text-[10px] font-bold uppercase tracking-wider text-[#718076]">Confusion matrix · rows are expected labels</div><table className="w-full min-w-[360px] text-left text-[10px]"><thead><tr><th className="p-2 text-[#87938a]">Expected ↓ / Predicted →</th>{["supported", "unsupported", "uncertain", "unavailable"].map((label) => <th key={label} className="p-2 capitalize text-[#718076]">{label}</th>)}</tr></thead><tbody>{Object.entries(report.confusion_matrix).map(([expected, predictions]) => <tr key={expected} className="border-t border-[#edf1ed]"><th className="p-2 capitalize text-[#3d4c41]">{expected}</th>{["supported", "unsupported", "uncertain", "unavailable"].map((label) => <td key={label} className="p-2 tabular-nums text-[#526157]">{predictions[label] ?? 0}</td>)}</tr>)}</tbody></table></div>}
              <div className="mt-5 space-y-3">
                <div className="text-xs font-bold">Case-by-case results</div>
                {report.results.map((item, index) => <article key={item.id || index} className="rounded-xl border border-[#e4ebe4] p-3.5">
                  <div className="flex items-start justify-between gap-3"><div className="min-w-0"><div className="text-[10px] font-bold text-[#87938a]">{item.id || `Case ${index + 1}`}</div><p className="mt-1 text-xs font-semibold leading-5 text-[#3d4c41]">{item.question}</p></div><span className={`shrink-0 rounded-full px-2 py-1 text-[9px] font-bold ${item.passed ? "bg-emerald-50 text-emerald-700" : "bg-amber-50 text-amber-700"}`}>{item.passed ? "Passed" : "Failed"}</span></div>
                  {item.retrieved_sources && <p className="mt-2 text-[10px] leading-5 text-[#718076]">Retrieved: {item.retrieved_sources.join(", ") || "None"}{item.first_relevant_rank ? ` · first relevant rank #${item.first_relevant_rank}` : ""}</p>}
                  {item.missing_facts && item.missing_facts.length > 0 && <p className="mt-2 text-[10px] leading-5 text-amber-700">Missing facts: {item.missing_facts.join("; ")}</p>}
                  {item.forbidden_matches && item.forbidden_matches.length > 0 && <p className="mt-1 text-[10px] leading-5 text-red-700">Forbidden phrases: {item.forbidden_matches.join("; ")}</p>}
                  {item.invalid_citations && item.invalid_citations.length > 0 && <p className="mt-1 text-[10px] leading-5 text-amber-700">Invalid citations: {item.invalid_citations.join(", ")}</p>}
                  {item.actual_verdict && <div className="mt-2 rounded-lg bg-[#fbfcfa] p-3 text-[10px] leading-5 text-[#718076]"><p>Expected: <span className="font-bold capitalize text-[#3d4c41]">{item.expected_verdict}</span> · Judge: <span className="font-bold capitalize text-[#3d4c41]">{item.actual_verdict}</span></p>{item.reasoning && <p className="mt-1">{item.reasoning}</p>}{item.unsupported_claims && item.unsupported_claims.length > 0 && <p className="mt-1 text-amber-700">Unsupported claims: {item.unsupported_claims.join("; ")}</p>}{item.uncertain_claims && item.uncertain_claims.length > 0 && <p className="mt-1 text-amber-700">Uncertain claims: {item.uncertain_claims.join("; ")}</p>}{item.error_type && <p className="mt-1 text-red-700">Reviewer error: {item.error_type}</p>}</div>}{item.answer && <details className="mt-2"><summary className="cursor-pointer text-[10px] font-semibold text-[#276348]">Inspect generated answer</summary><p className="mt-2 whitespace-pre-wrap rounded-lg bg-[#fbfcfa] p-3 text-[11px] leading-5 text-[#647168]">{item.answer}</p></details>}
                </article>)}
              </div>
              <div className="mt-5 rounded-xl border border-[#e5ebe5] bg-[#fbfcfa] p-3"><div className="text-[10px] font-bold text-[#526157]">Evaluation scope</div><p className="mt-1 text-[10px] leading-5 text-[#718076]">{report.evaluation_scope}</p>{report.notes.map((note) => <p key={note} className="mt-1 text-[10px] leading-5 text-[#87938a]">• {note}</p>)}</div>
            </div>}
          </section>
        </div>

        <section className="mt-5 rounded-2xl border border-[#e2e9e2] bg-white p-5 shadow-sm sm:p-6">
          <div className="mb-4 flex items-center justify-between gap-3">
            <div><h2 className="text-sm font-bold">Evaluation history</h2><p className="mt-0.5 text-[11px] text-[#87938a]">Saved runs, metrics, and historical comparisons</p></div>
            <button type="button" onClick={() => void refreshHistory()} disabled={historyBusy} className="rounded-lg border border-[#dfe7df] px-3 py-2 text-[10px] font-semibold text-[#526157] hover:bg-[#fbfcfa] disabled:opacity-50">{historyBusy ? "Refreshing..." : "Refresh"}</button>
          </div>
          {historyError && <p role="alert" className="mb-3 rounded-lg bg-red-50 p-3 text-xs text-red-700">{historyError}</p>}
          {history.length === 0 && !historyBusy ? <p className="rounded-xl border border-dashed border-[#dce5dc] bg-[#fbfcfa] p-6 text-center text-xs text-[#87938a]">No saved evaluations yet. Run an evaluation to start building a history.</p> : <div className="overflow-x-auto">
            <table className="w-full min-w-[620px] text-left text-xs">
              <thead><tr className="border-b border-[#e8eee8] text-[10px] uppercase tracking-wider text-[#87938a]"><th className="px-3 py-3">Run</th><th className="px-3 py-3">Type</th><th className="px-3 py-3">Date</th><th className="px-3 py-3">Cases</th><th className="px-3 py-3">Pass rate</th><th className="px-3 py-3">Action</th></tr></thead>
              <tbody>{history.map((run) => {
                const passRate = run.metrics.overall_case_pass_rate ?? run.metrics.answerable_case_pass_rate ?? run.metrics.hit_rate_at_k ?? null;
                return <tr key={run.run_id} className={selectedRunId === run.run_id ? "border-b border-[#edf1ed] bg-[#f5f9f5]" : "border-b border-[#edf1ed]"}>
                  <td className="px-3 py-3 font-mono text-[10px] text-[#526157]">{run.run_id.slice(0, 8)}</td>
                  <td className="px-3 py-3 font-semibold text-[#3d4c41]">{run.evaluation_type === "retrieval" ? "Retrieval" : "Answer quality"}</td>
                  <td className="px-3 py-3 text-[#718076]">{new Date(run.completed_at).toLocaleString()}</td>
                  <td className="px-3 py-3 text-[#718076]">{run.dataset_size}</td>
                  <td className="px-3 py-3 font-semibold text-[#3d4c41]">{typeof passRate === "number" ? `${(passRate * 100).toFixed(1)}%` : "—"}</td>
                  <td className="px-3 py-3"><button type="button" onClick={() => void openSavedRun(run.run_id)} className="font-bold text-[#276348] hover:underline">{selectedRunId === run.run_id ? "Selected" : "View report"}</button></td>
                </tr>;
              })}</tbody>
            </table>
          </div>}
          <p className="mt-3 text-[10px] leading-5 text-[#87938a]">The table shows the latest 20 runs. Select a run to reopen its complete report. Pass-rate values are only shown where the evaluation exposes a comparable metric; retrieval and answer-quality metrics should not be treated as interchangeable.</p>
        </section>
        <section className="mt-5 flex items-start gap-3 rounded-2xl border border-[#e2e9e2] bg-white p-4"><FileText size={16} className="mt-0.5 shrink-0 text-[#276348]" /><div><h2 className="text-xs font-bold">Evaluation records are stored locally</h2><p className="mt-1 text-[11px] leading-5 text-[#718076]">Runs and complete reports are persisted in the local SQLite database. This is single-instance development storage, not multi-user or production-grade retention. Retrieval metrics measure source ranking; answer metrics use deterministic phrase checks and are not proof of semantic correctness.</p></div></section>
        <footer className="py-8 text-center text-[10px] text-[#98a29a]">KnowledgeOps AI · Evaluation lab</footer>
      </div>
    </main>
  );
}
