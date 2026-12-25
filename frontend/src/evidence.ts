/** Turn API citations and confidence data into readable evidence. */

import type { NodeType } from "./tokens";

export const NODE_TYPES: NodeType[] = [
  "Concept",
  "Entity",
  "Decision",
  "Source",
  "Question",
];

export interface RawGraphNode {
  id: string;
  type: string;
  properties: Record<string, unknown>;
}

export interface EvidenceBase {
  key: string;
  rawId: string;
  type: NodeType;
  label: string;
  excerpt: string;
  url: string | null;
  authorHint: string | null;
  dateHint: string | null;
}

export interface EvidenceItem extends EvidenceBase {
  author: string | null;
  date: string | null;
}

export interface EvidenceMaps {
  sources: Map<string, Record<string, unknown>>;
  decisions: Map<string, Record<string, unknown>>;
  concepts: Map<string, Record<string, unknown>>;
}

function stringValue(value: unknown): string | null {
  if (value === undefined || value === null) return null;
  const text = String(value).trim();
  return text || null;
}

const SLACK_USER_ID = /^[UW][A-Z0-9]{6,}$/;
const PLACEHOLDER_URL = /^https?:\/\/(?:www\.)?github\.com\/example(?:\/|$)/i;

/** Placeholder seed URLs do not open a real page, so never link them. */
function usableUrl(value: string | null): string | null {
  if (!value || !/^https?:\/\//i.test(value)) return null;
  if (PLACEHOLDER_URL.test(value)) return null;
  return value;
}

function githubLabel(text: string, link: string): string {
  const target = `${text} ${link}`.toLowerCase();
  if (
    target.includes("/pull/") ||
    target.includes(":pr:") ||
    target.includes("-pr-")
  ) {
    return "GitHub pull request";
  }
  return "GitHub commit";
}

/** A Slack user id is not a person's name. Prefer a resolved name. */
function readableAuthor(value: unknown): string | null {
  const text = stringValue(value);
  if (!text) return null;
  if (SLACK_USER_ID.test(text)) return "Slack user (name not mapped)";
  return text;
}

export function citationTypeLabel(
  sourceId: string,
  url: string | null
): { type: NodeType; label: string } {
  const id = sourceId.toLowerCase();
  const link = (url ?? "").toLowerCase();

  if (id.startsWith("decision:") || id === "decision") {
    return { type: "Decision", label: "Decision" };
  }
  if (id.startsWith("concept:") || id === "concept") {
    return { type: "Concept", label: "Concept" };
  }
  if (id.startsWith("entity:") || id === "entity") {
    return { type: "Entity", label: "Entity" };
  }
  if (id.startsWith("question:") || id === "question") {
    return { type: "Question", label: "Question" };
  }

  const sourcePart = id.startsWith("source:") ? id.slice("source:".length) : id;
  if (sourcePart.includes("slack") || link.includes("slack.com")) {
    return { type: "Source", label: "Slack message" };
  }
  if (
    sourcePart.includes("github") ||
    sourcePart.includes("commit") ||
    sourcePart.includes("pr-") ||
    link.includes("github.com")
  ) {
    return { type: "Source", label: githubLabel(sourcePart, link) };
  }
  if (sourcePart.includes("file") || link.includes("/file/")) {
    return { type: "Source", label: "File" };
  }
  return { type: "Source", label: "Source" };
}

export function toEvidenceBase(citation: unknown, index: number): EvidenceBase {
  if (typeof citation === "string") {
    const typeLabel = citationTypeLabel(citation, null);
    return {
      key: `${citation}-${index}`,
      rawId: citation,
      type: typeLabel.type,
      label: typeLabel.label,
      excerpt: "No excerpt was included with this source.",
      url: null,
      authorHint: null,
      dateHint: null,
    };
  }

  if (citation && typeof citation === "object") {
    const record = citation as Record<string, unknown>;
    const rawId =
      stringValue(record.source_id) ??
      stringValue(record.sourceId) ??
      stringValue(record.source) ??
      stringValue(record.id) ??
      "";
    const rawUrl = stringValue(record.url);
    const url = usableUrl(rawUrl);
    const typeLabel = citationTypeLabel(rawId, rawUrl);
    const excerpt =
      stringValue(record.excerpt) ??
      stringValue(record.snippet) ??
      stringValue(record.text) ??
      stringValue(record.content_preview) ??
      "No excerpt was included with this source.";

    return {
      key: `${rawId}-${index}`,
      rawId,
      type: typeLabel.type,
      label: typeLabel.label,
      excerpt,
      url,
      authorHint:
        readableAuthor(record.author) ??
        readableAuthor(record.author_id) ??
        readableAuthor(record.decided_by),
      dateHint:
        stringValue(record.date) ??
        stringValue(record.timestamp) ??
        stringValue(record.decided_at) ??
        stringValue(record.ingested_at) ??
        stringValue(record.created_at),
    };
  }

  return {
    key: `source-${index}`,
    rawId: "",
    type: "Source",
    label: "Source",
    excerpt: "No excerpt was included with this source.",
    url: null,
    authorHint: null,
    dateHint: null,
  };
}

export function buildEvidenceMaps(
  sourceNodes: RawGraphNode[],
  decisionNodes: RawGraphNode[],
  conceptNodes: RawGraphNode[]
): EvidenceMaps {
  const mapBy = (nodes: RawGraphNode[], key: string) => {
    const map = new Map<string, Record<string, unknown>>();
    for (const node of nodes) {
      const value = stringValue(node.properties?.[key]) ?? stringValue(node.id);
      if (value) map.set(value, node.properties ?? {});
    }
    return map;
  };

  return {
    sources: mapBy(sourceNodes, "external_id"),
    decisions: mapBy(decisionNodes, "uid"),
    concepts: mapBy(conceptNodes, "name"),
  };
}

function sourceTypeLabel(props: Record<string, unknown>): string | null {
  const sourceType = stringValue(props.source_type)?.toLowerCase();
  if (!sourceType) return null;
  if (sourceType === "slack") return "Slack message";
  if (sourceType === "github") {
    const id = stringValue(props.external_id) ?? "";
    const link = stringValue(props.url) ?? "";
    return githubLabel(id, link);
  }
  if (sourceType === "file") return "File";
  return null;
}

export function toEvidenceItem(
  base: EvidenceBase,
  maps?: EvidenceMaps
): EvidenceItem {
  let props: Record<string, unknown> | undefined;
  let type = base.type;
  let label = base.label;
  let url = base.url;

  if (maps) {
    if (base.rawId.startsWith("decision:")) {
      props = maps.decisions.get(base.rawId.slice("decision:".length));
    } else if (base.rawId.startsWith("source:")) {
      props = maps.sources.get(base.rawId.slice("source:".length));
    } else if (base.rawId.startsWith("concept:")) {
      props = maps.concepts.get(base.rawId.slice("concept:".length));
    }

    if (props) {
      if (base.type === "Source") {
        type = "Source";
        label = sourceTypeLabel(props) ?? base.label;
        const propUrl = usableUrl(stringValue(props.url));
        if (!url && propUrl) url = propUrl;
      } else if (base.type === "Decision") {
        type = "Decision";
        label = "Decision";
      } else if (base.type === "Concept") {
        type = "Concept";
        label = "Concept";
      }
    }
  }

  const author =
    readableAuthor(base.authorHint) ??
    readableAuthor(props?.author_id) ??
    readableAuthor(props?.author) ??
    readableAuthor(props?.decided_by) ??
    null;

  const date =
    base.dateHint ??
    stringValue(props?.decided_at) ??
    stringValue(props?.ingested_at) ??
    stringValue(props?.created_at) ??
    stringValue(props?.last_confirmed_at) ??
    stringValue(props?.valid_from) ??
    null;

  return { ...base, type, label, url, author, date };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function numberValue(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function humanizeKey(key: string): string {
  return key.replace(/_/g, " ");
}

export function describeBreakdown(
  breakdown: unknown,
  subject: "answer" | "node" = "answer",
  citedCount?: number
): string[] {
  if (Array.isArray(breakdown)) {
    return breakdown.map((line) => String(line)).filter(Boolean);
  }
  if (!isRecord(breakdown)) return [];

  const lines: string[] = [];
  const known = new Set([
    "source_count",
    "recency_score",
    "contradiction_penalty",
    "verification_bonus",
  ]);

  const sourceCount = numberValue(breakdown.source_count);
  if (sourceCount !== null) {
    const verb = subject === "node" ? "support" : "back";
    const singularVerb = subject === "node" ? "supports" : "backs";
    const cited =
      citedCount !== undefined && citedCount > sourceCount ? citedCount : null;
    lines.push(
      sourceCount === 0
        ? `No sources ${verb} this ${subject}.`
        : cited !== null
          ? sourceCount === 1
            ? `Only 1 of the ${cited} cited sources ${singularVerb} this ${subject}.`
            : `${sourceCount} of the ${cited} cited sources ${verb} this ${subject}.`
          : sourceCount === 1
            ? `1 source ${singularVerb} this ${subject}.`
            : `${sourceCount} sources ${verb} this ${subject}.`
    );
  }

  const recency = numberValue(breakdown.recency_score);
  if (recency !== null) {
    const word = recency >= 0.8 ? "recent" : recency >= 0.5 ? "somewhat old" : "old";
    lines.push(
      `The newest source is ${word} (recency score ${recency.toFixed(2)} of 1).`
    );
  }

  const penalty = numberValue(breakdown.contradiction_penalty);
  if (penalty !== null) {
    lines.push(
      penalty === 0
        ? "No contradictions lowered the score."
        : `Contradictions lowered the score by ${penalty.toFixed(2)}.`
    );
  }

  const bonus = numberValue(breakdown.verification_bonus);
  if (bonus !== null) {
    lines.push(
      bonus === 0
        ? "No verified community document added to the score."
        : `Verified community documents added ${bonus.toFixed(2)} to the score.`
    );
  }

  for (const [key, value] of Object.entries(breakdown)) {
    if (known.has(key)) continue;
    if (value === null || value === undefined) continue;
    lines.push(`${humanizeKey(key)}: ${String(value)}.`);
  }

  return lines;
}

export function confidenceSummary(
  confidence: number,
  breakdown: unknown
): { level: string; sentence: string } {
  const sourceCount = isRecord(breakdown)
    ? numberValue(breakdown.source_count)
    : null;

  if (confidence >= 0.75) {
    return {
      level: "High confidence",
      sentence:
        sourceCount !== null && sourceCount > 0
          ? "The workspace has strong evidence for this answer."
          : "The score is high, but check the sources before you rely on it.",
    };
  }
  if (confidence >= 0.5) {
    return {
      level: "Medium confidence",
      sentence:
        "The workspace has some evidence for this answer. Check the sources before you rely on it.",
    };
  }
  if (confidence > 0) {
    return {
      level: "Low confidence",
      sentence:
        "The workspace has weak evidence for this answer. Check the sources before you use it.",
    };
  }
  return {
    level: "No confidence",
    sentence:
      "The workspace found no evidence for this answer. Try a different question or upload a source.",
  };
}
