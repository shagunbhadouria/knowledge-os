/**
 * Ask — one question box, PDF/DOCX upload, streamed answer, evidence rail
 * and a plain-language confidence explanation.
 */

import { useEffect, useRef, useState } from "react";
import type { ChangeEvent, FormEvent } from "react";

import {
  apiGet,
  apiUpload,
  formatApiError,
  formatStreamError,
  streamQuery,
} from "../../apiClient";
import type {
  FileUploadAcceptedResponse,
  IngestStatusResponse,
  StreamCompleteEvent,
  WebSource,
} from "../../apiClient";
import {
  buildEvidenceMaps,
  confidenceSummary,
  describeBreakdown,
  toEvidenceBase,
  toEvidenceItem,
} from "../../evidence";
import type { EvidenceItem, RawGraphNode } from "../../evidence";
import { formatShortDate } from "../../format";
import { ask, common, dot } from "../../tokens";

export interface QueryInterfaceProps {
  /** Bearer token from the Google sign-in session. */
  token: string | null;
}

interface UploadState {
  fileName: string;
  status: string;
  nodeCount: number | null;
  error: string | null;
}

interface GraphNodesResponse {
  nodes: RawGraphNode[];
  total: number;
}

const TERMINAL_UPLOAD_STATUSES = new Set([
  "processed",
  "failed",
  "excluded_private",
]);
const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;
const POLL_INTERVAL_MS = 1500;

function evidenceMeta(item: EvidenceItem, loading: boolean): string {
  if (!item.author && !item.date && loading) {
    return "Loading author and date...";
  }
  const parts: string[] = [];
  if (item.author) {
    parts.push(item.author);
  } else {
    parts.push(loading ? "Loading author" : "Author not stated");
  }
  if (item.date) {
    parts.push(formatShortDate(item.date));
  } else {
    parts.push(loading ? "loading date" : "Date not stated");
  }
  return parts.join(", ");
}

export function QueryInterface({ token }: QueryInterfaceProps) {
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState("");
  const [strippedCount, setStrippedCount] = useState<number | null>(null);
  const [isStreaming, setIsStreaming] = useState(false);
  const [completed, setCompleted] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confidence, setConfidence] = useState<number | null>(null);
  const [breakdown, setBreakdown] = useState<unknown>(null);
  const [answerMode, setAnswerMode] = useState<string>("graph");
  const [webSources, setWebSources] = useState<WebSource[]>([]);
  const [evidence, setEvidence] = useState<EvidenceItem[]>([]);
  const [evidenceLoading, setEvidenceLoading] = useState(false);
  const [evidenceNotice, setEvidenceNotice] = useState<string | null>(null);
  const [upload, setUpload] = useState<UploadState | null>(null);

  const abortRef = useRef<(() => void) | null>(null);
  const outputRef = useRef<HTMLDivElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const uploadAbortRef = useRef<AbortController | null>(null);
  const pollTimerRef = useRef<number | null>(null);
  const uploadGenerationRef = useRef(0);
  const evidenceGenerationRef = useRef(0);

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
      evidenceGenerationRef.current += 1;
    },
    []
  );

  // Keep the answer scrolled to the newest token.
  useEffect(() => {
    const node = outputRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [answer]);

  const stop = () => {
    abortRef.current?.();
    abortRef.current = null;
    setIsStreaming(false);
  };

  const enrichEvidence = async (
    rawCitations: unknown[],
    requestToken: string
  ) => {
    const generation = ++evidenceGenerationRef.current;
    const bases = rawCitations.map(toEvidenceBase);
    setEvidence(bases.map((base) => toEvidenceItem(base)));

    if (bases.length === 0) {
      setEvidenceLoading(false);
      setEvidenceNotice(null);
      return;
    }

    setEvidenceLoading(true);
    setEvidenceNotice(null);

    try {
      const [sources, decisions, concepts] = await Promise.all([
        apiGet<GraphNodesResponse>("graph/nodes", {
          token: requestToken,
          params: { type: "Source", limit: 200 },
        }),
        apiGet<GraphNodesResponse>("graph/nodes", {
          token: requestToken,
          params: { type: "Decision", limit: 200 },
        }),
        apiGet<GraphNodesResponse>("graph/nodes", {
          token: requestToken,
          params: { type: "Concept", limit: 200 },
        }),
      ]);
      if (generation !== evidenceGenerationRef.current) return;
      const maps = buildEvidenceMaps(
        sources.nodes ?? [],
        decisions.nodes ?? [],
        concepts.nodes ?? []
      );
      setEvidence(bases.map((base) => toEvidenceItem(base, maps)));
    } catch {
      if (generation !== evidenceGenerationRef.current) return;
      setEvidenceNotice(
        "Author and date details could not load. The excerpt is still shown."
      );
    } finally {
      if (generation === evidenceGenerationRef.current) {
        setEvidenceLoading(false);
      }
    }
  };

  const start = (text: string) => {
    if (!text.trim()) return;
    if (!token) {
      setError("Sign in first. Asking a question needs an account.");
      return;
    }

    stop();
    evidenceGenerationRef.current += 1;
    setAnswer("");
    setStrippedCount(null);
    setConfidence(null);
    setBreakdown(null);
    setAnswerMode("graph");
    setWebSources([]);
    setEvidence([]);
    setEvidenceLoading(false);
    setEvidenceNotice(null);
    setCompleted(false);
    setError(null);
    setIsStreaming(true);

    abortRef.current = streamQuery(text, token, {
      onToken: (chunk) => setAnswer((previous) => previous + chunk),
      onComplete: (event: StreamCompleteEvent) => {
        setAnswer(event.answer);
        setConfidence(event.confidence);
        setBreakdown(event.confidence_breakdown);
        setAnswerMode(event.answer_mode ?? "graph");
        setWebSources(event.web_sources ?? []);
        setCompleted(true);
        setIsStreaming(false);
        if (event.stripped_count !== undefined) {
          setStrippedCount(event.stripped_count);
        }
        void enrichEvidence(event.citations ?? [], token);
      },
      onError: (message, code) => {
        setError(formatStreamError(message, code));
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
                      ? data.error_message ||
                        "The server did not say why; check the API logs."
                      : data.status === "excluded_private"
                        ? "This file contains private content and was not added to the workspace."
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

  const summary =
    confidence !== null && completed
      ? confidenceSummary(confidence, breakdown)
      : null;
  const factors =
    confidence !== null && completed
      ? describeBreakdown(breakdown, "answer", evidence.length)
      : [];
  const uploadIsError =
    Boolean(upload?.error) ||
    upload?.status === "failed" ||
    upload?.status === "excluded_private";
  const uploadStatusClass = uploadIsError
    ? ask.uploadStatusError
    : upload?.status === "processed"
      ? ask.uploadStatusOk
      : ask.uploadStatusNeutral;

  return (
    <section className={ask.page}>
      <div className={ask.header}>
        <h1 className={ask.title}>Ask a question about your team's history</h1>
        <div>
          <input
            ref={fileInputRef}
            type="file"
            accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            onChange={handleFileChange}
            className={common.srOnly}
            aria-label="Choose a PDF or DOCX file to upload"
          />
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            disabled={upload?.status === "uploading"}
            className={ask.uploadButton}
          >
            {upload?.status === "uploading"
              ? "Uploading..."
              : "Upload PDF or DOCX"}
          </button>
        </div>
      </div>

      <form onSubmit={handleSubmit} className={ask.form}>
        <label className={common.srOnly} htmlFor="ask-question">
          Question
        </label>
        <input
          id="ask-question"
          type="text"
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
          placeholder="Why did we move away from PostgreSQL?"
          className={ask.input}
        />
        <button
          type="submit"
          disabled={isStreaming}
          className={ask.askButton}
        >
          {isStreaming ? "Asking..." : "Ask"}
        </button>
        <button
          type="button"
          onClick={stop}
          disabled={!isStreaming}
          className={ask.stopButton}
        >
          Stop
        </button>
      </form>

      {upload && (
        <div
          role={uploadIsError ? "alert" : "status"}
          className={`${ask.uploadStatus} ${uploadStatusClass}`}
        >
          <p className={ask.uploadFileName}>{upload.fileName}</p>
          <p className={ask.uploadLine}>
            File status: {upload.status}.
            {upload.status === "processed" && upload.nodeCount !== null
              ? ` ${upload.nodeCount} graph node${
                  upload.nodeCount === 1 ? "" : "s"
                } created.`
              : ""}
          </p>
          {upload.error && <p className={ask.uploadError}>{upload.error}</p>}
        </div>
      )}

      {error && (
        <p role="alert" className={ask.error}>
          {error}
        </p>
      )}

      <div className={ask.layout}>
        <div className={ask.answerColumn}>
          <div
            ref={outputRef}
            className={ask.answerPanel}
            aria-live="polite"
          >
            <p className={ask.panelLabel}>Answer</p>
            {answer ? (
              <div className={ask.answerText}>{answer}</div>
            ) : isStreaming ? (
              <p className={ask.answerEmpty}>
                Searching the workspace and writing the answer...
              </p>
            ) : (
              <p className={ask.answerEmpty}>
                Ask a question about a decision, a person or a system. The answer
                streams in here with its sources.
              </p>
            )}
            {isStreaming && answer && (
              <p className={ask.streamStatus}>Streaming the answer...</p>
            )}
            {completed && answerMode === "web_fallback" && (
              <p className={`mt-4 ${common.noticeNeutral}`} role="status">
                Web search, not from your documents
              </p>
            )}
            {completed && answerMode === "web_fallback" &&
              webSources.length > 0 && (
                <div className="mt-4">
                  <h2 className={ask.confidenceTitle}>Web sources</h2>
                  <ul className={ask.confidenceList}>
                    {webSources.map((source) => (
                      <li key={source.url}>
                        <a
                          href={source.url}
                          target="_blank"
                          rel="noreferrer"
                          className={ask.evidenceLink}
                        >
                          {source.domain}
                        </a>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
          </div>

          {answerMode !== "web_fallback" && (
            <div className={ask.confidence}>
              <h2 className={ask.confidenceTitle}>How confident is this?</h2>
              {summary ? (
                <>
                  <p className={ask.confidenceLevel}>{summary.level}</p>
                  <p className={ask.confidenceSentence}>{summary.sentence}</p>
                  {factors.length > 0 && (
                    <ul className={ask.confidenceList}>
                      {factors.map((line) => (
                        <li key={line}>{line}</li>
                      ))}
                    </ul>
                  )}
                  {strippedCount !== null && strippedCount > 0 && (
                    <p className={ask.confidenceSentence}>
                      {strippedCount} unsupported sentence
                      {strippedCount === 1 ? "" : "s"} removed.
                    </p>
                  )}
                </>
              ) : (
                <p className={ask.confidencePlaceholder}>
                  {isStreaming
                    ? "Confidence appears when the answer completes."
                    : error
                      ? "Confidence is not available because the answer failed."
                      : "Confidence and its breakdown appear when an answer completes."}
                </p>
              )}
            </div>
          )}
        </div>

        <aside className={ask.evidenceRail} aria-label="Evidence">
          <div className={ask.evidenceHeader}>
            <h2 className={ask.evidenceTitle}>Evidence</h2>
            {evidence.length > 0 && (
              <span className={ask.evidenceCount}>
                {evidence.length} source{evidence.length === 1 ? "" : "s"}
                {" "}cited
              </span>
            )}
          </div>

          {evidence.length > 0 ? (
            <>
              <ul className={ask.evidenceList}>
                {evidence.map((item) => (
                  <li key={item.key} className={ask.evidenceItem}>
                    <div className={ask.evidenceTop}>
                      <span
                        className={`${common.tagDot} ${dot[item.type]}`}
                        aria-hidden="true"
                      />
                      <span className={ask.evidenceType}>{item.label}</span>
                      {item.url && (
                        <a
                          href={item.url}
                          target="_blank"
                          rel="noreferrer"
                          className={ask.evidenceLink}
                        >
                          Open source
                        </a>
                      )}
                    </div>
                    <p className={ask.evidenceMeta}>
                      {evidenceMeta(item, evidenceLoading)}
                    </p>
                    <p className={ask.evidenceExcerpt}>{item.excerpt}</p>
                  </li>
                ))}
              </ul>
              {evidenceNotice && (
                <p className={ask.evidenceNotice}>{evidenceNotice}</p>
              )}
            </>
          ) : (
            <p className={ask.evidenceEmpty}>
              {isStreaming
                ? "Looking for sources..."
                : completed
                  ? "No sources were cited for this answer. Ask a different question or upload a source."
                  : "Sources appear here with the type, author, date and matching excerpt."}
            </p>
          )}
        </aside>
      </div>
    </section>
  );
}

export default QueryInterface;
