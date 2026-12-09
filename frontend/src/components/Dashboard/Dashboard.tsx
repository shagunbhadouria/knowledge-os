/**
 * Dashboard component - workspace status, gaps, documents, experts.
 *
 * Features:
 * - /workspace/status stats
 * - /gaps listing with approve buttons
 * - /documents listing with approve
 * - /experts/:concept lookup
 * - CORS-aware headers
 */

import { useEffect, useState } from "react";
import { getApi } from "../../apiClient";

export interface WorkspaceStats {
  total_concepts: number;
  total_entities: number;
  total_decisions: number;
  total_sources: number;
  active_decisions: number;
  pending_approvals: number;
}

export interface Gap {
  id: string;
  title: string;
  description: string;
  severity: "low" | "medium" | "high";
  created_at: string;
  related_concept?: string;
}

export interface Document {
  id: string;
  title: string;
  content_type: "internal" | "external";
  status: "pending" | "approved" | "rejected";
  created_at: string;
  approved_at?: string;
  approved_by?: string;
}

export interface Expert {
  id: string;
  name: string;
  expertise_areas: string[];
  contribution_weight: number;
  last_active_at: string;
}

export interface DashboardProps {
  /** Auto-refresh data on mount */
  autoRefresh?: boolean;
  /** Refresh interval in milliseconds */
  refreshInterval?: number;
}

/** Main Dashboard component */
export const Dashboard: React.FC<DashboardProps> = ({
  autoRefresh = true,
  refreshInterval = 30000,
}) => {
  const [stats, setStats] = useState<WorkspaceStats | null>(null);
  const [gaps, setGaps] = useState<Gap[]>([]);
  const [documents, setDocuments] = useState<Document[]>([]);
  const [experts, setExperts] = useState<Expert[]>([]);
  const [selectedDoc, setSelectedDoc] = useState<Document | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [refreshCount, setRefreshCount] = useState<number>(0);

  // Load workspace stats
  const loadStats = async () => {
    setIsLoading(true);
    try {
      const response = await getApi<WorkspaceStats>("workspace/status");
      if (response.status === "success" && response.data) {
        setStats(response.data);
      }
    } catch (err) {
      console.error("Failed to load workspace stats:", err);
    } finally {
      setIsLoading(false);
    }
  };

  // Load gaps
  const loadGaps = async () => {
    setIsLoading(true);
    try {
      const response = await getApi<Gap[]>("gaps");
      if (response.status === "success" && response.data) {
        setGaps(response.data);
      }
    } catch (err) {
      console.error("Failed to load gaps:", err);
    } finally {
      setIsLoading(false);
    }
  };

  // Load documents
  const loadDocuments = async () => {
    setIsLoading(true);
    try {
      const response = await getApi<Document[]>("documents");
      if (response.status === "success" && response.data) {
        setDocuments(response.data);
      }
    } catch (err) {
      console.error("Failed to load documents:", err);
    } finally {
      setIsLoading(false);
    }
  };

  // Load experts for a concept
  const loadExperts = async (concept: string) => {
    setIsLoading(true);
    try {
      const response = await getApi<Expert[]>(`experts/${concept}`);
      if (response.status === "success" && response.data) {
        setExperts(response.data);
      }
    } catch (err) {
      console.error("Failed to load experts:", err);
    } finally {
      setIsLoading(false);
    }
  };

  // Approve a document
  const approveDocument = async (docId: string) => {
    setIsLoading(true);
    try {
      const response = await putApi<Document>(`documents/${docId}/approve`, {});
      if (response.status === "success" && response.data) {
        setDocuments((prev) =>
          prev.map((doc) =>
            doc.id === docId ? { ...doc, status: "approved", approved_at: new Date().toISOString() } : doc
          )
        );
        // Reload documents
        loadDocuments();
      }
    } catch (err) {
      console.error("Failed to approve document:", err);
    } finally {
      setIsLoading(false);
    }
  };

  // Initial load
  useEffect(() => {
    loadStats();
    loadGaps();
    loadDocuments();
  }, []);

  // Auto-refresh loop
  useEffect(() => {
    if (!autoRefresh) return;

    const intervalId = setInterval(() => {
      loadStats();
      loadGaps();
      loadDocuments();
      setRefreshCount((c) => c + 1);
    }, refreshInterval);

    return () => clearInterval(intervalId);
  }, [autoRefresh, refreshInterval]);

  return (
    <div className="dashboard p-4 max-w-6xl">
      <header className="flex flex-col lg:flex-row gap-4 mb-4">
        <div className="flex-1">
          <h2 className="text-xl font-semibold">Workspace Status</h2>
        </div>

        {/* Refresh button */}
        <button
          onClick={() => {
            loadStats();
            loadGaps();
            loadDocuments();
            setRefreshCount((c) => c + 1);
          }}
          className="ml-auto text-sm text-primary-600 hover:text-primary-700"
        >
          Refresh
        </button>
      </header>

      {/* Stats summary */}
      {stats && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4 mb-4">
          <div>
            <p className="text-muted-foreground text-sm">Concepts</p>
            <p className="text-3xl font-bold">{stats.total_concepts}</p>
          </div>
          <div>
            <p className="text-muted-foreground text-sm">Entities</p>
            <p className="text-3xl font-bold">{stats.total_entities}</p>
          </div>
          <div>
            <p className="text-muted-foreground text-sm">Decisions</p>
            <p className="text-3xl font-bold">{stats.total_decisions}</p>
          </div>
        </div>

        {/* Gaps section */}
        {gaps.length > 0 && (
          <div className="card bg-white rounded-lg p-4 mb-4">
            <h3 className="text-lg font-semibold mb-3">Gaps ({gaps.length})</h3>
            <div className="space-y-3">
              {gaps.map((gap) => (
                <div
                  key={gap.id}
                  className={`p-3 rounded-lg ${gap.severity === "high"
                    ? "bg-error-50 border-l-4 border-error-600"
                    : gap.severity === "medium"
                      ? "bg-warning-50 border-l-4 border-warning-600"
                      : "bg-success-50 border-l-4 border-success-600"}
                  `}
                >
                  <div className="flex justify-between items-start">
                    <h4 className="font-medium">{gap.title}</h4>
                    <span
                      className={`text-xs capitalize ${gap.severity}`
                      }
                    >
                      {gap.severity}
                    </span>
                  </div>
                  <p className="text-xs text-muted-foreground line-clamp-2">
                    {gap.description}
                  </p>
                </div>
              ))}
            </div>
          </div>
        }}

        {/* Documents section */}
        <div className="card bg-white rounded-lg p-4 mb-4">
          <h3 className="text-lg font-semibold mb-3">Documents ({documents.length})</h3>
          <div className="space-y-3">
            {documents.map((doc) => (
              <div
                key={doc.id}
                className={`p-3 rounded-lg ${
                  doc.status === "approved"
                    ? "bg-success-50 border-l-4 border-success-600"
                    : doc.status === "pending"
                      ? "bg-warning-50 border-l-4 border-warning-600"
                      : "bg-error-50 border-l-4 border-error-600"
                }`}
              >
                <div className="flex justify-between items-start">
                  <h4 className="font-medium">{doc.title}</h4>
                  <span
                    className="text-xs capitalize"
                    >
                      {doc.status}
                    </span>
                </div>
                {doc.status === "pending" && (
                  <button
                    onClick={() => approveDocument(doc.id)}
                    className="mt-1 text-xs text-primary-600 hover:text-primary-700"
                  >
                    Approve
                  </button>
                )}
                {doc.status !== "pending" && (
                  <p className="text-xs text-muted-foreground">
                    {doc.approved_at
                      ? `Approved by ${doc.approved_at}`
                      : ""}
                  </p>
                )}
              </div>
            ))}
          </div>
        </div>

        {/* Experts section */}
        {!experts.length && (
          <div className="mt-6 card bg-white rounded-lg p-4">
            <h3 className="text-lg font-semibold mb-3">Experts</h3>
            <p className="text-muted-foreground">
              Select a concept from Knowledge Graph to see experts
            </p>
          </div>
        )}
      </div>
    </div>
  );
};

export default Dashboard;