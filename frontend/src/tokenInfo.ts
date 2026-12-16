/**
 * Reads the display name out of a JWT so the header can say who is signed in.
 *
 * Display only: the server still verifies every token. Returns null for
 * anything that is not a decodable token.
 */

export function signedInAs(token: string | null): string | null {
  if (!token) return null;
  const part = token.split(".")[1];
  if (!part) return null;
  try {
    const base64 = part.replace(/-/g, "+").replace(/_/g, "/");
    const claims: unknown = JSON.parse(atob(base64));
    if (typeof claims !== "object" || claims === null) return null;
    const { email, name } = claims as { email?: unknown; name?: unknown };
    if (typeof email === "string" && email) return email;
    if (typeof name === "string" && name) return name;
    return null;
  } catch {
    return null;
  }
}
