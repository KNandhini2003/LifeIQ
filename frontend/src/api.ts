export interface TransactionItem {
  id: string;
  amount: string;
  txn_type: "DEBIT" | "CREDIT";
  merchant_clean: string;
  category: string;
  payment_channel: string;
  upi_app: string | null;
  bank_name: string | null;
  platform: string | null;
  order_status: string | null;
  sources: string[];
  txn_time: string;
  is_reconciled: boolean;
}

export interface AnalyticsSummary {
  total_debit: string;
  total_credit: string;
  transaction_count: number;
  total_screen_time_seconds: number;
  active_emi_count: number;
  active_emi_monthly_total: string;
  category_breakdown: { category: string; total: string }[];
  top_apps: { app_label: string; app_category: string; total_seconds: number }[];
}

export interface SubscriptionItem {
  id: string;
  title: string;
  amount: string;
  billing_cycle: string;
  next_due_date: string | null;
  payment_source: string | null;
  status: string;
}

export interface InventoryItem {
  id: string;
  item_name: string;
  purchase_date: string;
  warranty_expiry: string | null;
}

export interface IntegrationsStatus {
  sms_events_count: number;
  notification_events_count: number;
  csv_rows_count: number;
  usage_logs_count: number;
  unparsed_events_count: number;
  last_device_sync_at: string | null;
  configured_secret_keys: string[];
  connected_gmail_emails: string[];
}

export interface ReparseResult {
  checked: number;
  parsed: number;
  transactions_created: number;
  transactions_merged: number;
  still_unparsed: number;
}

export interface SecretStatus {
  secret_key: string;
  hint: string;
  is_configured: boolean;
  updated_at: string;
}

export interface AiResponse {
  answer: string;
  highlights: string[];
}

export interface AiChatHistoryItem {
  id: string;
  role: "user" | "ai";
  message_text: string;
  highlights_json: string[];
  created_at: string;
}

export interface GmailAccount {
  email: string;
  secret_key: string;
  hint: string;
}

export interface GmailSyncResult {
  accounts_synced: number;
  raw_logged: number;
  transactions_created: number;
  transactions_merged: number;
  errors: string[];
}

export interface UploadedDocument {
  id: string;
  source_type: string;
  original_filename: string;
  stored_path: string;
  page_count: number;
  uploaded_at: string;
}

export interface PdfUploadResult {
  document_id: string;
  stored_path: string;
  page_count: number;
  raw_logged: number;
  skipped_duplicates: number;
  transactions_created: number;
  transactions_merged: number;
  unparsed_blocks: number;
}

export const API_BASE =
  import.meta.env.VITE_API_BASE_URL ||
  `${window.location.protocol}//${window.location.hostname}:8000`;

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, init);
  if (!res.ok) {
    const text = await res.text();
    throw new Error(text || `HTTP ${res.status}`);
  }
  return res.json();
}

export const fetchSummary = () => requestJson<AnalyticsSummary>("/api/v1/analytics/summary");
export const fetchTransactions = (limit = 50) =>
  requestJson<TransactionItem[]>(`/api/v1/transactions?limit=${limit}`);
export const fetchSubscriptions = () => requestJson<SubscriptionItem[]>("/api/v1/subscriptions");
export const fetchInventory = () => requestJson<InventoryItem[]>("/api/v1/inventory");
export const fetchIntegrationsStatus = () =>
  requestJson<IntegrationsStatus>("/api/v1/integrations/status");

export const addSubscription = (payload: {
  title: string;
  amount: number;
  billing_cycle: string;
  next_due_date?: string;
  payment_source?: string;
}) =>
  requestJson<SubscriptionItem>("/api/v1/subscriptions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });

export const addInventoryItem = (payload: {
  item_name: string;
  purchase_date: string;
  warranty_expiry?: string;
}) =>
  requestJson<InventoryItem>("/api/v1/inventory", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });

export const askAssistant = (question: string) =>
  requestJson<AiResponse>("/api/v1/ai/ask", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question }),
  });

export const fetchAiHistory = () => requestJson<AiChatHistoryItem[]>("/api/v1/ai/history");

export const clearAiHistory = () =>
  requestJson<{ cleared: boolean }>("/api/v1/ai/history", { method: "DELETE" });

export const seedDemoData = () =>
  requestJson<{ status: string }>("/api/v1/demo/seed", { method: "POST" });

export const reparseRawLogs = () =>
  requestJson<ReparseResult>("/api/v1/ingest/reparse", { method: "POST" });

export async function uploadCsvStatement(
  file: File
): Promise<{ transactions_created: number; transactions_merged: number }> {
  const form = new FormData();
  form.append("file", file);
  return requestJson("/api/v1/ingest/csv", { method: "POST", body: form });
}

export async function uploadStatementPdf(
  file: File,
  sourceType: "GPAY_PDF" | "BANK_PDF" = "GPAY_PDF",
  password?: string
): Promise<PdfUploadResult> {
  const form = new FormData();
  form.append("file", file);
  form.append("source_type", sourceType);
  if (password?.trim()) {
    form.append("password", password.trim());
  }
  return requestJson("/api/v1/ingest/pdf", { method: "POST", body: form });
}

export const fetchDocuments = () => requestJson<UploadedDocument[]>("/api/v1/documents");

export const fetchSecrets = (apiKey: string) =>
  requestJson<SecretStatus[]>("/api/v1/settings/secrets", {
    headers: { "X-API-Key": apiKey },
  });

export const saveSecret = (apiKey: string, secretKey: string, value: string) =>
  requestJson<SecretStatus>(`/api/v1/settings/secrets/${encodeURIComponent(secretKey)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json", "X-API-Key": apiKey },
    body: JSON.stringify({ value }),
  });

export const deleteSecret = (apiKey: string, secretKey: string) =>
  requestJson<{ deleted: boolean }>(`/api/v1/settings/secrets/${encodeURIComponent(secretKey)}`, {
    method: "DELETE",
    headers: { "X-API-Key": apiKey },
  });

export const fetchGoogleAuthUrl = (apiKey: string) =>
  requestJson<{ auth_url: string; redirect_uri: string }>("/api/v1/oauth/google/url", {
    headers: { "X-API-Key": apiKey },
  });

export const fetchGmailAccounts = (apiKey: string) =>
  requestJson<GmailAccount[]>("/api/v1/gmail/accounts", {
    headers: { "X-API-Key": apiKey },
  });

export const syncGmailAccounts = (apiKey: string, fullHistory = false) =>
  requestJson<GmailSyncResult>(
    `/api/v1/gmail/sync?full_history=${fullHistory}&max_per_account=${fullHistory ? 200 : 50}`,
    {
      method: "POST",
      headers: { "X-API-Key": apiKey },
    }
  );
