/** Shared date and label helpers. Dates from the API can have nanoseconds. */

function normalizeTimestamp(value: string): string {
  return value.replace(/(\.\d{3})\d+/, "$1");
}

export function parseDate(value: string | null | undefined): Date | null {
  if (!value) return null;
  const date = new Date(normalizeTimestamp(value));
  return Number.isNaN(date.getTime()) ? null : date;
}

export function formatShortDate(value: string | null | undefined): string {
  const date = parseDate(value);
  if (!date) return "Date not stated";
  return date.toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
}

export function formatDateTime(value: string | null | undefined): string {
  const date = parseDate(value);
  if (!date) return "Date not stated";
  const day = date.toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
  const time = date.toLocaleTimeString("en-GB", {
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "UTC",
  });
  return `${day}, ${time} UTC`;
}

export function formatIsoDate(value: string): string {
  const date = parseDate(`${value}T00:00:00Z`);
  if (!date) return value;
  return date.toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
}

export const GRAPH_RANGE_DAYS = 365;

/** Shift an ISO date (YYYY-MM-DD) by whole UTC days. */
export function shiftIsoDate(anchorIso: string, daysAgo: number): string {
  const date = parseDate(`${anchorIso}T00:00:00Z`);
  if (!date) return anchorIso;
  date.setUTCDate(date.getUTCDate() - daysAgo);
  return date.toISOString().slice(0, 10);
}

/** Whole UTC days from earlierIso to laterIso. */
export function utcDaysBetween(earlierIso: string, laterIso: string): number {
  const earlier = parseDate(`${earlierIso}T00:00:00Z`);
  const later = parseDate(`${laterIso}T00:00:00Z`);
  if (!earlier || !later) return 0;
  return Math.round((later.getTime() - earlier.getTime()) / 86400000);
}

/** Slider value: 0 is the oldest date and GRAPH_RANGE_DAYS is the anchor date. */
export function graphSliderValue(anchorIso: string, atIso: string): number {
  const daysAgo = utcDaysBetween(atIso, anchorIso);
  return Math.max(
    0,
    Math.min(GRAPH_RANGE_DAYS, GRAPH_RANGE_DAYS - daysAgo)
  );
}

/** Date for a slider value, with dates increasing left to right. */
export function graphDateForSlider(
  anchorIso: string,
  value: number
): string {
  const clamped = Math.max(
    0,
    Math.min(GRAPH_RANGE_DAYS, Math.round(value))
  );
  return shiftIsoDate(anchorIso, GRAPH_RANGE_DAYS - clamped);
}

export function humanize(value: string): string {
  if (!value) return "";
  const text = value.replace(/_/g, " ").trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
}
