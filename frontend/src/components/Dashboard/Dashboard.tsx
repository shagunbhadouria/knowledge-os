/**
 * Team health and Documents screens.
 *
 * Team health uses GET /workspace/status, GET /gaps, GET /graph/nodes and
 * GET /experts/{concept}. Documents uses GET /documents and
 * POST /documents/{id}/approve.
 */

import { useCallback, useEffect, useRef, useState } from "react";

import {
  apiGet,
  apiPost,
  ApiRequestError,
  formatApiError,
} from "../../apiClient";
import { formatDateTime, formatShortDate, humanize } from "../../format";
import { common, dot, documents as docTokens, team } from "../../tokens";

export interface WorkspaceStatus {
  entity_count: number;
  decision_count: number;
  source_count: number;
  gap_count: number;
  last_ingested_at: string | null;
}

export interface Gap {
  text: string;
  asked_by: string;
  asked_at: string;
  ask_count?: number;
}

export interface UnansweredQuestion {
  id: string;
  text: string;
  ask_count: number;
}

export interface GapsResponse {
  gaps: Gap[];
  unanswered_questions: UnansweredQuestion[];
}

export interface GeneratedDocument {
  id: string;
  doc_type: string;
  trust_tier: string;
  approvals_received: number;
  verified_at: string | null;
  /** Present in Mongo, but the current /documents response does not return it. */
  subject_entity_id?: string | null;
}

export interface DocumentsResponse {
  documents: GeneratedDocument[];
}

export interface DocumentApprovalResponse {
  document: GeneratedDocument;
  approvals_received: number;
  verified: boolean;
}

export interface DocumentApprovalDetail {
  user_id: string;
  approver_name: string;
  approved_at: string;
}

export interface DocumentDetailResponse {
  document: GeneratedDocument;
  content: string;
  approvals_required: number;
  approvals: DocumentApprovalDetail[];
}

export interface Expert {
  entity_id: string;
  name: string;
  contribution_score: number;
}

export interface ExpertsResponse {
  experts: Expert[];
  gap_risk: string;
}

interface GraphNodesResponse {
  nodes: {
    id: string;
    type: string;
    properties: Record<string, unknown>;
  }[];
  total: number;
}

interface TeamHealthProps {
  /** Bearer token from the Google sign-in session. */
  token: string | null;
  onOpenAsk: () => void;
}

interface DocumentsProps {
  /** Bearer token from the Google sign-in session. */
  token: string | null;
  onOpenAsk: () => void;
}

interface GapItem {
  text: string;
  askedBy: string | null;
  askedAt: string | null;
  askCount: number | null;
}

interface PersonExpertise {
  name: string;
  total: number;
  items: { concept: string; score: number }[];
}

const APPROVALS_REQUIRED = 2;
const SCORE_MAX = 100;

/** Contribution scores are 0-100 points. Keep small nonzero values visible. */
function formatScore(score: number): string {
  if (!Number.isFinite(score)) return `0 / ${SCORE_MAX}`;
  const clamped = Math.min(SCORE_MAX, Math.max(0, score));
  const rounded = Math.round(clamped * 100) / 100;
  return `${rounded} / ${SCORE_MAX}`;
}

/** /gaps returns the same questions in both arrays; show each one once. */
function mergeGaps(response: GapsResponse | null): GapItem[] {
  if (!response) return [];
  const seen = new Set<string>();
  const rows: GapItem[] = [];

  for (const gap of response.gaps ?? []) {
    const key = gap.text.trim().toLowerCase();
    if (!key || seen.has(key)) continue;
    seen.add(key);
    rows.push({
      text: gap.text,
      askedBy: gap.asked_by ?? null,
      askedAt: gap.asked_at ?? null,
      askCount: gap.ask_count ?? null,
    });
  }

  for (const question of response.unanswered_questions ?? []) {
    const key = question.text.trim().toLowerCase();
    if (!key || seen.has(key)) continue;
    seen.add(key);
    rows.push({
      text: question.text,
      askedBy: null,
      askedAt: null,
      askCount: question.ask_count ?? null,
    });
  }

  return rows;
}

function gapMeta(gap: GapItem): string {
  const parts: string[] = [];
  if (gap.askedBy) parts.push(`Asked by ${gap.askedBy}`);
  if (gap.askedAt) parts.push(formatShortDate(gap.askedAt));
  if (gap.askCount !== null) {
    parts.push(`${gap.askCount} time${gap.askCount === 1 ? "" : "s"}`);
  }
  if (parts.length === 0) return "Asked in the workspace.";
  return `${parts.join(", ")}.`;
}

function trustTierLabel(value: string): string {
  if (value === "ai_draft") return "AI draft";
  if (value === "community_verified") return "Community verified";
  return humanize(value || "draft");
}

function formatApprovalError(error: unknown): string {
  if (error instanceof ApiRequestError) {
    if (error.code === "ALREADY_APPROVED") {
      return error.message;
    }
    if (
      error.code === "UNAUTHORIZED" ||
      error.code === "FORBIDDEN" ||
      error.status === 401 ||
      error.status === 403
    ) {
      if (/top-3 contributors/i.test(error.message)) {
        return `${error.message} Ask a top contributor to approve it.`;
      }
      return `${error.message} Ask a workspace admin for access.`;
    }
  }
  return formatApiError(error);
}

export function TeamHealth({ token, onOpenAsk }: TeamHealthProps) {
  const [status, setStatus] = useState<WorkspaceStatus | null>(null);
  const [gaps, setGaps] = useState<GapsResponse | null>(null);
  const [people, setPeople] = useState<PersonExpertise[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [expertError, setExpertError] = useState<string | null>(null);
  const requestRef = useRef(0);

  const loadAll = useCallback(() => {
    if (!token) {
      setError("Sign in first. Team health needs an account.");
      return;
    }
    const requestId = ++requestRef.current;
    setIsLoading(true);
    setError(null);
    setExpertError(null);

    Promise.all([
      apiGet<WorkspaceStatus>("workspace/status", { token }),
      apiGet<GapsResponse>("gaps", { token, params: { limit: 200 } }),
      apiGet<GraphNodesResponse>("graph/nodes", {
        token,
        params: { type: "Concept", limit: 40 },
      }),
    ])
      .then(async ([statusData, gapsData, conceptsData]) => {
        if (requestId !== requestRef.current) return;
        setStatus(statusData);
        setGaps(gapsData);

        const conceptNames = (conceptsData.nodes ?? [])
          .map((node) =>
            String(node.properties?.name ?? node.id ?? "").trim()
          )
          .filter(Boolean)
          .slice(0, 40);

        const results = await Promise.all(
          conceptNames.map(async (concept) => {
            try {
              const data = await apiGet<ExpertsResponse>(
                `experts/${encodeURIComponent(concept)}`,
                { token }
              );
              return { concept, data, failed: false };
            } catch (err) {
              if (err instanceof ApiRequestError && err.status === 404) {
                return { concept, data: null, failed: false };
              }
              return { concept, data: null, failed: true };
            }
          })
        );

        if (requestId !== requestRef.current) return;

        const failedCount = results.filter((result) => result.failed).length;
        if (failedCount > 0) {
          setExpertError(
            `Could not load experts for ${failedCount} concept${
              failedCount === 1 ? "" : "s"
            }. Refresh to try again.`
          );
        }

        const peopleMap = new Map<string, PersonExpertise>();
        for (const result of results) {
          if (!result.data) continue;
          for (const expert of result.data.experts ?? []) {
            const name = expert.name || expert.entity_id || "Unknown person";
            const existing = peopleMap.get(name) ?? {
              name,
              total: 0,
              items: [],
            };
            existing.items.push({
              concept: result.concept,
              score: expert.contribution_score,
            });
            existing.total += expert.contribution_score;
            peopleMap.set(name, existing);
          }
        }

        const nextPeople = Array.from(peopleMap.values())
          .map((person) => ({
            ...person,
            items: [...person.items].sort((a, b) => b.score - a.score),
          }))
          .sort(
            (a, b) => b.total - a.total || a.name.localeCompare(b.name)
          );
        setPeople(nextPeople);
      })
      .catch((err) => {
        if (requestId === requestRef.current) {
          setError(`Could not load team health. ${formatApiError(err)}`);
        }
      })
      .finally(() => {
        if (requestId === requestRef.current) setIsLoading(false);
      });
  }, [token]);

  useEffect(() => {
    loadAll();
    return () => {
      requestRef.current += 1;
    };
  }, [loadAll]);

  const gapItems = mergeGaps(gaps);
  const summaryText = status
    ? `The workspace knows ${status.entity_count} ${
        status.entity_count === 1 ? "person" : "people"
      }, ${status.decision_count} ${
        status.decision_count === 1 ? "decision" : "decisions"
      }, and ${status.source_count} ${
        status.source_count === 1 ? "source" : "sources"
      }. It has ${status.gap_count} open ${
        status.gap_count === 1 ? "gap" : "gaps"
      }. ${
        status.last_ingested_at
          ? `Last ingest was ${formatShortDate(status.last_ingested_at)}.`
          : "No sources have been ingested yet."
      }`
    : null;

  const metrics: { label: string; value: number | string }[] = [
    { label: "People", value: status ? status.entity_count : "—" },
    { label: "Decisions", value: status ? status.decision_count : "—" },
    { label: "Sources", value: status ? status.source_count : "—" },
    { label: "Open gaps", value: status ? status.gap_count : "—" },
  ];

  return (
    <section className={team.page}>
      <div className={team.header}>
        <h1 className={team.title}>Team health</h1>
        <button
          type="button"
          onClick={loadAll}
          disabled={isLoading}
          className={team.refreshButton}
        >
          {isLoading ? "Refreshing..." : "Refresh"}
        </button>
      </div>

      <div className={team.summaryWrap}>
        {summaryText ? (
          <p className={team.summary}>{summaryText}</p>
        ) : (
          <p className={team.summaryLoading}>
            {isLoading
              ? "Loading the workspace summary..."
              : "The workspace summary appears when the workspace loads."}
          </p>
        )}
      </div>

      <div className={team.metrics} aria-label="Workspace metrics">
        {metrics.map((metric) => (
          <div key={metric.label} className={team.metric}>
            <p className={team.metricLabel}>{metric.label}</p>
            <p className={team.metricValue}>{metric.value}</p>
          </div>
        ))}
      </div>

      {error && (
        <p role="alert" className={team.error}>
          {error}
        </p>
      )}
      {expertError && (
        <p role="status" className={team.notice}>
          {expertError}
        </p>
      )}

      <div className={team.grid}>
        <section className={team.section} aria-labelledby="who-knows-what">
          <div className={team.sectionHeader}>
            <h2 id="who-knows-what" className={team.sectionTitle}>
              Who knows what
            </h2>
            <span className={team.sectionCount}>
              {isLoading && people.length === 0
                ? "Loading"
                : `${people.length} ${
                    people.length === 1 ? "person" : "people"
                  }`}
            </span>
          </div>

          <p className={team.sectionNote}>
            Each score is stored for one person and one concept on a 0–100
            scale. It starts at 0. Each new source that mentions the concept
            adds points to its author by message type: a decision adds 1.0, a
            solution 0.8, context 0.4, a question 0.2, and noise adds 0. The
            score stops at 100. Preloaded workspace data can also set a score
            directly on this scale.
          </p>

          {people.length > 0 ? (
            <ul className={team.peopleList}>
              {people.map((person) => (
                <li key={person.name} className={team.personRow}>
                  <p className={team.personName}>{person.name}</p>
                  <ul className={team.personItems}>
                    {person.items.map((item) => (
                      <li
                        key={`${person.name}-${item.concept}`}
                        className={team.personItem}
                      >
                        <span className={team.personConcept}>{item.concept}</span>
                        <span className={team.personScore}>
                          {formatScore(item.score)}
                        </span>
                      </li>
                    ))}
                  </ul>
                </li>
              ))}
            </ul>
          ) : (
            <div className={team.placeholder}>
              {isLoading
                ? "Loading experts..."
                : "No expert links found yet. Upload sources or add a decision to build expertise."}
            </div>
          )}
        </section>

        <section className={team.section} aria-labelledby="knowledge-gaps">
          <div className={team.sectionHeader}>
            <h2 id="knowledge-gaps" className={team.sectionTitle}>
              Knowledge gaps
            </h2>
            <span className={team.sectionCount}>
              {gaps
                ? `${gapItems.length}`
                : isLoading
                  ? "Loading"
                  : "0"}
            </span>
          </div>

          {gaps ? (
            gapItems.length > 0 ? (
              <ul className={team.gapList}>
                {gapItems.map((gap) => (
                  <li key={gap.text} className={team.gapItem}>
                    <p className={team.gapText}>{gap.text}</p>
                    <p className={team.gapMeta}>{gapMeta(gap)}</p>
                  </li>
                ))}
              </ul>
            ) : (
              <div className={team.placeholder}>
                <p>No open knowledge gaps. Ask a question to find one.</p>
                <div className={team.emptyAction}>
                  <button
                    type="button"
                    onClick={onOpenAsk}
                    className={team.emptyButton}
                  >
                    Ask a question
                  </button>
                </div>
              </div>
            )
          ) : (
            <div className={team.placeholder}>
              {isLoading
                ? "Loading knowledge gaps..."
                : "Knowledge gaps could not load. Refresh to try again."}
            </div>
          )}
        </section>
      </div>
    </section>
  );
}

export function Documents({ token, onOpenAsk }: DocumentsProps) {
  const [documents, setDocuments] = useState<GeneratedDocument[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [approvingId, setApprovingId] = useState<string | null>(null);
  const [detail, setDetail] = useState<DocumentDetailResponse | null>(null);
  const [isDetailLoading, setIsDetailLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const requestRef = useRef(0);

  const loadDocuments = useCallback(() => {
    if (!token) {
      setError("Sign in first. Documents need an account.");
      return;
    }
    const requestId = ++requestRef.current;
    setIsLoading(true);
    setError(null);
    setNotice(null);

    apiGet<DocumentsResponse>("documents", { token })
      .then((data) => {
        if (requestId !== requestRef.current) return;
        setDocuments(data.documents ?? []);
      })
      .catch((err) => {
        if (requestId === requestRef.current) {
          setError(`Could not load documents. ${formatApiError(err)}`);
        }
      })
      .finally(() => {
        if (requestId === requestRef.current) setIsLoading(false);
      });
  }, [token]);

  useEffect(() => {
    loadDocuments();
    return () => {
      requestRef.current += 1;
    };
  }, [loadDocuments]);

  const approve = (id: string) => {
    if (!token) {
      setError("Sign in first. Approving a document needs an account.");
      return;
    }
    setError(null);
    setNotice(null);
    setApprovingId(id);

    apiPost<DocumentApprovalResponse>(
      `documents/${encodeURIComponent(id)}/approve`,
      undefined,
      { token }
    )
      .then((data) => {
        setDocuments((previous) =>
          previous.map((document) =>
            document.id === id ? data.document : document
          )
        );
        setDetail((previous) =>
          previous && previous.document.id === id
            ? { ...previous, document: data.document }
            : previous
        );
        setNotice(
          data.verified
            ? `Approved. ${data.approvals_received} of ${APPROVALS_REQUIRED} approvals received. The document is now community verified.`
            : `Approved. ${data.approvals_received} of ${APPROVALS_REQUIRED} approvals received.`
        );
        if (detail?.document.id === id) {
          apiGet<DocumentDetailResponse>(
            `documents/${encodeURIComponent(id)}`,
            { token }
          )
            .then((fresh) => setDetail(fresh))
            .catch((err) =>
              setError(
                `Could not refresh the document. ${formatApiError(err)}`
              )
            );
        }
      })
      .catch((err) => setError(formatApprovalError(err)))
      .finally(() => setApprovingId(null));
  };

  const openDocument = (id: string) => {
    if (!token) {
      setError("Sign in first. Reading a document needs an account.");
      return;
    }
    setError(null);
    setNotice(null);
    setIsDetailLoading(true);
    apiGet<DocumentDetailResponse>(`documents/${encodeURIComponent(id)}`, {
      token,
    })
      .then((data) => setDetail(data))
      .catch((err) =>
        setError(`Could not load the document. ${formatApiError(err)}`)
      )
      .finally(() => setIsDetailLoading(false));
  };

  return (
    <section className={docTokens.page}>
      <div className={docTokens.header}>
        <div>
          <h1 className={docTokens.title}>Documents</h1>
          <p className={docTokens.intro}>
            Review knowledge transfer documents. Two approvals make a document
            community verified.
          </p>
        </div>
        <button
          type="button"
          onClick={loadDocuments}
          disabled={isLoading}
          className={docTokens.refreshButton}
        >
          {isLoading ? "Refreshing..." : "Refresh"}
        </button>
      </div>

      {error && (
        <p role="alert" className={docTokens.error}>
          {error}
        </p>
      )}
      {notice && (
        <p role="status" className={docTokens.notice}>
          {notice}
        </p>
      )}

      {isDetailLoading ? (
        <div className={docTokens.placeholder}>Loading document...</div>
      ) : detail ? (
        <article className={docTokens.detail}>
          <div className={docTokens.detailHeader}>
            <div>
              <h2 className={docTokens.detailTitle}>
                {humanize(detail.document.doc_type || "document")}
                {detail.document.subject_entity_id
                  ? ` for ${detail.document.subject_entity_id}`
                  : ""}
              </h2>
              <p className={docTokens.detailMeta}>
                {trustTierLabel(detail.document.trust_tier)} ·{" "}
                {detail.document.approvals_received} of{" "}
                {detail.approvals_required} approvals
                {detail.document.verified_at
                  ? ` · verified ${formatShortDate(detail.document.verified_at)}`
                  : ""}
              </p>
            </div>
            <button
              type="button"
              onClick={() => {
                setDetail(null);
                setError(null);
                setNotice(null);
              }}
              className={docTokens.readButton}
            >
              Back to list
            </button>
          </div>

          <p className={docTokens.detailSubheading}>Document text</p>
          <div className={docTokens.detailContent}>
            {detail.content || "This document has no text."}
          </div>

          <p className={docTokens.detailSubheading}>Approvals</p>
          {detail.approvals.length > 0 ? (
            <ul className={docTokens.approvalList}>
              {detail.approvals.map((approval) => (
                <li key={`${approval.user_id}-${approval.approved_at}`}>
                  {approval.approver_name}{" "}
                  <span className={docTokens.approvalMeta}>
                    · approved {formatDateTime(approval.approved_at)}
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <p className={docTokens.approvalMeta}>No approvals yet.</p>
          )}

          <div className={docTokens.detailActions}>
            {detail.document.verified_at ||
            detail.document.approvals_received >=
              detail.approvals_required ? (
              <span className={docTokens.approvedText}>Approved</span>
            ) : (
              <button
                type="button"
                onClick={() => approve(detail.document.id)}
                disabled={approvingId === detail.document.id}
                className={docTokens.approveButton}
              >
                {approvingId === detail.document.id
                  ? "Approving..."
                  : "Approve"}
              </button>
            )}
          </div>
        </article>
      ) : isLoading && documents.length === 0 ? (
        <div className={docTokens.placeholder}>Loading documents...</div>
      ) : documents.length === 0 ? (
        <div className={docTokens.placeholder}>
          <p>
            {error
              ? "Documents could not load. Refresh to try again."
              : "No documents yet. Ask a question or upload a file to build the workspace."}
          </p>
          {!error && (
            <div className={docTokens.emptyAction}>
              <button
                type="button"
                onClick={onOpenAsk}
                className={docTokens.emptyButton}
              >
                Ask a question
              </button>
            </div>
          )}
        </div>
      ) : (
        <div className={docTokens.ledger}>
          <div className={docTokens.head}>
            <span>Document</span>
            <span>Person</span>
            <span>Approvals</span>
            <span>Action</span>
          </div>

          {documents.map((document) => {
            const person =
              document.subject_entity_id?.trim() ||
              "Person not provided by the server";

            return (
              <article key={document.id} className={docTokens.row}>
                <div className={docTokens.docCell}>
                  <div className={docTokens.tagRow}>
                    <span
                      className={`${common.tagDot} ${dot.Entity}`}
                      aria-hidden="true"
                    />
                    <span className={docTokens.typeLabel}>
                      {humanize(document.doc_type || "document")}
                    </span>
                  </div>
                  <p className={docTokens.docMeta}>
                    {trustTierLabel(document.trust_tier)}
                    {document.verified_at
                      ? `, approved ${formatShortDate(document.verified_at)}`
                      : ""}
                  </p>
                </div>

                <div className={docTokens.personCell}>
                  <span className={docTokens.cellLabel}>Person</span>
                  <span
                    className={
                      document.subject_entity_id
                        ? docTokens.personLabel
                        : docTokens.personMissing
                    }
                  >
                    {person}
                  </span>
                </div>

                <div className={docTokens.approvalsCell}>
                  <span className={docTokens.cellLabel}>Approvals</span>
                  {document.approvals_received} of {APPROVALS_REQUIRED}
                </div>

                <div className={docTokens.actionCell}>
                  <button
                    type="button"
                    onClick={() => openDocument(document.id)}
                    className={docTokens.readButton}
                  >
                    Read
                  </button>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
