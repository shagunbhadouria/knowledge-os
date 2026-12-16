/**
 * QueryInterface — GET /query/stream (Blueprint 2.4 SSE).
 *
 * EventSource cannot send an Authorization header, so the stream is read
 * with fetch() + ReadableStream through apiClient.streamQuery(). Events:
 * retrieval_context, agent_status, token, hallucination_check, complete,
 * done, error.
 */

import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";

import { streamQuery } from "../../apiClient";
import type { AgentStatusEvent, StreamCompleteEvent } from "../../apiClient";

export interface QueryInterfaceProps {
  /** Dev JWT pasted in the login box. */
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

/** Citations come back as node ids (strings) or objects, depending on the stage. */
function citationLabel(citation: unknown): string {
  if (typeof citation === "string") return citation;
  if (citation && typeof citation === "object") {
    const record = citation as Record<string, unknown>;
    const id =
      record.source_id ?? record.source ?? record.id ?? record.name ?? record.url;
    const excerpt =
      record.excerpt ?? record.text ?? record.snippet ?? record.content_preview;
    if (id !== undefined && excerpt !== undefined) {
      return `${String(id)}: ${String(excerpt)}`;
    }
    if (id !== undefined) return String(id);
    if (excerpt !== undefined) return String(excerpt);
    return JSON.stringify(record);
  }
  return String(citation);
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
  const [hallucination, setHallucination] = useState<HallucinationInfo | null>(null);
  const [agentStatus, setAgentStatus] = useState<AgentStatusEvent | null>(null);

  const abortRef = useRef<(() => void) | null>(null);
  const outputRef = useRef<HTMLDivElement | null>(null);

  // Stop the stream when the component unmounts.
  useEffect(() => () => abortRef.current?.(), []);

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
      setError("Paste a dev token first — GET /query/stream requires a bearer token.");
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
        setRetrieval({ queryType: event.query_type, resultsCount: event.results_count }),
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
      onError: (message) => {
        setError(message);
        setIsStreaming(false);
      },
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
          className="rounded bg-primary-600 px-4 py-2 text-sm text-white hover:bg-primary-700 disabled:opacity-50"
        >
          {isStreaming ? "Streaming…" : "Ask"}
        </button>
        <button
          type="button"
          onClick={stop}
          disabled={!isStreaming}
          className="rounded border border-gray-300 px-4 py-2 text-sm text-gray-700 hover:bg-gray-50 disabled:opacity-50"
        >
          Stop
        </button>
      </form>

      {error && (
        <p className="rounded border-l-4 border-error-600 bg-error-50 p-3 text-sm text-error-600">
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
            The streamed answer appears here.
          </span>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-4 text-xs text-muted-foreground">
        {retrieval && (
          <span>
            {retrieval.queryType ?? "query"} · {retrieval.resultsCount ?? 0} retrieved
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
          Low confidence answer — check the citations before you use it.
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
          <h3 className="mb-2 text-sm font-medium">Citations ({citations.length})</h3>
          <ul className="space-y-1 text-xs text-muted-foreground">
            {citations.map((citation, index) => (
              <li key={`${citationLabel(citation)}-${index}`}>
                {citationLabel(citation)}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

export default QueryInterface;
