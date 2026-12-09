/**
 * API client for the OmniRAG backend envelope endpoints.
 *
 * Base URL from VITE_API_URL (default http://localhost:3001/api/v1).
 * Token from localStorage (key: auth_token).
 *
 * All requests use JSON content-type and carry the bearer token.
 * Responses are expected to follow the standard envelope:
 *   { status: "success" | "error", data: T, error?: string }
 */

export const API_BASE_URL =
  (typeof window !== "undefined"
    ? import.meta.env.VITE_API_URL
    : "http://localhost:3001/api/v1") || "http://localhost:3001/api/v1";

export const getAuthToken = (): string | null => {
  try {
    if (typeof window === "undefined") return null;
    return localStorage.getItem("auth_token") || null;
  } catch {
    return null;
  }
};

export const setAuthToken = (token: string): void => {
  try {
    if (typeof window === "undefined") return;
    localStorage.setItem("auth_token", token);
  } catch {
    // silent
  }
};

export const removeAuthToken = (): void => {
  try {
    if (typeof window === "undefined") return;
    localStorage.removeItem("auth_token");
  } catch {
    // silent
  }
};

export interface ApiResponse<T> {
  status: "success" | "error";
  data?: T;
  error?: string;
}

export interface ApiError {
  message: string;
  code?: string;
  status?: number;
}

/** Generic fetch wrapper that handles auth and envelope parsing */
export async function fetchApi<T>(
  endpoint: string,
  options: RequestInit = {}
): Promise<ApiResponse<T>> {
  const url = new URL(endpoint, API_BASE_URL).toString();
  const headers = new Headers(options.headers);
  const token = getAuthToken();

  // Set content type and authorization if token available
  headers.set("Content-Type", "application/json");
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const response = await fetch(url, {
    ...options,
    headers,
    credentials: "include", // allow cookies for sessions
  });

  const text = await response.text();

  let data: any;
  try {
    data = JSON.parse(text);
  } catch {
    data = { status: "error", error: "Invalid JSON response" };
  }

  if (!response.ok) {
    return {
      status: "error",
      error: data.error || `${response.status} ${response.statusText}`,
    };
  }

  return { status: "success", data };
}

/** GET request with automatic envelope parsing */
export async function getApi<T>(endpoint: string): Promise<ApiResponse<T>> {
  return fetchApi<T>(endpoint, { method: "GET" });
}

/** POST request with automatic envelope parsing */
export async function postApi<T>(endpoint: string, body: unknown): Promise<ApiResponse<T>> {
  return fetchApi<T>(endpoint, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

/** PUT request with automatic envelope parsing */
export async function putApi<T>(endpoint: string, body: unknown): Promise<ApiResponse<T>> {
  return fetchApi<T>(endpoint, {
    method: "PUT",
    body: JSON.stringify(body),
  });
}

/** DELETE request with automatic envelope parsing */
export async function deleteApi<T>(endpoint: string): Promise<ApiResponse<T>> {
  return fetchApi<T>(endpoint, { method: "DELETE" });
}