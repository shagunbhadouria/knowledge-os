/**
 * KnowledgeGraph — react-force-graph-2d over the Blueprint 2.4 graph routes.
 *
 *   GET /graph/nodes?type=<label>&limit=&offset=  -> { nodes, total }
 *   GET /graph/node/:id?type=<label>              -> { node, relationships, sources, confidence_breakdown }
 *   GET /graph/history?at=<ISO8601>&type=<label>  -> { node_state_at_timestamp, changes_since }
 *
 * `type` is required by both /graph/nodes and /graph/node, so the tab has a
 * node-label picker instead of guessing.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import ForceGraph2D from "react-force-graph-2d";

import { apiGet, ApiRequestError } from "../../apiClient";

const NODE_LABELS = [
  "All",
  "Concept",
  "Entity",
  "Decision",
  "Source",
  "Question",
  "Contradiction",
] as const;

type NodeLabel = (typeof NODE_LABELS)[number];

interface GraphNode {
  id: string;
  type: string;
  properties: Record<string, unknown>;
}

interface GraphNodesResponse {
  nodes: GraphNode[];
  total: number;
  links?: { source: string; target: string }[];
}

interface NodeDetailResponse {
  node: GraphNode;
  relationships: Record<string, unknown>[];
  sources: string[];
  confidence_breakdown: Record<string, unknown>;
}

interface GraphHistoryResponse {
  node_state_at_timestamp: {
    at?: string;
    label?: string;
    counts?: Record<string, number>;
    nodes?: Record<string, unknown>[];
  } | null;
  changes_since: Record<string, unknown>[];
}

export interface KnowledgeGraphProps {
  /** Dev JWT pasted in the login box. */
  token: string | null;
}

function toIso(date: string): string {
  return new Date(`${date}T00:00:00Z`).toISOString();
}

function describe(row: Record<string, unknown>): string {
  const name = row.name ?? row.id ?? row.text ?? row.code;
  return typeof name === "string" ? name : JSON.stringify(row);
}

export function KnowledgeGraph({ token }: KnowledgeGraphProps) {
  const [label, setLabel] = useState<NodeLabel>("All");
  const [nodes, setNodes] = useState<GraphNode[]>([]);
  const [links, setLinks] = useState<{ source: string; target: string }[]>([]);
  const [total, setTotal] = useState(0);
  const [selected, setSelected] = useState<NodeDetailResponse | null>(null);
  const [history, setHistory] = useState<GraphHistoryResponse | null>(null);
  const [at, setAt] = useState(() => new Date().toISOString().slice(0, 10));
  const [error, setError] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [width, setWidth] = useState(640);

  const containerRef = useRef<HTMLDivElement | null>(null);

  const fail = (err: unknown) =>
    setError(err instanceof ApiRequestError ? `${err.code}: ${err.message}` : String(err));

  // Load nodes whenever the label, token or slider date changes. The short
  // delay stops a dragged slider from sending a request per pixel. In the
  // "All" view the slider redraws the graph as it was on that day.
  useEffect(() => {
    let active = true;
    const timer = setTimeout(() => {
      setIsLoading(true);
      setSelected(null);
      setError(null);

      apiGet<GraphNodesResponse>("graph/nodes", {
        token,
        params: {
          type: label,
          limit: 100,
          ...(label === "All" ? { at: `${at}T23:59:59Z` } : {}),
        },
      })
        .then((data) => {
          if (!active) return;
          setNodes(data.nodes ?? []);
          setTotal(data.total ?? 0);
          setLinks(
            (data.links ?? []).map((link) => ({
              source: String(link.source),
              target: String(link.target),
            }))
          );
        })
        .catch((err) => active && fail(err))
        .finally(() => active && setIsLoading(false));
    }, 250);

    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [label, token, at]);

  // Track the graph container width so the canvas fills the card.
  useEffect(() => {
    const element = containerRef.current;
    if (!element) return;

    const observer = new ResizeObserver((entries) => {
      const next = entries[0]?.contentRect.width;
      if (next) setWidth(Math.max(320, Math.floor(next)));
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const loadHistory = useCallback(() => {
    setIsLoading(true);
    setError(null);

    apiGet<GraphHistoryResponse>("graph/history", {
      token,
      // "All" is a view only; the time slider replays Decisions, the type that
      // gets reversed and superseded.
      params: { at: toIso(at), type: label === "All" ? "Decision" : label },
    })
      .then(setHistory)
      .catch(fail)
      .finally(() => setIsLoading(false));
  }, [at, label, token]);

  const selectNode = (node: GraphNode) => {
    if (!token) {
      setError("Paste a dev token first — /graph/node requires a bearer token.");
      return;
    }
    setError(null);

    apiGet<NodeDetailResponse>(`graph/node/${encodeURIComponent(node.id)}`, {
      token,
      params: {
        type: node.type || label,
        key_property: String(node.properties?.key_property ?? "name"),
      },
    })
      .then(setSelected)
      .catch(fail);
  };

  const graphData = {
    nodes: nodes.map((node) => ({
      id: node.id,
      name: String(node.properties?.name ?? node.id),
      type: node.type,
    })),
    links: links,
  };

  const historyNodes = history?.node_state_at_timestamp?.nodes ?? [];

  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-sm">
          <span className="mb-1 block text-xs text-muted-foreground">Node label</span>
          <select
            value={label}
            onChange={(event) => setLabel(event.target.value as NodeLabel)}
            className="rounded border border-gray-300 px-3 py-2 text-sm"
          >
            {NODE_LABELS.map((option) => (
              <option key={option} value={option}>
                {option}
              </option>
            ))}
          </select>
        </label>

        <label className="text-sm">
          <span className="mb-1 block text-xs text-muted-foreground">
            Graph state at (UTC)
          </span>
          <input
            type="date"
            value={at}
            onChange={(event) => setAt(event.target.value)}
            className="rounded border border-gray-300 px-3 py-2 text-sm"
          />
        </label>

        <label className="text-sm flex-1 min-w-[200px]">
          <span className="mb-1 block text-xs text-muted-foreground">
            Temporal slider
          </span>
          <input
            type="range"
            min={0}
            max={365}
            value={Math.max(
              0,
              Math.round(
                (new Date().getTime() - new Date(`${at}T00:00:00Z`).getTime()) /
                  (1000 * 60 * 60 * 24)
              )
            )}
            onChange={(event) => {
              const daysAgo = Number(event.target.value);
              const date = new Date();
              date.setDate(date.getDate() - daysAgo);
              setAt(date.toISOString().slice(0, 10));
            }}
            className="w-full"
          />
          <span className="text-xs text-muted-foreground">{at}</span>
        </label>

        <button
          type="button"
          onClick={loadHistory}
          disabled={isLoading}
          className="rounded bg-primary-600 px-4 py-2 text-sm text-white hover:bg-primary-700 disabled:opacity-50"
        >
          Load temporal state
        </button>

        <span className="text-xs text-muted-foreground">
          {isLoading ? "loading…" : `${nodes.length} of ${total} ${label} nodes`}
        </span>
      </div>

      {error && (
        <p className="rounded border-l-4 border-error-600 bg-error-50 p-3 text-sm text-error-600">
          {error}
        </p>
      )}

      <div className="grid gap-4 lg:grid-cols-[1fr_320px]">
        <div ref={containerRef} className="card overflow-hidden">
          <ForceGraph2D
            graphData={graphData}
            width={width}
            height={420}
            nodeLabel={(node) => String((node as { name?: string }).name ?? "")}
            nodeAutoColorBy="type"
            linkLabel={(link) => String((link as { type?: string }).type ?? "")}
            nodeCanvasObjectMode={() => "after"}
            nodeCanvasObject={(node, ctx, scale) => {
              const n = node as { name?: string; x?: number; y?: number };
              if (!n.name || n.x === undefined || n.y === undefined) return;
              ctx.font = `${10 / scale}px sans-serif`;
              ctx.fillStyle = "#374151";
              ctx.textAlign = "center";
              ctx.fillText(n.name.slice(0, 28), n.x, n.y + 9);
            }}
            linkDirectionalArrowLength={3}
            onNodeClick={(node) => {
              const id = String((node as { id?: string }).id ?? "");
              const found = nodes.find((candidate) => candidate.id === id);
              if (found) selectNode(found);
            }}
          />
        </div>

        <aside className="card h-fit p-4">
          {selected ? (
            <div className="space-y-3">
              <div>
                <h3 className="text-base font-medium">{selected.node.id}</h3>
                <p className="text-xs text-muted-foreground">{selected.node.type}</p>
              </div>

              <div>
                <h4 className="mb-1 text-xs font-medium uppercase text-muted-foreground">
                  Properties
                </h4>
                <dl className="space-y-1 text-xs">
                  {Object.entries(selected.node.properties).map(([key, value]) => (
                    <div key={key} className="flex gap-2">
                      <dt className="shrink-0 text-muted-foreground">{key}</dt>
                      <dd className="break-all">{String(value)}</dd>
                    </div>
                  ))}
                </dl>
              </div>

              <p className="text-xs text-muted-foreground">
                relationships: {selected.relationships.length} · sources:{" "}
                {selected.sources.length}
              </p>

              <button
                type="button"
                onClick={() => setSelected(null)}
                className="text-xs text-primary-600 hover:text-primary-700"
              >
                Close
              </button>
            </div>
          ) : (
            <p className="text-sm text-muted-foreground">
              Click a node to load its detail from /graph/node/:id.
            </p>
          )}
        </aside>
      </div>

      {history && (
        <div className="grid gap-4 lg:grid-cols-2">
          <div className="card p-4">
            <h3 className="mb-2 text-sm font-medium">
              State at {history.node_state_at_timestamp?.at ?? toIso(at)}
            </h3>
            <ul className="space-y-1 text-xs text-muted-foreground">
              {Object.entries(history.node_state_at_timestamp?.counts ?? {}).map(
                ([key, value]) => (
                  <li key={key}>
                    {key}: {value}
                  </li>
                )
              )}
              {historyNodes.length === 0 && <li>No nodes were valid at this time.</li>}
              {historyNodes.slice(0, 10).map((row, index) => (
                <li key={`${describe(row)}-${index}`}>{describe(row)}</li>
              ))}
            </ul>
          </div>

          <div className="card p-4">
            <h3 className="mb-2 text-sm font-medium">
              Changed since ({history.changes_since.length})
            </h3>
            <ul className="space-y-1 text-xs text-muted-foreground">
              {history.changes_since.length === 0 && <li>Nothing ended after this date.</li>}
              {history.changes_since.map((row, index) => (
                <li key={`${describe(row)}-${index}`}>{describe(row)}</li>
              ))}
            </ul>
          </div>
        </div>
      )}
    </section>
  );
}

export default KnowledgeGraph;
