import { ChangeEvent, useEffect, useState } from "react";
import { AnalyticsSummary, fetchSummary, fetchTransactions, TransactionItem, uploadCsvStatement } from "./api";

function formatDuration(seconds: number): string {
  const hrs = Math.floor(seconds / 3600);
  const mins = Math.floor((seconds % 3600) / 60);
  return hrs > 0 ? `${hrs}h ${mins}m` : `${mins}m`;
}

export default function App() {
  const [summary, setSummary] = useState<AnalyticsSummary | null>(null);
  const [transactions, setTransactions] = useState<TransactionItem[]>([]);
  const [statusMsg, setStatusMsg] = useState<string>("");

  const loadDashboard = async () => {
    try {
      const [sumData, txnData] = await Promise.all([fetchSummary(), fetchTransactions()]);
      setSummary(sumData);
      setTransactions(txnData);
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "Backend unreachable");
    }
  };

  useEffect(() => {
    void loadDashboard();
  }, []);

  const handleCsvUpload = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      const res = await uploadCsvStatement(file);
      setStatusMsg(`Imported CSV: ${res.transactions_created} new, ${res.transactions_merged} merged.`);
      await loadDashboard();
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "Upload failed");
    }
  };

  const maxCategory = Math.max(
    1,
    ...(summary?.category_breakdown.map((c) => Number(c.total)) ?? [1])
  );
  const maxAppSeconds = Math.max(
    1,
    ...(summary?.top_apps.map((a) => a.total_seconds) ?? [1])
  );

  return (
    <div className="container">
      <header className="header">
        <div>
          <h1 style={{ margin: 0 }}>LifeIQ</h1>
          <span style={{ color: "var(--muted)", fontSize: "0.9rem" }}>
            Personal Life, Finance & Screen-Time Intelligence
          </span>
        </div>
        <label className="btn">
          Upload Historical CSV
          <input type="file" accept=".csv" onChange={handleCsvUpload} hidden />
        </label>
      </header>

      {statusMsg && (
        <div className="card" style={{ marginBottom: 16, borderColor: "var(--accent)" }}>
          {statusMsg}
        </div>
      )}

      <section className="kpi-grid">
        <div className="card">
          <div className="kpi-label">Total Spend (Debit)</div>
          <div className="kpi-value">₹{Number(summary?.total_debit ?? 0).toLocaleString("en-IN")}</div>
        </div>
        <div className="card">
          <div className="kpi-label">Total Credits</div>
          <div className="kpi-value">₹{Number(summary?.total_credit ?? 0).toLocaleString("en-IN")}</div>
        </div>
        <div className="card">
          <div className="kpi-label">Consolidated Transactions</div>
          <div className="kpi-value">{summary?.transaction_count ?? 0}</div>
        </div>
        <div className="card">
          <div className="kpi-label">Tracked Screen Time</div>
          <div className="kpi-value">{formatDuration(summary?.total_screen_time_seconds ?? 0)}</div>
        </div>
      </section>

      <section className="two-col">
        <div className="card">
          <h3 style={{ marginTop: 0 }}>Spending by Category</h3>
          {summary?.category_breakdown.length ? (
            summary.category_breakdown.map((item) => (
              <div className="bar-row" key={item.category}>
                <div style={{ display: "flex", justifyContent: "space-between" }}>
                  <span>{item.category}</span>
                  <strong>₹{Number(item.total).toLocaleString("en-IN")}</strong>
                </div>
                <div className="bar-track">
                  <div
                    className="bar-fill"
                    style={{ width: `${(Number(item.total) / maxCategory) * 100}%` }}
                  />
                </div>
              </div>
            ))
          ) : (
            <p style={{ color: "var(--muted)" }}>No spending data yet.</p>
          )}
        </div>

        <div className="card">
          <h3 style={{ marginTop: 0 }}>Top App Screen Time</h3>
          {summary?.top_apps.length ? (
            summary.top_apps.map((app) => (
              <div className="bar-row" key={app.app_label}>
                <div style={{ display: "flex", justifyContent: "space-between" }}>
                  <span>{app.app_label}</span>
                  <strong>{formatDuration(app.total_seconds)}</strong>
                </div>
                <div className="bar-track">
                  <div
                    className="bar-fill"
                    style={{ width: `${(app.total_seconds / maxAppSeconds) * 100}%` }}
                  />
                </div>
              </div>
            ))
          ) : (
            <p style={{ color: "var(--muted)" }}>Sync the Android companion app to view usage.</p>
          )}
        </div>
      </section>

      <section className="card" style={{ overflowX: "auto" }}>
        <h3 style={{ marginTop: 0 }}>Recent Consolidated Transactions & Orders</h3>
        <table>
          <thead>
            <tr>
              <th>Date</th>
              <th>Merchant / Platform</th>
              <th>Category</th>
              <th>Channel</th>
              <th>Sources</th>
              <th>Amount</th>
            </tr>
          </thead>
          <tbody>
            {transactions.map((t) => (
              <tr key={t.id}>
                <td>{new Date(t.txn_time).toLocaleDateString("en-IN")}</td>
                <td>
                  <strong>{t.merchant_clean}</strong>
                  {t.platform && <span style={{ color: "var(--muted)" }}> ({t.platform})</span>}
                </td>
                <td>{t.category}</td>
                <td>{t.payment_channel}</td>
                <td>
                  <span className="badge">{t.sources.join(" + ")}</span>
                </td>
                <td style={{ color: t.txn_type === "CREDIT" ? "var(--accent)" : "var(--text)" }}>
                  {t.txn_type === "CREDIT" ? "+" : "-"}₹{Number(t.amount).toLocaleString("en-IN")}
                </td>
              </tr>
            ))}
            {!transactions.length && (
              <tr>
                <td colSpan={6} style={{ color: "var(--muted)" }}>
                  No transactions yet. Sync Android SMS/Notifications or upload a CSV statement.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </section>
    </div>
  );
}
