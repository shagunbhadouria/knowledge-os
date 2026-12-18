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
import type { ForceGraphMethods } from "react-force-graph-2d";

import { apiGet, formatApiError } from "../../apiClient";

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
  /** Bearer token from the Google sign-in session. */
  token: string | null;
}

interface LabelBox {
  left: number;
  right: number;
  top: number;
  bottom: number;
}

function toIso(date: string): string {
  return new Date(`${date}T00:00:00Z`).toISOString();
}

function describe(row: Record<string, unknown>): string {
  const name = row.name ?? row.id ?? row.text ?? row.code;
  return typeof name === "string" ? name : JSON.stringify(row);
}

function nodeDisplayName(node: GraphNode): string {
  const props = node.properties ?? {};
  const name =
    props.name ??
    props.canonical_name ??
    props.statement ??
    props.content_preview ??
    props.text ??
    props.external_id ??
    node.id;
  return String(name ?? "");
}

/**
 * Pick a key /graph/node accepts for this node. Decisions are stored with a
 * uid that the endpoint's property allowlist rejects, so use the statement.
 * Single-label responses can also have an empty id; fall back to the label's
 * natural key in that case.
 */
function nodeLookup(node: GraphNode): { keyProperty: string; keyValue: string } {
  const props = node.properties ?? {};
  if (node.type === "Decision") {
    const statement = props.statement;
    if (typeof statement === "string" && statement) {
      return { keyProperty: "statement", keyValue: statement };
    }
  }
  if (!node.id) {
    const byType: Record<string, string> = {
      Concept: "name",
      Entity: "canonical_name",
      Decision: "statement",
      Source: "external_id",
      Question: "text",
    };
    const keyProperty = byType[node.type] ?? "name";
    const value = props[keyProperty];
    if (value !== undefined && value !== null && String(value)) {
      return { keyProperty, keyValue: String(value) };
    }
  }
  return {
    keyProperty: String(props.key_property ?? "name"),
    keyValue: node.id,
  };
}

function boxesOverlap(a: LabelBox, b: LabelBox): boolean {
  return !(
    a.right < b.left ||
    a.left > b.right ||
    a.bottom < b.top ||
    a.top > b.bottom
  );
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
  const [detailLoading, setDetailLoading] = useState(false);
  const [width, setWidth] = useState(640);

  const containerRef = useRef<HTMLDivElement | null>(null);
  const graphRef = useRef<ForceGraphMethods | undefined>(undefined);
  const shouldFitRef = useRef(false);
  const drawnLabelsRef = useRef<LabelBox[]>([]);

  // Load nodes whenever the label, token or slider date changes. The short
  // delay stops a dragged slider from sending a request per pixel. In the
  // "All" view the slider redraws the graph as it was on that day.
  useEffect(() => {
    if (!token) return;
    let active = true;
    let fitTimer: number | null = null;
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
          shouldFitRef.current = true;
          // Fit once the data reaches the canvas, then again when the
          // force layout settles so the whole graph stays inside the box.
          fitTimer = window.setTimeout(() => {
            if (active) graphRef.current?.zoomToFit(450, 50);
          }, 600);
        })
        .catch((err) => {
          if (!active) return;
          setError(`Could not load graph nodes. ${formatApiError(err)}`);
        })
        .finally(() => active && setIsLoading(false));
    }, 250);

    return () => {
      active = false;
      clearTimeout(timer);
      if (fitTimer !== null) window.clearTimeout(fitTimer);
    };
  }, [label, token, at]);

  // Give clustered nodes more room so labels have space to breathe.
  useEffect(() => {
    const graph = graphRef.current;
    if (!graph) return;
    const charge = graph.d3Force("charge");
    if (charge && typeof charge.strength === "function") charge.strength(-160);
    if (charge && typeof charge.distanceMax === "function") charge.distanceMax(420);
    const linkForce = graph.d3Force("link");
    if (linkForce && typeof linkForce.distance === "function") linkForce.distance(70);
    graph.d3ReheatSimulation?.();
  }, [nodes.length, links.length]);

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
    if (!token) {
      setError("Sign in first. Graph history needs an account.");
      return;
    }
    setIsLoading(true);
    setError(null);

    apiGet<GraphHistoryResponse>("graph/history", {
      token,
      // "All" is a view only; the time slider replays Decisions, the type that
      // gets reversed and superseded.
      params: { at: toIso(at), type: label === "All" ? "Decision" : label },
    })
      .then(setHistory)
      .catch((err) =>
        setError(`Could not load graph history. ${formatApiError(err)}`)
      )
      .finally(() => setIsLoading(false));
  }, [at, label, token]);

  const selectNode = (node: GraphNode) => {
    if (!token) {
      setError("Sign in first. Node details need an account.");
      return;
    }
    setError(null);
    setDetailLoading(true);
    const lookup = nodeLookup(node);

    apiGet<NodeDetailResponse>(
      `graph/node/${encodeURIComponent(lookup.keyValue)}`,
      {
        token,
        params: {
          type: node.type || label,
          key_property: lookup.keyProperty,
        },
      }
    )
      .then(setSelected)
      .catch((err) =>
        setError(`Could not load node details. ${formatApiError(err)}`)
      )
      .finally(() => setDetailLoading(false));
  };

  const idMap = new Map<string, string>();
  const graphNodes = nodes.map((node) => {
    const lookup = nodeLookup(node);
    const graphId = lookup.keyValue || `${node.type}:${nodeDisplayName(node)}`;
    if (node.id) idMap.set(node.id, graphId);
    return {
      id: graphId,
      name: nodeDisplayName(node),
      type: node.type,
    };
  });
  const graphData = {
    nodes: graphNodes,
    links: links.map((link) => ({
      source: idMap.get(link.source) ?? link.source,
      target: idMap.get(link.target) ?? link.target,
    })),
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
            className="rounded border border-gray-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary-500"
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
            className="rounded border border-gray-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary-500"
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
          className="rounded bg-primary-600 px-4 py-2 text-sm text-white hover:bg-primary-700 disabled:opacity-50 focus:outline-none focus:ring-2 focus:ring-primary-500"
        >
          Load temporal state
        </button>

        <span className="text-xs text-muted-foreground">
          {isLoading ? "loading…" : `${nodes.length} of ${total} ${label} nodes`}
        </span>
      </div>

      {error && (
        <p
          role="alert"
          className="rounded border-l-4 border-error-600 bg-error-50 p-3 text-sm text-error-600"
        >
          {error}
        </p>
      )}

      <div className="grid gap-4 lg:grid-cols-[1fr_320px]">
        <div ref={containerRef} className="card overflow-hidden">
          <ForceGraph2D
            ref={graphRef}
            graphData={graphData}
            width={width}
            height={420}
            nodeRelSize={5}
            nodeLabel={(node) =>
              `${String((node as { name?: string }).name ?? "")} (${
                String((node as { type?: string }).type ?? "")
              })`
            }
            nodeAutoColorBy="type"
            linkLabel={(link) => String((link as { type?: string }).type ?? "")}
            linkDirectionalArrowLength={3}
            cooldownTicks={120}
            cooldownTime={4000}
            nodeCanvasObjectMode={() => "after"}
            onRenderFramePre={() => {
              drawnLabelsRef.current = [];
            }}
            nodeCanvasObject={(node, ctx, scale) => {
              const n = node as {
                name?: string;
                x?: number;
                y?: number;
              };
              if (!n.name || n.x === undefined || n.y === undefined) return;

              const text = n.name.trim();
              if (!text) return;

              const fontSize = 11 / scale;
              ctx.font = `${fontSize}px ui-sans-serif, system-ui, sans-serif`;
              const textWidth = ctx.measureText(text).width;
              const padX = 3 / scale;
              const top = n.y + 8 / scale;
              const box: LabelBox = {
                left: n.x - textWidth / 2 - padX,
                right: n.x + textWidth / 2 + padX,
                top: top - 1 / scale,
                bottom: top + fontSize + 2 / scale,
              };

              // Skip a label that would overlap one already drawn this frame.
              // Hovering the node still shows its full name in the tooltip.
              const drawn = drawnLabelsRef.current;
              if (drawn.some((other) => boxesOverlap(other, box))) return;
              drawn.push(box);

              ctx.textAlign = "center";
              ctx.textBaseline = "top";
              ctx.fillStyle = "#374151";
              ctx.fillText(text, n.x, top);
            }}
            onEngineStop={() => {
              if (!shouldFitRef.current) return;
              shouldFitRef.current = false;
              graphRef.current?.zoomToFit(500, 50);
            }}
            onNodeClick={(node) => {
              const id = String((node as { id?: string }).id ?? "");
              const found = nodes.find(
                (candidate) =>
                  nodeLookup(candidate).keyValue === id || candidate.id === id
              );
              if (found) selectNode(found);
            }}
          />
        </div>

        <aside className="card h-fit p-4">
          {detailLoading ? (
            <p className="text-sm text-muted-foreground">Loading node details…</p>
          ) : selected ? (
            <div className="space-y-3">
              <div>
                <h3 className="text-base font-medium">
                  {nodeDisplayName(selected.node)}
                </h3>
                <p className="text-xs text-muted-foreground">
                  {selected.node.type}
                </p>
              </div>

              <div>
                <h4 className="mb-1 text-xs font-medium uppercase text-muted-foreground">
                  Properties
                </h4>
                <dl className="space-y-1 text-xs">
                  {Object.entries(selected.node.properties).map(([key, value]) => (
                    <div key={key} className="flex gap-2">
                      <dt className="shrink-0 text-muted-foreground">{key}</dt>
                      <dd className="break-all">
                        {Array.isArray(value) ? value.join(", ") : String(value)}
                      </dd>
                    </div>
                  ))}
                </dl>
              </div>

              <div className="text-xs text-muted-foreground">
                <p>relationships: {selected.relationships.length}</p>
                <p>sources: {selected.sources.length}</p>
              </div>

              <button
                type="button"
                onClick={() => setSelected(null)}
                className="text-xs text-primary-600 hover:text-primary-700 focus:outline-none focus:ring-2 focus:ring-primary-500"
              >
                Close
              </button>
            </div>
          ) : (
            <p className="text-sm text-muted-foreground">
              Click a node to load its details.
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
              {historyNodes.length === 0 && (
                <li>No nodes were valid at this time.</li>
              )}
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
              {history.changes_since.length === 0 && (
                <li>Nothing ended after this date.</li>
              )}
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
