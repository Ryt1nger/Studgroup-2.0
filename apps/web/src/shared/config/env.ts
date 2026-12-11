// The browser uses a single same-origin API namespace in every environment.
export function parseApiBase(origin: string): URL {
  const url = new URL("/api/", origin);
  if (
    !["http:", "https:"].includes(url.protocol) ||
    url.username ||
    url.password
  ) {
    throw new Error("Invalid API origin");
  }
  return url;
}

export function getApiBase(): URL {
  return parseApiBase(window.location.origin);
}
