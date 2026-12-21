/**
 * App shell: left navigation on desktop, top navigation on phone, and a top
 * bar with the signed-in user and Sign out.
 */

import { useEffect, useState } from "react";

import {
  apiPost,
  clearStoredRefreshToken,
  clearStoredToken,
  formatApiError,
  getStoredRefreshToken,
  getStoredToken,
  setStoredRefreshToken,
  setStoredToken,
} from "./apiClient";
import { KnowledgeGraph } from "./components/KnowledgeGraph/KnowledgeGraph";
import { QueryInterface } from "./components/QueryInterface/QueryInterface";
import { Documents, TeamHealth } from "./components/Dashboard/Dashboard";
import { Review } from "./components/Review/Review";
import { shell } from "./tokens";
import { signedInAs } from "./tokenInfo";

type Page = "ask" | "graph" | "team-health" | "documents" | "review";

const PAGES: { id: Page; label: string; topbarLabel: string }[] = [
  { id: "ask", label: "Ask", topbarLabel: "Ask workspace" },
  { id: "graph", label: "Graph", topbarLabel: "Graph" },
  { id: "team-health", label: "Team health", topbarLabel: "Team health" },
  { id: "documents", label: "Documents", topbarLabel: "Documents" },
  { id: "review", label: "Review", topbarLabel: "Entity review" },
];

export function App() {
  const [page, setPage] = useState<Page>("ask");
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
        const data = await apiPost<{ token: string; refresh_token?: string }>("auth/google", { code });
        if (cancelled) return;
        if (data?.token) {
          setStoredToken(data.token);
          if (data.refresh_token) setStoredRefreshToken(data.refresh_token);
          setToken(data.token);
          setAuthError(null);
          // Leave /auth/callback?iss=... behind after a successful sign-in.
          window.history.replaceState({}, "", "/");
        } else {
          setAuthError("Sign-in did not return a token. Try again.");
        }
      } catch (error) {
        if (cancelled) return;
        setAuthError(formatApiError(error));
      } finally {
        // Clean any OAuth params from the URL without reloading.
        if (window.location.pathname === "/auth/callback") {
          window.history.replaceState({}, "", "/");
        } else {
          const url = new URL(window.location.href);
          url.searchParams.delete("code");
          url.searchParams.delete("scope");
          url.searchParams.delete("authuser");
          url.searchParams.delete("prompt");
          url.searchParams.delete("iss");
          window.history.replaceState({}, "", url.toString());
        }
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
    const rt = getStoredRefreshToken();
    if (rt) {
      apiPost("auth/logout", { refresh_token: rt }).catch(() => {});
    }
    clearStoredToken();
    clearStoredRefreshToken();
    setToken(null);
    setAuthError(null);
  };

  const who = signedInAs(token);
  const current = PAGES.find((item) => item.id === page) ?? PAGES[0];

  if (!token) {
    return (
      <div className={shell.signedOutPage}>
        <section className={shell.signedOutPanel}>
          <p className={shell.signedOutBrand}>OmniRAG</p>
          <h1 className={shell.signedOutTitle}>Sign in to OmniRAG</h1>
          <p className={shell.signedOutText}>
            Sign in with Google to ask questions, browse the graph and review
            documents.
          </p>
          {authError && (
            <p role="alert" className={shell.signedOutError}>
              {authError}
            </p>
          )}
          <div className={shell.signedOutAction}>
            <button type="button" onClick={signIn} className={shell.signOutButton}>
              Sign in with Google
            </button>
          </div>
        </section>
      </div>
    );
  }

  return (
    <div className={shell.page}>
      <div className={shell.frame}>
        <aside className={shell.sidebar}>
          <p className={shell.brand}>OmniRAG</p>
          <nav className={shell.sidebarNav} aria-label="Main">
            {PAGES.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setPage(item.id)}
                aria-current={page === item.id ? "page" : undefined}
                className={`${shell.navItem} ${
                  page === item.id ? shell.navItemActive : shell.navItemIdle
                }`}
              >
                {item.label}
              </button>
            ))}
          </nav>
        </aside>

        <div className={shell.main}>
          <header className={shell.topbar}>
            <div className={shell.topbarLeft}>
              <span className={shell.mobileBrand}>OmniRAG</span>
              <span className={shell.topbarPage}>{current.topbarLabel}</span>
            </div>
            <div className={shell.topbarRight}>
              <span className={shell.user} title={who ? `Signed in as ${who}` : undefined}>
                <span className={shell.userPrefix}>Signed in as </span>
                {who ?? "your Google account"}
              </span>
              <button type="button" onClick={signOut} className={shell.signOutButton}>
                Sign out
              </button>
            </div>
          </header>

          <nav className={shell.mobileNav} aria-label="Main">
            {PAGES.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setPage(item.id)}
                aria-current={page === item.id ? "page" : undefined}
                className={`${shell.mobileNavItem} ${
                  page === item.id
                    ? shell.mobileNavItemActive
                    : shell.mobileNavItemIdle
                }`}
              >
                {item.label}
              </button>
            ))}
          </nav>

          <main
            className={
              page === "graph" ? shell.contentFill : shell.contentScroll
            }
          >
            {page === "ask" && <QueryInterface token={token} />}
            {page === "graph" && (
              <KnowledgeGraph token={token} onOpenAsk={() => setPage("ask")} />
            )}
            {page === "team-health" && (
              <TeamHealth token={token} onOpenAsk={() => setPage("ask")} />
            )}
            {page === "documents" && (
              <Documents token={token} onOpenAsk={() => setPage("ask")} />
            )}
            {page === "review" && <Review token={token} />}
          </main>
        </div>
      </div>
    </div>
  );
}

export default App;
