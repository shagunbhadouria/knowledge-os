/**
 * QueryInterface — GET /query/stream (Blueprint 2.4 SSE) plus
 * POST /ingest/files and GET /ingest/status/{file_id} for PDF/DOCX uploads.
 *
 * EventSource cannot send an Authorization header, so the stream is read
 * with fetch() + ReadableStream through apiClient.streamQuery(). Events:
 * retrieval_context, agent_status, token, hallucination_check, complete,
 * done, error.
 */

import { useEffect, useRef, useState } from "react";
import type { ChangeEvent, FormEvent } from "react";

import {
  apiGet,
  apiUpload,
  formatApiError,
  streamQuery,
} from "../../apiClient";
import type {
  AgentStatusEvent,
  FileUploadAcceptedResponse,
  IngestStatusResponse,
  StreamCompleteEvent,
} from "../../apiClient";

export interface QueryInterfaceProps {
  /** Bearer token from the Google sign-in session. */
  token: string | null;
}

interface RetrievalInfo {
  queryType?: string;
  resultsCount?: number;
}

interface HallucinationInfo {
  claimsChecked: number;
  claimsRejected: number;
}

interface UploadState {
  fileName: string;
  status: string;
  nodeCount: number | null;
  error: string | null;
}

const TERMINAL_UPLOAD_STATUSES = new Set(["processed", "failed", "excluded_private"]);
const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;
const POLL_INTERVAL_MS = 1500;

function citationTypeLabel(sourceId: string, url: string | null): string {
  const id = sourceId.toLowerCase();
  const link = (url ?? "").toLowerCase();
  if (id.startsWith("decision:") || id === "decision") return "Decision";
  if (id.startsWith("concept:")) return "Concept";

  const sourcePart = id.startsWith("source:") ? id.slice("source:".length) : id;
  if (
    sourcePart.includes("slack") ||
    link.includes("slack.com")
  ) {
    return "Slack message";
  }
  if (
    sourcePart.includes("github") ||
    sourcePart.includes("commit") ||
    sourcePart.includes("pr-") ||
    link.includes("github.com")
  ) {
    return "GitHub commit";
  }
  if (sourcePart.includes("file") || link.includes("/file/")) return "File";
  return "Source";
}

interface CitationItem {
  label: string;
  excerpt: string;
  url: string | null;
}

/** Show a readable source type and excerpt, never the raw source id. */
function toCitationItem(citation: unknown): CitationItem {
  if (typeof citation === "string") {
    return {
      label: citationTypeLabel(citation, null),
      excerpt: "No excerpt was included with this source.",
      url: null,
    };
  }
  if (citation && typeof citation === "object") {
    const record = citation as Record<string, unknown>;
    const rawId = String(
      record.source_id ?? record.sourceId ?? record.source ?? record.id ?? ""
    );
    const rawUrl = record.url;
    const url =
      typeof rawUrl === "string" && /^https?:\/\//i.test(rawUrl) ? rawUrl : null;
    const excerpt =
      record.excerpt ?? record.snippet ?? record.text ?? record.content_preview;
    return {
      label: citationTypeLabel(rawId, url),
      excerpt:
        excerpt !== undefined && excerpt !== null && String(excerpt).trim()
          ? String(excerpt)
          : "No excerpt was included with this source.",
      url,
    };
  }
  return {
    label: "Source",
    excerpt: "No excerpt was included with this source.",
    url: null,
  };
}

export function QueryInterface({ token }: QueryInterfaceProps) {
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState("");
  const [isStreaming, setIsStreaming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [citations, setCitations] = useState<unknown[]>([]);
  const [confidence, setConfidence] = useState<number | null>(null);
  const [breakdown, setBreakdown] = useState<string[]>([]);
  const [agentsUsed, setAgentsUsed] = useState<string[]>([]);
  const [retrieval, setRetrieval] = useState<RetrievalInfo | null>(null);
  const [hallucination, setHallucination] = useState<HallucinationInfo | null>(
    null
  );
  const [agentStatus, setAgentStatus] = useState<AgentStatusEvent | null>(null);
  const [upload, setUpload] = useState<UploadState | null>(null);

  const abortRef = useRef<(() => void) | null>(null);
  const outputRef = useRef<HTMLDivElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const uploadAbortRef = useRef<AbortController | null>(null);
  const pollTimerRef = useRef<number | null>(null);
  const uploadGenerationRef = useRef(0);

  const clearUploadWork = () => {
    uploadAbortRef.current?.abort();
    uploadAbortRef.current = null;
    if (pollTimerRef.current !== null) {
      window.clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
    uploadGenerationRef.current += 1;
  };

  // Stop the stream and any upload polling when the component unmounts.
  useEffect(
    () => () => {
      abortRef.current?.();
      clearUploadWork();
    },
    []
  );

  // Keep the console scrolled to the newest token.
  useEffect(() => {
    const node = outputRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [answer]);

  const stop = () => {
    abortRef.current?.();
    abortRef.current = null;
    setIsStreaming(false);
  };

  const start = (text: string) => {
    if (!text.trim()) return;
    if (!token) {
      setError("Sign in first. Asking a question needs an account.");
      return;
    }

    stop();
    setAnswer("");
    setCitations([]);
    setConfidence(null);
    setBreakdown([]);
    setAgentsUsed([]);
    setRetrieval(null);
    setHallucination(null);
    setAgentStatus(null);
    setError(null);
    setIsStreaming(true);

    abortRef.current = streamQuery(text, token, {
      onToken: (chunk) => setAnswer((previous) => previous + chunk),
      onAgentStatus: (event) => setAgentStatus(event),
      onRetrievalContext: (event) =>
        setRetrieval({
          queryType: event.query_type,
          resultsCount: event.results_count,
        }),
      onHallucinationCheck: (event) =>
        setHallucination({
          claimsChecked: event.claims_checked,
          claimsRejected: event.claims_rejected,
        }),
      onComplete: (event: StreamCompleteEvent) => {
        setAnswer(event.answer);
        setCitations(event.citations ?? []);
        setConfidence(event.confidence);
        setBreakdown(
          Array.isArray(event.confidence_breakdown)
            ? event.confidence_breakdown
            : Object.entries(event.confidence_breakdown ?? {}).map(
                ([key, value]) => `${key}: ${String(value)}`
              )
        );
        setAgentsUsed(event.agents_used ?? []);
        setAgentStatus(null);
        setIsStreaming(false);
      },
      onError: (message, code) => {
        setError(
          code && !message.includes(code) ? `${message} (${code})` : message
        );
        setIsStreaming(false);
      },
    });
  };

  const pollIngestStatus = (fileId: string, generation: number) => {
    const tick = () => {
      apiGet<IngestStatusResponse>(
        `ingest/status/${encodeURIComponent(fileId)}`,
        { token }
      )
        .then((data) => {
          if (generation !== uploadGenerationRef.current) return;
          setUpload((previous) =>
            previous
              ? {
                  ...previous,
                  status: data.status,
                  nodeCount: data.neo4j_nodes_created,
                  error:
                    data.status === "failed"
                      ? data.error_message
                        ? `Processing failed: ${data.error_message}`
                        : "Processing failed. The server did not say why; check the API logs."
                      : null,
                }
              : previous
          );
          if (!TERMINAL_UPLOAD_STATUSES.has(data.status)) {
            pollTimerRef.current = window.setTimeout(tick, POLL_INTERVAL_MS);
          }
        })
        .catch((err) => {
          if (generation !== uploadGenerationRef.current) return;
          setUpload((previous) =>
            previous
              ? {
                  ...previous,
                  status: "failed",
                  error: `Could not read the processing status. ${formatApiError(err)}`,
                }
              : previous
          );
        });
    };
    tick();
  };

  const handleFileChange = (event: ChangeEvent<HTMLInputElement>) => {
    const input = event.currentTarget;
    const file = input.files?.[0];
    input.value = "";
    if (!file) return;

    setError(null);
    clearUploadWork();

    const lowerName = file.name.toLowerCase();
    if (!lowerName.endsWith(".pdf") && !lowerName.endsWith(".docx")) {
      setUpload({
        fileName: file.name,
        status: "failed",
        nodeCount: null,
        error: "Choose a PDF or DOCX file, then try again.",
      });
      return;
    }
    if (file.size > MAX_UPLOAD_BYTES) {
      setUpload({
        fileName: file.name,
        status: "failed",
        nodeCount: null,
        error: "This file is larger than 10 MB. Choose a smaller PDF or DOCX file.",
      });
      return;
    }
    if (!token) {
      setUpload({
        fileName: file.name,
        status: "failed",
        nodeCount: null,
        error: "Sign in first. Uploading a file needs an account.",
      });
      return;
    }

    const generation = uploadGenerationRef.current;
    const controller = new AbortController();
    uploadAbortRef.current = controller;
    setUpload({
      fileName: file.name,
      status: "uploading",
      nodeCount: null,
      error: null,
    });

    const formData = new FormData();
    formData.append("file", file);

    apiUpload<FileUploadAcceptedResponse>("ingest/files", formData, {
      token,
      signal: controller.signal,
    })
      .then((accepted) => {
        if (generation !== uploadGenerationRef.current) return;
        setUpload({
          fileName: file.name,
          status: accepted.status || "queued",
          nodeCount: null,
          error: null,
        });
        pollIngestStatus(accepted.file_id, generation);
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setUpload({
          fileName: file.name,
          status: "failed",
          nodeCount: null,
          error: formatApiError(err),
        });
      });
  };

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    start(question);
  };

  const lowConfidence = confidence !== null && confidence > 0 && confidence < 0.5;

  return (
    <section className="space-y-4">
      <form onSubmit={handleSubmit} className="flex flex-wrap gap-2">
        <input
          type="text"
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
          placeholder="why did we move away from PostgreSQL"
          className="min-w-[240px] flex-1 rounded border border-gray-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary-500"
        />
        <button
          type="submit"
          disabled={isStreaming}
          className="rounded bg-primary-600 px-4 py-2 text-sm text-white hover:bg-primary-700 disabled:opacity-50 focus:outline-none focus:ring-2 focus:ring-primary-500"
        >
          {isStreaming ? "Streaming…" : "Ask"}
        </button>
        <button
          type="button"
          onClick={stop}
          disabled={!isStreaming}
          className="rounded border border-gray-300 px-4 py-2 text-sm text-gray-700 hover:bg-gray-50 disabled:opacity-50 focus:outline-none focus:ring-2 focus:ring-primary-500"
        >
          Stop
        </button>
      </form>

      <div className="flex flex-wrap items-center gap-3">
        <input
          ref={fileInputRef}
          type="file"
          accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
          onChange={handleFileChange}
          className="sr-only"
          aria-label="Choose a PDF or DOCX file to upload"
        />
        <button
          type="button"
          onClick={() => fileInputRef.current?.click()}
          disabled={upload?.status === "uploading"}
          className="rounded border border-gray-300 px-4 py-2 text-sm text-gray-700 hover:bg-gray-50 disabled:opacity-50 focus:outline-none focus:ring-2 focus:ring-primary-500"
        >
          {upload?.status === "uploading" ? "Uploading…" : "Upload PDF or DOCX"}
        </button>
        <span className="text-xs text-muted-foreground">
          Files up to 10 MB. The server reports processing status below.
        </span>
      </div>

      {upload && (
        <div
          role={upload.error ? "alert" : "status"}
          className={`rounded border-l-4 p-3 text-sm ${
            upload.error
              ? "border-error-600 bg-error-50 text-error-600"
              : upload.status === "processed"
                ? "border-success-600 bg-success-50 text-success-600"
                : "border-gray-300 bg-white text-gray-700"
          }`}
        >
          <p>
            <span className="font-medium">{upload.fileName}</span>
            {" — "}
            file status: <span className="font-semibold">{upload.status}</span>
            {upload.status === "processed" && upload.nodeCount !== null
              ? ` (${upload.nodeCount} graph nodes created)`
              : ""}
          </p>
          {upload.status === "failed" && upload.error && (
            <p className="mt-1">{upload.error}</p>
          )}
        </div>
      )}

      {error && (
        <p
          role="alert"
          className="rounded border-l-4 border-error-600 bg-error-50 p-3 text-sm text-error-600"
        >
          {error}
        </p>
      )}

      <div
        ref={outputRef}
        className="card h-64 overflow-y-auto whitespace-pre-wrap p-4 text-sm"
        aria-live="polite"
      >
        {answer || (
          <span className="text-muted-foreground">
            {isStreaming
              ? "Searching the workspace and writing the answer…"
              : "Ask a question about your team's history. The answer appears here."}
          </span>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-4 text-xs text-muted-foreground">
        {retrieval && (
          <span>
            {retrieval.queryType ?? "query"}, {retrieval.resultsCount ?? 0}{" "}
            retrieved
          </span>
        )}
        {agentStatus && (
          <span>
            {agentStatus.agent}: {agentStatus.status}
            {agentStatus.summary ? ` (${agentStatus.summary})` : ""}
          </span>
        )}
        {hallucination && (
          <span>
            claims checked {hallucination.claimsChecked}, rejected{" "}
            {hallucination.claimsRejected}
          </span>
        )}
        {confidence !== null && (
          <span className={lowConfidence ? "text-error-600" : "text-success-600"}>
            confidence {Math.round(confidence * 100)}%
          </span>
        )}
        {agentsUsed.length > 0 && <span>agents: {agentsUsed.join(", ")}</span>}
      </div>

      {lowConfidence && (
        <p className="rounded border-l-4 border-warning-600 bg-warning-50 p-3 text-sm text-warning-600">
          Low confidence answer. Check the citations before you use it.
        </p>
      )}

      {breakdown.length > 0 && (
        <div className="card p-4 text-xs">
          <h3 className="mb-2 text-sm font-medium">Confidence breakdown</h3>
          <ul className="space-y-1 text-muted-foreground">
            {breakdown.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </div>
      )}

      {citations.length > 0 && (
        <div className="card p-4">
          <h3 className="mb-2 text-sm font-medium">
            Citations ({citations.length})
          </h3>
          <ul className="space-y-3 text-xs">
            {citations.map((citation, index) => {
              const item = toCitationItem(citation);
              return (
                <li
                  key={`${item.label}-${index}`}
                  className="border-l-4 border-gray-300 pl-3"
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="rounded bg-gray-100 px-2 py-0.5 font-medium text-gray-800">
                      {item.label}
                    </span>
                    {item.url && (
                      <a
                        href={item.url}
                        target="_blank"
                        rel="noreferrer"
                        className="text-primary-600 underline hover:text-primary-700"
                      >
                        Open source
                      </a>
                    )}
                  </div>
                  <p className="mt-1 text-gray-700">{item.excerpt}</p>
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </section>
  );
}

export default QueryInterface;
