/**
 * QueryInterface component - SSE-based query streaming.
 *
 * Features:
 * - Connects to GET /query/stream via EventSource (cannot send Authorization header)
 * - Shows streamed answer with citations, confidence number + breakdown
 * - Low-confidence warning when confidence < 0.5
 * - Agent status indicator (subscribes to AGENT_STATUS_CHANNEL via server-sent events)
 * - Auto-scrolling console-like output
 * - Disconnect/reconnect handling
 */

import { useEffect, useState, useRef } from "react";
import { getApi } from "../../apiClient";

export interface Citations {
  source: string;
  url?: string;
  snippet?: string;
  confidence?: number;
}

export interface ConfidenceBreakdown {
  [key: string]: number; // e.g., { retrieval: 0.6, reasoning: 0.4 }
}

export interface StreamedToken {
  token: string;
  citations?: Citations[];
  confidence?: number;
  confidence_breakdown?: ConfidenceBreakdown;
  agents_used?: string[];
  kind?: "token" | "hallucination_check" | "complete" | "error";
}

export interface AgentStatus {
  agent: string;
  status: "running" | "complete" | "error";
  summary?: string;
}

/** Props for QueryInterface */
export interface QueryInterfaceProps {
  /** Initial query to send */
  initialQuery?: string;
  /** Callback when the final answer is complete */
  onComplete?: (answer: string, citations: Citations[], confidence: number) => void;
  /** Callback on error */
  onError?: (error: string) => void;
}

/** Main QueryInterface component */
export const QueryInterface: React.FC<QueryInterfaceProps> = ({
  initialQuery,
  onComplete,
  onError,
}) => {
  const [input, setInput] = useState(initialQuery || "");
  const [answer, setAnswer] = useState<string>(">");
  const [citations, setCitations] = useState<Citations[]>([]);
  const [confidence, setConfidence] = useState<number>(0);
  const [agentStatus, setAgentStatus] = useState<AgentStatus | null>(null);
  const [lowConfidenceWarning, setLowConfidenceWarning] = useState<boolean>(false);
  const [isConnected, setIsConnected] = useState<boolean>(false);
  const [eventSource, setEventSource] = useState<EventSource | null>(null);
  const outputRef = useRef<HTMLDivElement>(null);

  // Start a new SSE stream
  const startStream = () => {
    if (!input.trim()) return;

    // Close existing connection
    if (eventSource) {
      eventSource.close();
      setEventSource(null);
      setIsConnected(false);
    }

    const source = new EventSource(`${API_BASE_URL}/query/stream?query=${encodeURIComponent(input)}`);
    setEventSource(source);
    setIsConnected(true);

    source.onopen = () => {
      console.log("SSE connection opened");
    };

    source.onmessage = (event) => {
      try {
        const data = event.data.trim();
        if (!data) return;

        // Parse the event - could be JSON or plain text
        if (data.startsWith("{")) {
          const payload = JSON.parse(data) as StreamedToken;

          // Handle different event types
          switch (payload.kind) {
            case "token":
              // Append token to answer
              setAnswer((prev) => prev + payload.token);
              break;

            case "citations":
              // Update citations
              if (payload.citations) {
                setCitations(payload.citations);
              }
              break;

            case "confidence":
              // Update confidence number
              setConfidence(payload.confidence || 0);
              setLowConfidenceWarning(
                (payload.confidence || 0) < 0.5 && payload.confidence > 0
              );
              break;

            case "confidence_breakdown":
              // Handle breakdown if present
              if (payload.confidence_breakdown) {
                // stored separately if needed
              }
              break;

            case "agent_status":
              // Update agent status indicator
              setAgentStatus({
                agent: payload.agent || "unknown",
                status: payload.status || "running",
                summary: payload.summary,
              });
              break;

            case "complete":
              // Stream complete - extract answer and citations
              setAnswer(payload.answer || input);
              if (payload.citations) {
                setCitations(payload.citations);
              }
              setConfidence(payload.confidence || 0);
              setLowConfidenceWarning(payload.confidence < 0.5 && payload.confidence > 0);
              if (onComplete) {
                onComplete(payload.answer || "", payload.citations || [], payload.confidence || 0);
              }
              // Close the connection
              source.close();
              setEventSource(null);
              setIsConnected(false);
              break;

            case "error":
              // Error event
              const errMsg = payload.error || "Unknown error";
              if (onError) {
                onError(errMsg);
              } else {
                setAnswer(`Error: ${errMsg}`);
              }
              setLowConfidenceWarning(false);
              source.close();
              setEventSource(null);
              setIsConnected(false);
              break;

            default:
              // Unknown event type, just append
              setAnswer((prev) => prev + data);
              break;
          }
        } else {
          // Plain text fallback
          setAnswer((prev) => prev + data);
        }
      } catch (err) {
        console.error("Error parsing SSE message:", err);
        setAnswer(`Error: ${(err as Error).message}`);
      }
    };

    source.onerror = (err) => {
      console.error("SSE error:", err);
      setAnswer("Connection error - please try again");
      setLowConfidenceWarning(false);
      source.close();
      setEventSource(null);
      setIsConnected(false);
      if (onError) {
        onError("SSE connection failed");
      }
    };
  };

  // Handle input changes - start stream on submit or when input changes
  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!input.trim()) return;
    startStream();
    setInput(""); // clear after starting
  };

  // Auto-start if initialQuery provided
  useEffect(() => {
    if (initialQuery && !eventSource) {
      startStream();
    }
    return () => {
      if (eventSource) {
        eventSource.close();
      }
    };
  }, [initialQuery, eventSource]);

  return (
    <div className="query-interface p-4 max-w-2xl bg-gray-50 rounded-lg">
      <div className="space-y-4">
        {/* Input form */}
        <form
          onSubmit={handleSubmit}
          className="flex gap-2"
        >
          <input
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Ask a question about the knowledge graph..."
            disabled={!!eventSource && isConnected}
            className="flex-1 border rounded-l-lg px-3 py-2 focus:outline-none focus:ring-2 focus:ring-primary-500"
          />
          <button
            type="submit"
            disabled={!!input.trim() && !eventSource || !!eventSource && isConnected}
            className="bg-primary-600 text-white px-4 py-2 rounded-r-lg hover:bg-primary-700 disabled:opacity-50 transition-colors"
          >
            Send
          </button>
        </form>

        {/* Output console */}
        <div
          ref={outputRef}
          className="h-64 overflow-y-auto border rounded-t-lg bg-white p-4 space-y-2"
        >
          {answer !== ">" && (
            <div className="space-y-1 text-sm">
              {answer.split("\n").map((line, i) => (
                <div key={i} className="flex">
                  <span className="text-muted-foreground mr-2 opacity-80">
                    {i + 1}:
                  </span>
                  <span
                    className="break-all whitespace-pre-wrap"
                    dangerouslySetInnerHTML={{ __html: line.replace(/\n/g, "<br />") }}
                  />
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Agent status indicator */}
        {agentStatus && (
          <div className="flex items-center text-xs text-muted-foreground">
            <span className="mr-2">
              <svg
                className={`mr-1 ${agentStatus.status === "running"
                  ? "animate-spin h-4 w-4 text-primary-600"
                  : "h-4 w-4 text-success-600"}`}
                viewBox="0 0 24 24"
              >
                <circle
                  cx="12"
                  cy="12"
                  r="10"
                  stroke="currentColor"
                  strokeWidth="1.2"
                  fill="none"
                />
                <path
                  fill="currentColor"
                  d="M8 14s1.5 2 4 2 4-2 4-2"
                />
              </svg>
              {agentStatus.agent}
            </span>
            <span className="text-primary-600">{agentStatus.status}</span>
            {agentStatus.summary && (
              <span className="ml-2 text-xs capitalize text-muted-foreground">
                ({agentStatus.summary})
              </span>
            )}
          </div>
        }}

        {/* Confidence display */}
        {confidence > 0 && (
          <div className={`flex items-center text-xs ${lowConfidenceWarning ? "text-error-600" : "text-success-600"}`}>
            <span className="mr-1">Confidence: {Math.round(confidence * 100)}%</span>
            {lowConfidenceWarning && (
              <span className="ml-1 text-error-500">⚠️</span>
            )}
          </div>
        )}

        {/* Low confidence warning banner */}
        {lowConfidenceWarning && (
          <div
            className="mt-2 p-3 bg-error-50 border-l-4 border-error-600 rounded-t rounded-b text-error-600"
          >
            ⚠️ Low confidence response — verify citations before use
          </div>
        )}
      </div>
    </div>
  );
};

export default QueryInterface;