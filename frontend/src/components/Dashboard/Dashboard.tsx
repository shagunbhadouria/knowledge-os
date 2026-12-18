/**
 * Dashboard — Blueprint 2.4 read endpoints plus document approval.
 *
 *   GET  /workspace/status        -> { entity_count, decision_count, source_count, gap_count, last_ingested_at }
 *   GET  /gaps?limit=             -> { gaps, unanswered_questions }
 *   GET  /documents               -> { documents }
 *   POST /documents/:id/approve   -> { document, approvals_received, verified }
 *   GET  /experts/:concept        -> { experts, gap_risk }
 */

import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";

import { apiGet, apiPost, formatApiError } from "../../apiClient";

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

export interface Expert {
  entity_id: string;
  name: string;
  contribution_score: number;
}

export interface ExpertsResponse {
  experts: Expert[];
  gap_risk: string;
}

export interface DashboardProps {
  /** Bearer token from the Google sign-in session. */
  token: string | null;
}

const APPROVALS_REQUIRED = 2;

interface GapItem {
  text: string;
  askedBy: string | null;
  askedAt: string | null;
  askCount: number | null;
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

export function Dashboard({ token }: DashboardProps) {
  const [status, setStatus] = useState<WorkspaceStatus | null>(null);
  const [gaps, setGaps] = useState<GapsResponse | null>(null);
  const [documents, setDocuments] = useState<GeneratedDocument[]>([]);
  const [experts, setExperts] = useState<ExpertsResponse | null>(null);
  const [concept, setConcept] = useState("JWT auth");
  const [isLoading, setIsLoading] = useState(false);
  const [approvingId, setApprovingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const loadAll = useCallback(() => {
    setIsLoading(true);
    setError(null);

    Promise.all([
      apiGet<WorkspaceStatus>("workspace/status", { token }),
      apiGet<GapsResponse>("gaps", { token, params: { limit: 200 } }),
      apiGet<DocumentsResponse>("documents", { token }),
    ])
      .then(([statusData, gapsData, documentsData]) => {
        setStatus(statusData);
        setGaps(gapsData);
        setDocuments(documentsData.documents ?? []);
      })
      .catch((err) => setError(`Could not load the dashboard. ${formatApiError(err)}`))
      .finally(() => setIsLoading(false));
  }, [token]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const approve = (id: string) => {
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
        setNotice(
          `Approved. ${data.approvals_received} of ${APPROVALS_REQUIRED} approvals received.`
        );
      })
      .catch((err) =>
        setError(`Could not approve this document. ${formatApiError(err)}`)
      )
      .finally(() => setApprovingId(null));
  };

  const lookupExperts = (event: FormEvent) => {
    event.preventDefault();
    if (!concept.trim()) {
      setError("Enter a concept name before you look up experts.");
      return;
    }
    setError(null);
    setNotice(null);
    setIsLoading(true);

    apiGet<ExpertsResponse>(
      `experts/${encodeURIComponent(concept.trim())}`,
      { token }
    )
      .then(setExperts)
      .catch((err) =>
        setError(`Could not look up experts. ${formatApiError(err)}`)
      )
      .finally(() => setIsLoading(false));
  };

  const gapItems = mergeGaps(gaps);

  const stats: { label: string; value: number | string }[] = status
    ? [
        { label: "Entities", value: status.entity_count },
        { label: "Decisions", value: status.decision_count },
        { label: "Sources", value: status.source_count },
        { label: "Gaps", value: status.gap_count },
        {
          label: "Last ingest",
          value: status.last_ingested_at
            ? new Date(status.last_ingested_at).toLocaleString()
            : "never",
        },
      ]
    : [];

  return (
    <section className="space-y-4">
      <div className="flex items-center gap-3">
        <h2 className="text-base font-medium">Workspace status</h2>
        <button
          type="button"
          onClick={loadAll}
          disabled={isLoading}
          className="ml-auto rounded border border-gray-300 px-3 py-1 text-xs text-gray-700 hover:bg-gray-50 disabled:opacity-50 focus:outline-none focus:ring-2 focus:ring-primary-500"
        >
          {isLoading ? "Refreshing…" : "Refresh"}
        </button>
      </div>

      {error && (
        <p
          role="alert"
          className="rounded border-l-4 border-error-600 bg-error-50 p-3 text-sm text-error-600"
        >
          {error}
        </p>
      )}

      {notice && (
        <p
          role="status"
          className="rounded border-l-4 border-success-600 bg-success-50 p-3 text-sm text-success-600"
        >
          {notice}
        </p>
      )}

      {!status && isLoading && (
        <p className="text-sm text-muted-foreground">Loading workspace status…</p>
      )}

      {stats.length > 0 && (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
          {stats.map((stat) => (
            <div key={stat.label} className="card p-4">
              <p className="text-xs text-muted-foreground">{stat.label}</p>
              <p className="mt-1 text-2xl font-semibold">{stat.value}</p>
            </div>
          ))}
        </div>
      )}

      <div className="grid gap-4 lg:grid-cols-2">
        <div className="card p-4">
          <h3 className="mb-3 text-sm font-medium">
            Knowledge gaps ({gapItems.length})
          </h3>

          <ul className="space-y-2 text-xs">
            {gapItems.map((gap) => (
              <li
                key={gap.text}
                className="border-l-4 border-warning-600 bg-warning-50 p-2"
              >
                <p className="font-medium">{gap.text}</p>
                <p className="text-muted-foreground">
                  {gap.askedBy ? `asked by ${gap.askedBy}` : "asked in the workspace"}
                  {gap.askedAt
                    ? ` on ${new Date(gap.askedAt).toLocaleDateString()}`
                    : ""}
                  {gap.askCount !== null ? `, asked ${gap.askCount} times` : ""}
                </p>
              </li>
            ))}

            {gaps && gapItems.length === 0 && (
              <li className="text-muted-foreground">No open knowledge gaps.</li>
            )}
            {!gaps && isLoading && (
              <li className="text-muted-foreground">Loading knowledge gaps…</li>
            )}
          </ul>
        </div>

        <div className="card p-4">
          <h3 className="mb-3 text-sm font-medium">Documents ({documents.length})</h3>

          <ul className="space-y-2 text-xs">
            {documents.map((document) => (
              <li key={document.id} className="border-l-4 border-gray-300 bg-gray-50 p-2">
                <div className="flex items-baseline justify-between gap-2">
                  <p className="font-medium">
                    {document.doc_type === "knowledge_transfer"
                      ? "Knowledge transfer document"
                      : document.doc_type}{" "}
                    · {document.trust_tier}
                  </p>
                  <span className="text-muted-foreground">
                    {document.approvals_received}/{APPROVALS_REQUIRED}
                  </span>
                </div>

                <p className="text-muted-foreground">
                  About:{" "}
                  {document.subject_entity_id
                    ? document.subject_entity_id
                    : "not provided by the server response"}
                </p>

                {document.verified_at ? (
                  <p className="text-success-600">
                    verified {new Date(document.verified_at).toLocaleDateString()}
                  </p>
                ) : (
                  <button
                    type="button"
                    onClick={() => approve(document.id)}
                    disabled={approvingId === document.id}
                    className="mt-1 text-primary-600 hover:text-primary-700 disabled:opacity-50 focus:outline-none focus:ring-2 focus:ring-primary-500"
                  >
                    {approvingId === document.id ? "Approving…" : "Approve"}
                  </button>
                )}
              </li>
            ))}

            {documents.length === 0 && !isLoading && (
              <li className="text-muted-foreground">No generated documents.</li>
            )}
            {documents.length === 0 && isLoading && (
              <li className="text-muted-foreground">Loading documents…</li>
            )}
          </ul>
        </div>
      </div>

      <form onSubmit={lookupExperts} className="card flex flex-wrap items-end gap-2 p-4">
        <label className="flex-1 min-w-[220px] text-sm">
          <span className="mb-1 block text-xs text-muted-foreground">
            Who knows about a concept
          </span>
          <input
            type="text"
            value={concept}
            onChange={(event) => setConcept(event.target.value)}
            className="w-full rounded border border-gray-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary-500"
          />
        </label>
        <button
          type="submit"
          className="rounded bg-primary-600 px-4 py-2 text-sm text-white hover:bg-primary-700 focus:outline-none focus:ring-2 focus:ring-primary-500"
        >
          Look up experts
        </button>

        {experts && (
          <div className="w-full text-xs">
            <p className="mb-1 text-muted-foreground">gap risk: {experts.gap_risk}</p>
            <ul className="space-y-1">
              {experts.experts.map((expert) => (
                <li key={expert.entity_id}>
                  {expert.name} — {Math.round(expert.contribution_score * 100)}%
                </li>
              ))}
              {experts.experts.length === 0 && (
                <li className="text-muted-foreground">No expert edges for this concept.</li>
              )}
            </ul>
          </div>
        )}
      </form>
    </section>
  );
}

export default Dashboard;
