// Vite exposes these settings to everyone; no credentials are accepted.
export function parseApiBase(value: string | undefined, origin: string): URL {
  const url = new URL(value || "/api/", origin);
  if (
    !["http:", "https:"].includes(url.protocol) ||
    url.username ||
    url.password ||
    url.search ||
    url.hash
  ) {
    throw new Error("Invalid API base URL");
  }
  if (new URL(origin).protocol === "https:" && url.protocol !== "https:") {
    throw new Error("Insecure API base URL");
  }
  if (!url.pathname.endsWith("/")) url.pathname += "/";
  return url;
}

export function getApiBase(): URL {
  return parseApiBase(
    import.meta.env.VITE_API_BASE_URL,
    window.location.origin,
  );
}
