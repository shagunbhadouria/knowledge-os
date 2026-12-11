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

import { apiGet, apiPost, ApiRequestError } from "../../apiClient";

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
  /** Dev JWT pasted in the login box. */
  token: string | null;
}

const APPROVALS_REQUIRED = 2;

export function Dashboard({ token }: DashboardProps) {
  const [status, setStatus] = useState<WorkspaceStatus | null>(null);
  const [gaps, setGaps] = useState<GapsResponse | null>(null);
  const [documents, setDocuments] = useState<GeneratedDocument[]>([]);
  const [experts, setExperts] = useState<ExpertsResponse | null>(null);
  const [concept, setConcept] = useState("JWT auth");
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fail = (err: unknown) =>
    setError(err instanceof ApiRequestError ? `${err.code}: ${err.message}` : String(err));

  const loadAll = useCallback(() => {
    setIsLoading(true);
    setError(null);

    Promise.all([
      apiGet<WorkspaceStatus>("workspace/status", { token }),
      apiGet<GapsResponse>("gaps", { token, params: { limit: 20 } }),
      apiGet<DocumentsResponse>("documents", { token }),
    ])
      .then(([statusData, gapsData, documentsData]) => {
        setStatus(statusData);
        setGaps(gapsData);
        setDocuments(documentsData.documents ?? []);
      })
      .catch(fail)
      .finally(() => setIsLoading(false));
  }, [token]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const approve = (id: string) => {
    setError(null);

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
      })
      .catch(fail);
  };

  const lookupExperts = (event: FormEvent) => {
    event.preventDefault();
    if (!concept.trim()) return;
    setError(null);

    apiGet<ExpertsResponse>(`experts/${encodeURIComponent(concept.trim())}`, { token })
      .then(setExperts)
      .catch(fail);
  };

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
          className="ml-auto rounded border border-gray-300 px-3 py-1 text-xs text-gray-700 hover:bg-gray-50 disabled:opacity-50"
        >
          {isLoading ? "Refreshing…" : "Refresh"}
        </button>
      </div>

      {error && (
        <p className="rounded border-l-4 border-error-600 bg-error-50 p-3 text-sm text-error-600">
          {error}
        </p>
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
            Gaps ({gaps?.gaps.length ?? 0}) · unanswered questions (
            {gaps?.unanswered_questions.length ?? 0})
          </h3>

          <ul className="space-y-2 text-xs">
            {(gaps?.gaps ?? []).map((gap, index) => (
              <li key={`${gap.text}-${index}`} className="border-l-4 border-warning-600 bg-warning-50 p-2">
                <p className="font-medium">{gap.text}</p>
                <p className="text-muted-foreground">
                  asked by {gap.asked_by} · {new Date(gap.asked_at).toLocaleDateString()}
                </p>
              </li>
            ))}

            {(gaps?.unanswered_questions ?? []).map((question) => (
              <li key={question.id} className="border-l-4 border-error-600 bg-error-50 p-2">
                <p className="font-medium">{question.text}</p>
                <p className="text-muted-foreground">asked {question.ask_count} times</p>
              </li>
            ))}

            {!gaps?.gaps.length && !gaps?.unanswered_questions.length && (
              <li className="text-muted-foreground">No open gaps.</li>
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
                    {document.doc_type} · {document.trust_tier}
                  </p>
                  <span className="text-muted-foreground">
                    {document.approvals_received}/{APPROVALS_REQUIRED}
                  </span>
                </div>

                {document.verified_at ? (
                  <p className="text-success-600">
                    verified {new Date(document.verified_at).toLocaleDateString()}
                  </p>
                ) : (
                  <button
                    type="button"
                    onClick={() => approve(document.id)}
                    className="mt-1 text-primary-600 hover:text-primary-700"
                  >
                    Approve
                  </button>
                )}
              </li>
            ))}

            {documents.length === 0 && (
              <li className="text-muted-foreground">No generated documents.</li>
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
            className="w-full rounded border border-gray-300 px-3 py-2 text-sm"
          />
        </label>
        <button
          type="submit"
          className="rounded bg-primary-600 px-4 py-2 text-sm text-white hover:bg-primary-700"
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
