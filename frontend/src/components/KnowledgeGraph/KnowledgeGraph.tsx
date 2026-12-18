/**
 * Graph — a full-screen force graph over GET /graph/nodes?type=All.
 *
 * Name labels avoid overlap, search dims non-matches, clicking a node opens
 * a detail panel, and the bottom scrubber redraws the graph at a chosen date.
 */

import { useEffect, useMemo, useRef, useState } from "react";
import ForceGraph2D from "react-force-graph-2d";
import type { ForceGraphMethods } from "react-force-graph-2d";

import { apiGet, formatApiError } from "../../apiClient";
import { describeBreakdown, NODE_TYPES } from "../../evidence";
import { formatIsoDate } from "../../format";
import { colors, common, dot, graph, withAlpha } from "../../tokens";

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

export interface KnowledgeGraphProps {
  /** Bearer token from the Google sign-in session. */
  token: string | null;
  onOpenAsk?: () => void;
}

interface LabelBox {
  left: number;
  right: number;
  top: number;
  bottom: number;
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

function nodeTypeColor(type: string): string {
  return (colors.node as Record<string, string>)[type] ?? colors.slate;
}

function dotClass(type: string): string {
  return dot[type as keyof typeof dot] ?? dot.Neutral;
}

function formatPropertyValue(value: unknown): string {
  if (value === null || value === undefined) return "Not set";
  if (Array.isArray(value)) return value.join(", ") || "Not set";
  if (typeof value === "object") return JSON.stringify(value);
  const text = String(value);
  return text || "Not set";
}

function shortenLabel(text: string, maxChars: number): string {
  const trimmed = text.trim();
  if (trimmed.length <= maxChars) return trimmed;
  return `${trimmed.slice(0, maxChars - 1).trimEnd()}…`;
}

function describeRelationship(row: Record<string, unknown>): string {
  const parts = [row.type, row.direction, row.node_type, row.node_id]
    .filter((value) => value !== undefined && value !== null && String(value))
    .map((value) => String(value));
  if (parts.length > 0) return parts.join(" ");
  return JSON.stringify(row);
}

export function KnowledgeGraph({ token, onOpenAsk }: KnowledgeGraphProps) {
  const [nodes, setNodes] = useState<GraphNode[]>([]);
  const [links, setLinks] = useState<{ source: string; target: string }[]>([]);
  const [total, setTotal] = useState(0);
  const [selected, setSelected] = useState<NodeDetailResponse | null>(null);
  const [at, setAt] = useState(() => new Date().toISOString().slice(0, 10));
  const [search, setSearch] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);
  const [width, setWidth] = useState(640);
  const [height, setHeight] = useState(420);
  const [reloadKey, setReloadKey] = useState(0);

  const containerRef = useRef<HTMLDivElement | null>(null);
  const graphRef = useRef<ForceGraphMethods | undefined>(undefined);
  const shouldFitRef = useRef(false);
  const drawnLabelsRef = useRef<LabelBox[]>([]);

  // Load the All view whenever the date or token changes. The short delay
  // stops a dragged slider from sending a request per pixel.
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
          type: "All",
          limit: 100,
          at: `${at}T23:59:59Z`,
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
  }, [token, at, reloadKey]);

  // Give clustered nodes more room so labels have space to breathe.
  useEffect(() => {
    const graphInstance = graphRef.current;
    if (!graphInstance) return;
    const charge = graphInstance.d3Force("charge");
    if (charge && typeof charge.strength === "function") charge.strength(-160);
    if (charge && typeof charge.distanceMax === "function") charge.distanceMax(420);
    const linkForce = graphInstance.d3Force("link");
    if (linkForce && typeof linkForce.distance === "function") linkForce.distance(70);
    graphInstance.d3ReheatSimulation?.();
  }, [nodes, links]);

  // Track the canvas area so the graph fills the available box.
  useEffect(() => {
    const element = containerRef.current;
    if (!element) return;

    const observer = new ResizeObserver((entries) => {
      const rect = entries[0]?.contentRect;
      if (!rect) return;
      setWidth(Math.max(graph.minWidth, Math.floor(rect.width)));
      setHeight(Math.max(graph.minHeight, Math.floor(rect.height)));
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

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
          type: node.type,
          key_property: lookup.keyProperty,
        },
      }
    )
      .then(setSelected)
      .catch((err) => {
        setSelected(null);
        setError(`Could not load node details. ${formatApiError(err)}`);
      })
      .finally(() => setDetailLoading(false));
  };

  const graphData = useMemo(() => {
    const idMap = new Map<string, string>();
    const graphNodes = nodes.map((node) => {
      const lookup = nodeLookup(node);
      const graphId =
        lookup.keyValue || `${node.type}:${nodeDisplayName(node)}`;
      if (node.id) idMap.set(node.id, graphId);
      return {
        id: graphId,
        name: nodeDisplayName(node),
        type: node.type,
      };
    });
    return {
      nodes: graphNodes,
      links: links.map((link) => ({
        source: idMap.get(link.source) ?? link.source,
        target: idMap.get(link.target) ?? link.target,
      })),
    };
  }, [nodes, links]);

  const query = search.trim().toLowerCase();
  const matchesNode = (node: { name?: string }) =>
    !query || String(node.name ?? "").toLowerCase().includes(query);

  const daysAgo = Math.max(
    0,
    Math.min(
      365,
      Math.round(
        (Date.now() - new Date(`${at}T00:00:00Z`).getTime()) / 86400000
      )
    )
  );

  return (
    <section className={graph.page}>
      <div className={graph.toolbar}>
        <div className={graph.searchWrap}>
          <label className={common.srOnly} htmlFor="graph-search">
            Search nodes
          </label>
          <input
            id="graph-search"
            type="search"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Search nodes"
            className={graph.searchInput}
          />
        </div>
        <div className={graph.legend} aria-label="Node types">
          {NODE_TYPES.map((type) => (
            <span key={type} className={graph.legendItem}>
              <span
                className={`${graph.legendDot} ${dot[type]}`}
                aria-hidden="true"
              />
              {type}
            </span>
          ))}
        </div>
      </div>

      {error && (
        <div role="alert" className={graph.error}>
          <span>{error}</span>
          <button
            type="button"
            onClick={() => setReloadKey((value) => value + 1)}
            className={graph.retryButton}
          >
            Try again
          </button>
        </div>
      )}

      <div ref={containerRef} className={graph.canvasArea}>
        <div className={graph.canvasHost}>
          <ForceGraph2D
            ref={graphRef}
            graphData={graphData}
            width={width}
            height={height}
            backgroundColor={colors.white}
            nodeRelSize={5}
            nodeLabel={(node) => {
              const item = node as { name?: string; type?: string };
              return `${String(item.name ?? "")} (${String(item.type ?? "")})`;
            }}
            nodeColor={(node) => {
              const item = node as { name?: string; type?: string };
              return withAlpha(
                nodeTypeColor(item.type ?? ""),
                matchesNode(item) ? 1 : 0.18
              );
            }}
            linkLabel={(link) =>
              String((link as { type?: string }).type ?? "")
            }
            linkColor={() => colors.rule}
            linkDirectionalArrowLength={3}
            linkDirectionalArrowRelPos={1}
            cooldownTicks={120}
            cooldownTime={4000}
            nodeCanvasObjectMode={() => "after"}
            onRenderFramePre={() => {
              drawnLabelsRef.current = [];
            }}
            nodeCanvasObject={(node, ctx, scale) => {
              const item = node as {
                name?: string;
                type?: string;
                x?: number;
                y?: number;
              };
              if (
                !item.name ||
                item.x === undefined ||
                item.y === undefined
              ) {
                return;
              }
              if (!matchesNode(item)) return;

              const text = shortenLabel(item.name, graph.labelMaxChars);
              if (!text) return;

              const fontSize = graph.labelSize / scale;
              ctx.font = `500 ${fontSize}px ${graph.labelFont}`;
              const textWidth = ctx.measureText(text).width;
              const padX = 3 / scale;
              const top = item.y + 9 / scale;
              const box: LabelBox = {
                left: item.x - textWidth / 2 - padX,
                right: item.x + textWidth / 2 + padX,
                top: top - 1 / scale,
                bottom: top + fontSize + 2 / scale,
              };

              // Skip a label that would fall outside the canvas or overlap one
              // already drawn this frame. Hovering still shows the full name.
              const transform = ctx.getTransform();
              const screenLeft = transform.a * box.left + transform.e;
              const screenRight = transform.a * box.right + transform.e;
              const screenTop = transform.d * box.top + transform.f;
              const screenBottom = transform.d * box.bottom + transform.f;
              if (
                screenLeft < 4 ||
                screenRight > ctx.canvas.width - 4 ||
                screenTop < 4 ||
                screenBottom > ctx.canvas.height - 4
              ) {
                return;
              }

              const drawn = drawnLabelsRef.current;
              if (drawn.some((other) => boxesOverlap(other, box))) return;
              drawn.push(box);

              if (query) {
                ctx.beginPath();
                ctx.arc(item.x, item.y, 9 / scale, 0, Math.PI * 2);
                ctx.strokeStyle = colors.teal;
                ctx.lineWidth = 2 / scale;
                ctx.stroke();
              }

              ctx.textAlign = "center";
              ctx.textBaseline = "top";
              ctx.lineJoin = "round";
              ctx.lineWidth = 3 / scale;
              ctx.strokeStyle = colors.white;
              ctx.strokeText(text, item.x, top);
              ctx.fillStyle = colors.ink;
              ctx.fillText(text, item.x, top);
            }}
            onEngineStop={() => {
              if (!shouldFitRef.current) return;
              shouldFitRef.current = false;
              graphRef.current?.zoomToFit(500, 50);
            }}
            onBackgroundClick={() => setSelected(null)}
            onNodeClick={(node) => {
              const id = String((node as { id?: string }).id ?? "");
              const found = nodes.find(
                (candidate) =>
                  nodeLookup(candidate).keyValue === id ||
                  candidate.id === id
              );
              if (found) selectNode(found);
            }}
          />
        </div>

        {isLoading && <p className={graph.loadingOverlay}>Loading graph...</p>}

        {!isLoading && nodes.length === 0 && (
          <div className={graph.emptyOverlay}>
            {total === 0 ? (
              <>
                <p>
                  No graph nodes yet. Upload a file or ask a question to build
                  the graph.
                </p>
                {onOpenAsk && (
                  <button
                    type="button"
                    onClick={onOpenAsk}
                    className={graph.emptyAction}
                  >
                    Go to Ask
                  </button>
                )}
              </>
            ) : (
              <p>No nodes at this date. Move the time scrubber to a later date.</p>
            )}
          </div>
        )}

        {(detailLoading || selected) && (
          <aside className={graph.detailPanel} aria-label="Node details">
            {detailLoading ? (
              <p className={graph.detailLoading}>Loading node details...</p>
            ) : selected ? (
              <>
                <div className={graph.detailHeader}>
                  <div className={graph.detailHeaderText}>
                    <div className={graph.detailTypeRow}>
                      <span
                        className={`${common.tagDot} ${dotClass(selected.node.type)}`}
                        aria-hidden="true"
                      />
                      <span className={graph.detailType}>
                        {selected.node.type}
                      </span>
                    </div>
                    <h2 className={graph.detailTitle}>
                      {nodeDisplayName(selected.node)}
                    </h2>
                  </div>
                  <button
                    type="button"
                    onClick={() => setSelected(null)}
                    className={graph.detailClose}
                  >
                    Close
                  </button>
                </div>

                <div className={graph.detailSection}>
                  <h3 className={graph.detailSectionTitle}>Properties</h3>
                  <dl className={graph.detailList}>
                    {Object.entries(selected.node.properties).map(
                      ([key, value]) => (
                        <div key={key} className={graph.detailRow}>
                          <dt className={graph.detailKey}>{key}</dt>
                          <dd className={graph.detailValue}>
                            {formatPropertyValue(value)}
                          </dd>
                        </div>
                      )
                    )}
                  </dl>
                </div>

                <div className={graph.detailSection}>
                  <h3 className={graph.detailSectionTitle}>
                    Relationships ({selected.relationships.length})
                  </h3>
                  {selected.relationships.length === 0 ? (
                    <p className={graph.detailMuted}>No relationships.</p>
                  ) : (
                    <ul className={graph.detailList}>
                      {selected.relationships
                        .slice(0, 6)
                        .map((row, index) => (
                          <li
                            key={`${describeRelationship(row)}-${index}`}
                            className={graph.detailRelationship}
                          >
                            {describeRelationship(row)}
                          </li>
                        ))}
                      {selected.relationships.length > 6 && (
                        <li className={graph.detailMuted}>
                          And {selected.relationships.length - 6} more.
                        </li>
                      )}
                    </ul>
                  )}
                </div>

                <div className={graph.detailSection}>
                  <h3 className={graph.detailSectionTitle}>
                    Sources ({selected.sources.length})
                  </h3>
                  {selected.sources.length === 0 ? (
                    <p className={graph.detailMuted}>No sources.</p>
                  ) : (
                    <ul className={graph.detailList}>
                      {selected.sources.slice(0, 6).map((source, index) => (
                        <li
                          key={`${source}-${index}`}
                          className={graph.detailSource}
                        >
                          {source}
                        </li>
                      ))}
                      {selected.sources.length > 6 && (
                        <li className={graph.detailMuted}>
                          And {selected.sources.length - 6} more.
                        </li>
                      )}
                    </ul>
                  )}
                </div>

                <div className={graph.detailSection}>
                  <h3 className={graph.detailSectionTitle}>
                    Confidence factors
                  </h3>
                  <ul className={graph.detailList}>
                    {describeBreakdown(
                      selected.confidence_breakdown,
                      "node"
                    ).map((line) => (
                        <li key={line} className={graph.detailMuted}>
                          {line}
                        </li>
                      )
                    )}
                  </ul>
                </div>
              </>
            ) : null}
          </aside>
        )}
      </div>

      <div className={graph.scrubber}>
        <label className={graph.scrubberLabel} htmlFor="graph-date">
          Graph date
        </label>
        <input
          id="graph-date"
          type="range"
          min={0}
          max={365}
          step={1}
          value={daysAgo}
          onChange={(event) => {
            const nextDays = Number(event.target.value);
            const date = new Date();
            date.setUTCDate(date.getUTCDate() - nextDays);
            setAt(date.toISOString().slice(0, 10));
          }}
          className={graph.scrubberInput}
        />
        <div className={graph.scrubberMeta}>
          <span className={graph.scrubberDate}>{formatIsoDate(at)}</span>
          <span>
            {isLoading
              ? "Loading nodes"
              : nodes.length === total
                ? `${nodes.length} nodes`
                : `${nodes.length} of ${total} nodes`}
          </span>
        </div>
      </div>
    </section>
  );
}

export default KnowledgeGraph;
