/**
 * App shell: dev-token login box plus three tabs (Query, Graph, Dashboard).
 *
 * The token is pasted once, kept in localStorage (`auth_token`) and handed
 * to each tab as a prop. Every tab sends it as `Authorization: Bearer ...`.
 */

import { useEffect, useState } from "react";
import type { FormEvent } from "react";

import {
  API_BASE_URL,
  apiPost,
  clearStoredToken,
  getStoredToken,
  setStoredToken,
} from "./apiClient";
import { Dashboard } from "./components/Dashboard/Dashboard";
import { KnowledgeGraph } from "./components/KnowledgeGraph/KnowledgeGraph";
import { QueryInterface } from "./components/QueryInterface/QueryInterface";
import { signedInAs } from "./tokenInfo";

type Tab = "query" | "graph" | "dashboard";

const TABS: { id: Tab; label: string }[] = [
  { id: "query", label: "Query" },
  { id: "graph", label: "Graph" },
  { id: "dashboard", label: "Dashboard" },
];

export function App() {
  const [tab, setTab] = useState<Tab>("query");
  const [token, setToken] = useState<string | null>(null);
  const [tokenInput, setTokenInput] = useState("");
  const [authError, setAuthError] = useState<string | null>(null);

  // Read the saved token once on mount.
  useEffect(() => {
    const saved = getStoredToken();
    if (saved) {
      setToken(saved);
      setTokenInput(saved);
    }
  }, []);

  // Handle the Google OAuth redirect: exchange the returned code for a session.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const code = params.get("code");
    if (!code) return;

    let cancelled = false;
    (async () => {
      try {
        const data = await apiPost<{ token: string }>(
          "auth/google",
          { code }
        );
        if (cancelled) return;
        if (data?.token) {
          setStoredToken(data.token);
          setToken(data.token);
          setTokenInput(data.token);
          setAuthError(null);
        } else {
          setAuthError("Sign-in did not return a token. Please try again.");
        }
      } catch (error) {
        if (cancelled) return;
        setAuthError(
          error instanceof Error ? error.message : "Sign-in failed. Please try again."
        );
      } finally {
        // Clean the code from the URL without reloading.
        const url = new URL(window.location.href);
        url.searchParams.delete("code");
        url.searchParams.delete("scope");
        url.searchParams.delete("authuser");
        url.searchParams.delete("prompt");
        window.history.replaceState({}, "", url.toString());
      }
    })();

    return () => {
      cancelled = true;
    };
  }, []);

  const saveToken = (event: FormEvent) => {
    event.preventDefault();
    const trimmed = tokenInput.trim();
    if (!trimmed) {
      clearStoredToken();
      setToken(null);
      return;
    }
    setStoredToken(trimmed);
    setToken(trimmed);
  };

  const signOut = () => {
    clearStoredToken();
    setToken(null);
    setTokenInput("");
  };

  const who = signedInAs(token);

  return (
    <div className="min-h-screen bg-gray-50 text-gray-900">
      <header className="border-b border-gray-200 bg-white">
        <div className="mx-auto flex max-w-6xl flex-col gap-4 p-4">
          <div className="flex flex-wrap items-baseline gap-3">
            <h1 className="text-xl font-semibold">OmniRAG</h1>
            <span className="text-xs text-muted-foreground">
              API: <code className="rounded bg-gray-100 px-1">{API_BASE_URL}</code>
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {token && (
              <span className="text-sm text-success-600">
                Signed in as {who ?? "dev token"}
              </span>
            )}
            {!token && (
            <button
              type="button"
              onClick={() => {
                const clientId = import.meta.env.VITE_GOOGLE_CLIENT_ID;
                if (!clientId) {
                  alert("Google client ID not configured. Set VITE_GOOGLE_CLIENT_ID.");
                  return;
                }
                const redirectUri = `${window.location.origin}/auth/callback`;
                const scope = "openid email profile";
                const url = `https://accounts.google.com/o/oauth2/v2/auth?client_id=${encodeURIComponent(
                  clientId
                )}&redirect_uri=${encodeURIComponent(redirectUri)}&response_type=code&scope=${encodeURIComponent(
                  scope
                )}`;
                window.location.href = url;
              }}
              className="rounded bg-blue-600 px-4 py-2 text-sm text-white hover:bg-blue-700"
            >
              Sign in with Google
            </button>
            )}
          </div>

          {authError && (
            <p className="rounded border-l-4 border-error-600 bg-error-50 p-3 text-sm text-error-600">
              {authError}
            </p>
          )}

          <form onSubmit={saveToken} className="flex flex-wrap items-end gap-2">
            <label className="flex-1 min-w-[260px]">
              <span className="mb-1 block text-xs text-muted-foreground">
                Dev token (from scripts/dev_token.py)
              </span>
              <input
                type="password"
                value={tokenInput}
                onChange={(event) => setTokenInput(event.target.value)}
                placeholder="Paste the JWT here"
                autoComplete="off"
                spellCheck={false}
                className="w-full rounded border border-gray-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary-500"
              />
            </label>
            <button
              type="submit"
              className="rounded bg-primary-600 px-4 py-2 text-sm text-white hover:bg-primary-700"
            >
              Save token
            </button>
            <button
              type="button"
              onClick={signOut}
              className="rounded border border-gray-300 px-4 py-2 text-sm text-gray-700 hover:bg-gray-50"
            >
              Sign out
            </button>
            <span
              className={`pb-2 text-xs ${token ? "text-success-600" : "text-error-600"}`}
            >
              {token ? "Token saved" : "No token"}
            </span>
          </form>

          <nav className="flex gap-1" aria-label="Tabs">
            {TABS.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setTab(item.id)}
                aria-current={tab === item.id ? "page" : undefined}
                className={`rounded-t px-4 py-2 text-sm ${
                  tab === item.id
                    ? "border-b-2 border-primary-600 font-medium text-primary-700"
                    : "text-muted-foreground hover:text-gray-900"
                }`}
              >
                {item.label}
              </button>
            ))}
          </nav>
        </div>
      </header>

      <main className="mx-auto max-w-6xl p-4">
        {!token && (
          <p className="mb-4 rounded border-l-4 border-warning-600 bg-warning-50 p-3 text-sm text-warning-600">
            Paste a dev token above. Protected endpoints answer 401 UNAUTHORIZED
            without it.
          </p>
        )}

        {tab === "query" && <QueryInterface token={token} />}
        {tab === "graph" && <KnowledgeGraph token={token} />}
        {tab === "dashboard" && <Dashboard token={token} />}
      </main>
    </div>
  );
}

export default App;
