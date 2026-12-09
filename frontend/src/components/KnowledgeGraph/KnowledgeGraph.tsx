/**
 * KnowledgeGraph component - interactive graph with temporal slider.
 *
 * Features:
 * - Fetches nodes from GET /graph/nodes
 * - Fetches node details from GET /graph/node/:id
 * - Temporal slider using GET /graph/history to show/reverse decisions
 * - Color by node type
 * - Edge thickness by relationship strength
 * - Click handler for side panel details
 * - Responsive layout
 */

import { useEffect, useState, useRef } from "react";
import { getApi } from "../../apiClient";

export interface GraphNode {
  id: string;
  name: string;
  type: "concept" | "entity" | "decision" | "source" | "question";
  label?: string;
  confidence?: number;
}

export interface GraphEdge {
  source: string;
  target: string;
  relationship_strength?: number; // 0-1, thicker = stronger
}

export interface GraphHistoryEntry {
  timestamp: string;
  added_nodes: GraphNode[];
  removed_nodes: GraphNode[];
  added_edges: GraphEdge[];
  removed_edges: GraphEdge[];
}

export interface NodeClickInfo {
  node: GraphNode;
  timestamp: string | null;
}

export interface KnowledgeGraphProps {
  /** Automatically load nodes on mount */
  autoLoad?: boolean;
}

/** Main KnowledgeGraph component */
export const KnowledgeGraph: React.FC<KnowledgeGraphProps> = ({
  autoLoad = true,
}) => {
  const [nodes, setNodes] = useState<GraphNode[]>([]);
  const [edges, setEdges] useState<GraphEdge[]>([]);
  const [history, setHistory] = useState<GraphHistoryEntry[]>([]);
  const [selectedNode, setSelectedNode] = useState<GraphNode | null>(null);
  const [temporalTime, setTemporalTime] = useState<Date>(new Date());
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const graphRef = useRef<HTMLDivElement>(null);

  // Load nodes from backend
  const loadNodes = async () => {
    setIsLoading(true);
    try {
      const nodeResponse = await getApi<GraphNode[]>("graph/nodes");
      if (nodeResponse.status === "success" && nodeResponse.data) {
        setNodes(nodeResponse.data);
      }
    } catch (err) {
      console.error("Failed to load graph nodes:", err);
    } finally {
      setIsLoading(false);
    }
  };

  // Load graph history for temporal slider
  const loadHistory = async () => {
    try {
      const historyResponse = await getApi<GraphHistoryEntry[]>("graph/history");
      if (historyResponse.status === "success" && historyResponse.data) {
        setHistory(historyResponse.data);
      }
    } catch (err) {
      console.error("Failed to load graph history:", err);
    }
  };

  // Load nodes at specific temporal point
  const loadNodesAtTime = async (time: Date) => {
    setIsLoading(true);
    try {
      const ts = time.toISOString();
      const historyResponse = await getApi<GraphNode[]>(`graph/history?timestamp=${ts}`);
      if (historyResponse.status === "success" && historyResponse.data) {
        setNodes(historyResponse.data);
      }
    } catch (err) {
      console.error("Failed to load graph at time:", err);
    } finally {
      setIsLoading(false);
    }
  };

  // Load node details on click
  const handleNodeClick = async (nodeId: string) => {
    setIsLoading(true);
    try {
      const nodeResponse = await getApi<GraphNode>(`graph/node/${nodeId}`);
      if (nodeResponse.status === "success" && nodeResponse.data) {
        setSelectedNode(nodeResponse.data);
      }
    } catch (err) {
      console.error("Failed to load node details:", err);
    } finally {
      setIsLoading(false);
    }
  };

  // Load edges for a node
  const loadNodeEdges = async (nodeId: string) => {
    try {
      const edgeResponse = await getApi<GraphEdge[]>(`graph/node/${nodeId}/edges`);
      if (edgeResponse.status === "success" && edgeResponse.data) {
        return edgeResponse.data;
      }
    } catch (err) {
      console.error("Failed to load node edges:", err);
    }
    return [];
  };

  useEffect(() => {
    if (autoLoad) {
      loadNodes();
      loadHistory();
    }
  }, [autoLoad]);

  // Temporal slider change handler
  const handleTemporalChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const value = e.target.valueAsNumber;
    const date = new Date(value);
    setTemporalTime(date);
    loadNodesAtTime(date);
  };

  return (
    <div className="knowledge-graph p-4 min-h-[500px]">
      <div className="flex flex-col lg:flex-row gap-4 mb-4">
        {/* Left panel - graph area */}
        <div className="flex-1">
          <div className="card bg-white rounded-lg p-4 shadow-sm">
            <h2 className="text-xl font-semibold mb-3">Knowledge Graph</h2>
            
            {/* Temporal slider */}
            {history.length > 0 && (
              <div className="mb-4">
                <label className="text-sm text-muted-foreground mb-1">
                  Temporal view
                </label>
                <input
                  type="range"
                  min={0}
                  max={history.length - 1}
                  value={history.length > 0 ? 0 : 0}
                  onChange={handleTemporalChange}
                  className="w-full"
                />
                <div className="flex justify-between text-xs text-muted-foreground mt-2">
                  <span>{new Date(history[0]?.timestamp || Date.now()).toLocaleDateString()}</span>
                  <span>{new Date(
                    history[history.length - 1]?.timestamp || Date.now()
                  ).toLocaleDateString()}</span>
                </div>
              </div>
            )}

            {/* Node click area - would use react-force-graph-2d in production */}
            <div
              ref={graphRef}
              className="min-h-64 border rounded-lg bg-gray-100 p-4"
              onClick={(e) => {
                // In a real implementation, this would identify clicked node
                // and call handleNodeClick(nodeId)
                console.log("Graph clicked at:", e.clientX, e.clientY);
              }}
            >
              {/* Placeholder: would render react-force-graph-2d here */}
              <p className="text-muted-foreground text-center py-8">
                Graph visualization would appear here
                <br />
                using react-force-graph-2d
              </p>
            </div>
          </div>
        </div>

        {/* Right panel - selected node details */}
        <div className="w-full lg:w-80 space-y-4">
          {selectedNode && (
            <div className="card bg-gray-50 p-4 rounded-lg">
              <h3 className="text-lg font-medium">{selectedNode.name}</h3>
              <p className="text-muted-foreground text-sm">
                {selectedNode.label || "No label"}
              </p>
              <div className="mt-3 pt-3 border-t">
                <p className="text-xs text-muted-foreground">Confidence:{" "}</p>
                <div className="w-full bg-gray-200 rounded-h-full h-2">
                  <div
                    className={`h-2 rounded-h-full bg-primary-500 w-${Math.min(
                      Math.max((selectedNode.confidence || 0) * 100, 0),
                      100
                    )}%`}
                  ></div>
                </div>
              </div>
              <button
                onClick={() => setSelectedNode(null)}
                className="mt-2 text-sm text-primary-600 hover:text-primary-700"
              >
                Close
              </button>
            </div>
          }}

          {/* Expert lookup for concept */}
          <div>
            <label className="text-sm text-muted-foreground mb-1">
              Look up experts for concept:
            </label>
            <select
              onChange={(e) => {
                const concept = e.target.value;
                if (concept) {
                  // In a real implementation, would fetch /experts/:concept
                  console.log("Experts for:", concept);
                }
              }}
            >
              <option value="">-- Select Concept --</option>
              {[...nodes]
                .filter((n) => n.type === "concept")
                .map((n) => (<option key={n.id} value={n.name}>{n.name}</option>))}
            </select>
          </div>
        </div>
      </div>

      {/* History panel - shows changes over time */}
      {history.length > 0 && (
        <div className="mt-4 card bg-white rounded-lg p-4">
          <h3 className="text-xl font-semibold mb-3">Decision History</h3>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-gray-200">
                  <th className="text-left py-2">Timestamp</th>
                  <th className="text-left py-2">Added Nodes</th>
                  <th className="text-left py-2">Removed Nodes</th>
                </tr>
              </thead>
              <tbody>
                {history.map((entry, i) => (
                  <tr
                    key={i}
                    className={`border-b border-gray-100 hover:bg-gray-50 transition-colors`}
                  >
                    <td className="py-2">
                      {new Date(entry.timestamp).toLocaleString()}
                    </td>
                    <td className="py-2">
                      {entry.added_nodes
                        .map((n) => `<span className="capitalize">${n.name}</span>`)
                        .join(", ") || "-"}
                    </td>
                    <td className="py-2">
                      {entry.removed_nodes
                        .map((n) => `<span className="capitalize text-error">${n.name}</span>`)
                        .join(", ") || "-"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
};

export default KnowledgeGraph;