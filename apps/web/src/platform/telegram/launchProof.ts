// Only the current launch fragment is eligible. No query strings, cached
// payloads or unsigned user objects. The API still verifies signed initData.
export function currentLaunchProof(hash: string): string | undefined {
  const values = new URLSearchParams(hash.replace(/^#/, "")).getAll(
    "tgWebAppData",
  );
  if (values.length !== 1) return;
  const raw = values[0];
  if (!raw || raw.length > 16384) return;
  const fields = new URLSearchParams(raw);
  if (
    !["user", "hash", "auth_date"].every(
      (key) => fields.getAll(key).length === 1 && fields.get(key),
    )
  )
    return;
  return raw;
}
