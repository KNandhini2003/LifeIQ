export interface TransactionItem {
  id: string;
  amount: string;
  txn_type: "DEBIT" | "CREDIT";
  merchant_clean: string;
  category: string;
  payment_channel: string;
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
  category_breakdown: { category: string; total: string }[];
  top_apps: { app_label: string; app_category: string; total_seconds: number }[];
}

const API_BASE = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000";

export async function fetchSummary(): Promise<AnalyticsSummary> {
  const res = await fetch(`${API_BASE}/api/v1/analytics/summary`);
  if (!res.ok) throw new Error("Failed to fetch analytics summary");
  return res.json();
}

export async function fetchTransactions(limit = 30): Promise<TransactionItem[]> {
  const res = await fetch(`${API_BASE}/api/v1/transactions?limit=${limit}`);
  if (!res.ok) throw new Error("Failed to fetch transactions");
  return res.json();
}

export async function uploadCsvStatement(file: File): Promise<{ transactions_created: number; transactions_merged: number }> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(`${API_BASE}/api/v1/ingest/csv`, { method: "POST", body: form });
  if (!res.ok) throw new Error("CSV upload failed");
  return res.json();
}
