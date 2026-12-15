export type Row = Record<string, any>;
export const pages = {
  overview: "Overview",
  transactions: "Transactions",
  usage: "App usage",
  raw: "Data management",
  audit: "Audit logs",
  settings: "Settings",
};
export type Page = keyof typeof pages;

export async function request(
  key: string,
  path: string,
  method = "GET",
  body?: FormData | Row,
) {
  const headers: Record<string, string> = { "X-API-Key": key };
  const form = body instanceof FormData;
  if (body && !form) headers["Content-Type"] = "application/json";
  const res = await fetch("/api/v1/" + path, {
    headers,
    method,
    body: form ? body : JSON.stringify(body),
    cache: "no-store",
  });
  if (!res.ok) {
    const error = await res.json().catch(() => ({}));
    const detail = error.detail;
    throw Error(
      Array.isArray(detail)
        ? detail.map((r) => r.loc.join(".") + " — " + r.msg).join(", ")
        : detail || "Request failed (" + res.status + "). Check the audit log.",
    );
  }
  return res.json();
}
