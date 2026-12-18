/**
 * App shell: Google sign-in plus three tabs (Query, Graph, Dashboard).
 *
 * The bearer token is kept in localStorage (`auth_token`) after the Google
 * OAuth redirect exchanges the code. Every tab sends it as
 * `Authorization: Bearer ...`.
 */

import { useEffect, useState } from "react";

import {
  API_BASE_URL,
  apiPost,
  clearStoredToken,
  formatApiError,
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
  const [authError, setAuthError] = useState<string | null>(null);

  // Read the saved token once on mount.
  useEffect(() => {
    const saved = getStoredToken();
    if (saved) setToken(saved);
  }, []);

  // Handle the Google OAuth redirect: exchange the returned code for a session.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const code = params.get("code");
    if (!code) return;

    let cancelled = false;
    (async () => {
      try {
        const data = await apiPost<{ token: string }>("auth/google", { code });
        if (cancelled) return;
        if (data?.token) {
          setStoredToken(data.token);
          setToken(data.token);
          setAuthError(null);
        } else {
          setAuthError("Sign-in did not return a token. Try again.");
        }
      } catch (error) {
        if (cancelled) return;
        setAuthError(`Sign-in failed. ${formatApiError(error)}`);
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

  const signIn = () => {
    const clientId = import.meta.env.VITE_GOOGLE_CLIENT_ID;
    if (!clientId) {
      setAuthError(
        "Google sign-in is not configured. Set VITE_GOOGLE_CLIENT_ID, then try again."
      );
      return;
    }
    setAuthError(null);
    const redirectUri = `${window.location.origin}/auth/callback`;
    const scope = "openid email profile";
    const url = `https://accounts.google.com/o/oauth2/v2/auth?client_id=${encodeURIComponent(
      clientId
    )}&redirect_uri=${encodeURIComponent(
      redirectUri
    )}&response_type=code&scope=${encodeURIComponent(scope)}`;
    window.location.href = url;
  };

  const signOut = () => {
    clearStoredToken();
    setToken(null);
    setAuthError(null);
  };

  const who = signedInAs(token);

  return (
    <div className="min-h-screen bg-gray-50 text-gray-900">
      <header className="border-b border-gray-200 bg-white">
        <div className="mx-auto flex max-w-6xl flex-col gap-4 p-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-baseline gap-3">
              <h1 className="text-xl font-semibold">OmniRAG</h1>
              <span className="text-xs text-muted-foreground">
                API:{" "}
                <code className="rounded bg-gray-100 px-1">{API_BASE_URL}</code>
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-3">
              {token ? (
                <>
                  <span className="text-sm text-success-600">
                    Signed in as {who ?? "your Google account"}
                  </span>
                  <button
                    type="button"
                    onClick={signOut}
                    className="rounded border border-gray-300 px-4 py-2 text-sm text-gray-700 hover:bg-gray-50 focus:outline-none focus:ring-2 focus:ring-primary-500"
                  >
                    Sign out
                  </button>
                </>
              ) : (
                <button
                  type="button"
                  onClick={signIn}
                  className="rounded bg-blue-600 px-4 py-2 text-sm text-white hover:bg-blue-700 focus:outline-none focus:ring-2 focus:ring-primary-500"
                >
                  Sign in with Google
                </button>
              )}
            </div>
          </div>

          {authError && (
            <p
              role="alert"
              className="rounded border-l-4 border-error-600 bg-error-50 p-3 text-sm text-error-600"
            >
              {authError}
            </p>
          )}

          <nav className="flex gap-1" aria-label="Tabs">
            {TABS.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setTab(item.id)}
                aria-current={tab === item.id ? "page" : undefined}
                className={`rounded-t px-4 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary-500 ${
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
        {!token ? (
          <section className="card p-6 text-sm">
            <h2 className="text-base font-medium">Sign in to continue</h2>
            <p className="mt-1 text-muted-foreground">
              Sign in with Google to ask questions, browse the graph and
              approve documents.
            </p>
          </section>
        ) : (
          <>
            {tab === "query" && <QueryInterface token={token} />}
            {tab === "graph" && <KnowledgeGraph token={token} />}
            {tab === "dashboard" && <Dashboard token={token} />}
          </>
        )}
      </main>
    </div>
  );
}

export default App;
