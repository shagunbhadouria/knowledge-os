/**
 * Entity review screen (A4).
 *
 * GET /entities/review lists pending candidate pairs. Merge and Reject call
 * POST /entities/review/{pair_key}/merge and /reject. Merges are reversible:
 * GET /entities/merges lists recent merges and each row has an Undo button
 * that calls POST /entities/merges/{merge_id}/undo.
 */

import { useCallback, useEffect, useRef, useState } from "react";

import { apiGet, apiPost, formatApiError } from "../../apiClient";
import { formatDateTime } from "../../format";
import { review } from "../../tokens";

export interface ReviewItem {
  pair_key: string;
  incoming_name: string;
  candidate_canonical_name: string;
  confidence: number;
  lexical: number;
  semantic: number | null;
  graph: number;
  deciding_stage: string;
  status: string;
  created_at: string;
  resolved_at: string | null;
  resolution_note: string | null;
  merge_id: string | null;
}

export interface ReviewQueueResponse {
  items: ReviewItem[];
}

export interface MergeEvent {
  merge_id: string;
  kept_canonical_name: string;
  merged_canonical_name: string;
  merge_confidence: number;
  resolution_stage: string;
  merged_at: string;
  undone_at: string | null;
}

export interface MergeListResponse {
  merges: MergeEvent[];
}

interface ReviewProps {
  token: string | null;
}

function percent(value: number): string {
  return `${Math.round(value * 100)}%`;
}

export function Review({ token }: ReviewProps) {
  const [items, setItems] = useState<ReviewItem[]>([]);
  const [merges, setMerges] = useState<MergeEvent[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const requestRef = useRef(0);

  const loadAll = useCallback(() => {
    if (!token) {
      setError("Sign in first. Review needs an account.");
      return;
    }
    const requestId = ++requestRef.current;
    setIsLoading(true);
    setError(null);

    Promise.all([
      apiGet<ReviewQueueResponse>("entities/review", { token }),
      apiGet<MergeListResponse>("entities/merges", { token }),
    ])
      .then(([queue, mergeList]) => {
        if (requestId !== requestRef.current) return;
        setItems(queue.items ?? []);
        setMerges(mergeList.merges ?? []);
      })
      .catch((err) => {
        if (requestId === requestRef.current) {
          setError(`Could not load the review queue. ${formatApiError(err)}`);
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

  const act = async (
    key: string,
    path: string,
    successMessage: string
  ): Promise<void> => {
    setBusyKey(key);
    setError(null);
    setNotice(null);
    try {
      await apiPost<unknown>(path, {}, { token });
      setNotice(successMessage);
      loadAll();
    } catch (err) {
      setError(`The action failed. ${formatApiError(err)}`);
    } finally {
      setBusyKey(null);
    }
  };

  const merge = (item: ReviewItem) =>
    act(
      item.pair_key,
      `entities/review/${encodeURIComponent(item.pair_key)}/merge`,
      `Merged ${item.incoming_name} into ${item.candidate_canonical_name}. You can undo this merge below.`
    );

  const reject = (item: ReviewItem) =>
    act(
      item.pair_key,
      `entities/review/${encodeURIComponent(item.pair_key)}/reject`,
      `Rejected ${item.incoming_name} and ${item.candidate_canonical_name}.`
    );

  const undo = (mergeEvent: MergeEvent) =>
    act(
      mergeEvent.merge_id,
      `entities/merges/${encodeURIComponent(mergeEvent.merge_id)}/undo`,
      `Undid the merge of ${mergeEvent.merged_canonical_name} into ${mergeEvent.kept_canonical_name}.`
    );

  return (
    <section className={review.page}>
      <div className={review.header}>
        <div>
          <h1 className={review.title}>Review</h1>
          <p className={review.intro}>
            Candidate person pairs that scored between review and auto-merge.
            Merge the pair if it is one person, or reject it if it is two people.
          </p>
        </div>
        <button
          type="button"
          onClick={loadAll}
          disabled={isLoading}
          className={review.refreshButton}
        >
          {isLoading ? "Refreshing..." : "Refresh"}
        </button>
      </div>

      {error && (
        <p role="alert" className={review.error}>
          {error}
        </p>
      )}
      {notice && (
        <p role="status" className={review.notice}>
          {notice}
        </p>
      )}

      <div className="mt-8 space-y-10">
        <section className={review.section} aria-labelledby="pending-review">
          <div className={review.sectionHeader}>
            <h2 id="pending-review" className={review.sectionTitle}>
              Pending review
            </h2>
            <span className={review.sectionCount}>
              {isLoading && items.length === 0 ? "Loading" : items.length}
            </span>
          </div>

          {items.length > 0 ? (
            <ul className={review.list}>
              {items.map((item) => (
                <li key={item.pair_key} className={review.row}>
                  <div className={review.rowText}>
                    <p className={review.pairName}>
                      {item.incoming_name} {" -> "} {item.candidate_canonical_name}
                    </p>
                    <p className={review.pairMeta}>
                      Confidence {percent(item.confidence)} (lexical{" "}
                      {percent(item.lexical)}, semantic{" "}
                      {item.semantic === null ? "n/a" : percent(item.semantic)},
                      graph {percent(item.graph)}) · {formatDateTime(item.created_at)}
                    </p>
                  </div>
                  <div className={review.actions}>
                    <button
                      type="button"
                      onClick={() => merge(item)}
                      disabled={busyKey !== null}
                      className={review.mergeButton}
                    >
                      {busyKey === item.pair_key ? "Working..." : "Merge"}
                    </button>
                    <button
                      type="button"
                      onClick={() => reject(item)}
                      disabled={busyKey !== null}
                      className={review.rejectButton}
                    >
                      Reject
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <div className={review.placeholder}>
              {isLoading
                ? "Loading the review queue..."
                : "No pending pairs. New candidates appear here when a match lands in the review band."}
            </div>
          )}
        </section>

        <section className={review.section} aria-labelledby="recent-merges">
          <div className={review.sectionHeader}>
            <h2 id="recent-merges" className={review.sectionTitle}>
              Recent merges
            </h2>
            <span className={review.sectionCount}>{merges.length}</span>
          </div>

          {merges.length > 0 ? (
            <ul className={review.list}>
              {merges.map((mergeEvent) => (
                <li key={mergeEvent.merge_id} className={review.row}>
                  <div className={review.rowText}>
                    <p className={review.pairName}>
                      {mergeEvent.merged_canonical_name} {" -> "}{" "}
                      {mergeEvent.kept_canonical_name}
                    </p>
                    <p className={review.pairMeta}>
                      Confidence {percent(mergeEvent.merge_confidence)} · merged{" "}
                      {formatDateTime(mergeEvent.merged_at)}
                      {mergeEvent.undone_at
                        ? ` · undone ${formatDateTime(mergeEvent.undone_at)}`
                        : ""}
                    </p>
                  </div>
                  <div className={review.actions}>
                    <button
                      type="button"
                      onClick={() => undo(mergeEvent)}
                      disabled={busyKey !== null || mergeEvent.undone_at !== null}
                      className={review.undoButton}
                    >
                      {mergeEvent.undone_at !== null
                        ? "Undone"
                        : busyKey === mergeEvent.merge_id
                          ? "Working..."
                          : "Undo"}
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <div className={review.placeholder}>
              {isLoading ? "Loading merges..." : "No merges recorded yet."}
            </div>
          )}
        </section>
      </div>
    </section>
  );
}
