import { ChangeEvent, FormEvent, useEffect, useRef, useState } from "react";
import {
  addInventoryItem,
  addSubscription,
  AnalyticsSummary,
  API_BASE,
  askAssistant,
  clearAiHistory,
  deleteSecret,
  fetchAiHistory,
  fetchDocuments,
  fetchGmailAccounts,
  fetchGoogleAuthUrl,
  fetchIntegrationsStatus,
  fetchInventory,
  fetchSecrets,
  fetchSubscriptions,
  fetchSummary,
  fetchTransactions,
  GmailAccount,
  IntegrationsStatus,
  InventoryItem,
  reparseRawLogs,
  saveSecret,
  SecretStatus,
  seedDemoData,
  SubscriptionItem,
  syncGmailAccounts,
  TransactionItem,
  UploadedDocument,
  uploadCsvStatement,
  uploadStatementPdf,
} from "./api";

type TabId = "overview" | "finances" | "orders" | "screentime" | "subscriptions" | "inventory" | "settings";

interface ChatMessage {
  role: "user" | "ai";
  text: string;
  highlights?: string[];
}

const CHART_COLORS = ["#10b981", "#06b6d4", "#8b5cf6", "#f59e0b", "#ec4899", "#64748b"];

const SECRET_FIELDS = [
  { key: "gmail_client_id", label: "Gmail OAuth Client ID", placeholder: "xxxx.apps.googleusercontent.com" },
  { key: "gmail_client_secret", label: "Gmail OAuth Client Secret", placeholder: "GOCSPX-..." },
  { key: "bank_pdf_password", label: "Bank Statement PDF Password", placeholder: "e.g., Customer ID / DOB" },
  { key: "gemini_api_key", label: "Gemini API Key (Optional AI)", placeholder: "AIza..." },
];

function formatDuration(seconds: number): string {
  const hrs = Math.floor(seconds / 3600);
  const mins = Math.floor((seconds % 3600) / 60);
  return hrs > 0 ? `${hrs}h ${mins}m` : `${mins}m`;
}

function daysUntil(dateStr: string | null): number | null {
  if (!dateStr) return null;
  const target = new Date(dateStr).getTime();
  const today = new Date().setHours(0, 0, 0, 0);
  return Math.ceil((target - today) / (1000 * 60 * 60 * 24));
}

function CategoryDonut({ items }: { items: { category: string; total: string }[] }) {
  const totalSum = items.reduce((acc, i) => acc + Number(i.total), 0);
  if (!items.length || totalSum <= 0) {
    return <p style={{ color: "var(--muted)" }}>No spending data yet. Sync your phone, or open Settings to upload a CSV or load demo data.</p>;
  }

  let offset = 0;
  const radius = 52;
  const circumference = 2 * Math.PI * radius;

  return (
    <div className="donut-wrap">
      <svg width="140" height="140" viewBox="0 0 140 140">
        <circle cx="70" cy="70" r={radius} fill="none" stroke="var(--track-bg)" strokeWidth="18" />
        {items.map((item, idx) => {
          const val = Number(item.total);
          const fraction = val / totalSum;
          const dash = fraction * circumference;
          const circle = (
            <circle
              key={item.category}
              cx="70"
              cy="70"
              r={radius}
              fill="none"
              stroke={CHART_COLORS[idx % CHART_COLORS.length]}
              strokeWidth="18"
              strokeDasharray={`${dash} ${circumference - dash}`}
              strokeDashoffset={-offset}
              transform="rotate(-90 70 70)"
            />
          );
          offset += dash;
          return circle;
        })}
      </svg>
      <div className="legend-list">
        {items.map((item, idx) => {
          const pct = Math.round((Number(item.total) / totalSum) * 100);
          return (
            <div className="legend-item" key={item.category}>
              <span>
                <span className="dot" style={{ background: CHART_COLORS[idx % CHART_COLORS.length] }} />
                {item.category}
              </span>
              <strong>
                {pct}% (₹{Number(item.total).toLocaleString("en-IN")})
              </strong>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export default function App() {
  const [activeTab, setActiveTab] = useState<TabId>("overview");
  const [summary, setSummary] = useState<AnalyticsSummary | null>(null);
  const [transactions, setTransactions] = useState<TransactionItem[]>([]);
  const [subscriptions, setSubscriptions] = useState<SubscriptionItem[]>([]);
  const [inventory, setInventory] = useState<InventoryItem[]>([]);
  const [integrations, setIntegrations] = useState<IntegrationsStatus | null>(null);
  const [documents, setDocuments] = useState<UploadedDocument[]>([]);
  const [pdfType, setPdfType] = useState<"GPAY_PDF" | "BANK_PDF">("GPAY_PDF");
  const [pdfPassword, setPdfPassword] = useState("");
  const [banner, setBanner] = useState<string>("");

  // AI Assistant & Theme states (chat stored in PostgreSQL; theme stored locally)
  const [theme, setTheme] = useState<"dark" | "light">(() =>
    localStorage.getItem("lifeiq_theme") === "light" ? "light" : "dark"
  );
  const [isChatOpen, setIsChatOpen] = useState(false);
  const [isSidebarOpen, setIsSidebarOpen] = useState(false);
  const [isSidebarCollapsed, setIsSidebarCollapsed] = useState(
    () => localStorage.getItem("lifeiq_sidebar_collapsed") === "true"
  );
  const [aiInput, setAiInput] = useState("");
  const [aiMessages, setAiMessages] = useState<ChatMessage[]>([]);
  const chatEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("lifeiq_theme", theme);
  }, [theme]);

  useEffect(() => {
    localStorage.setItem("lifeiq_sidebar_collapsed", String(isSidebarCollapsed));
  }, [isSidebarCollapsed]);

  // Subscription & Inventory form states
  const [subTitle, setSubTitle] = useState("");
  const [subAmount, setSubAmount] = useState("");
  const [subDue, setSubDue] = useState("");
  const [invName, setInvName] = useState("");
  const [invPurchase, setInvPurchase] = useState("");
  const [invExpiry, setInvExpiry] = useState("");

  // Settings / Encrypted Vault states
  const [apiKey, setApiKey] = useState(() => localStorage.getItem("lifeiq_api_key") ?? "");
  const [secrets, setSecrets] = useState<SecretStatus[]>([]);
  const [gmailAccounts, setGmailAccounts] = useState<GmailAccount[]>([]);
  const [secretInputs, setSecretInputs] = useState<Record<string, string>>({});
  const [vaultStatus, setVaultStatus] = useState<string>("");

  const notifyVault = (msg: string) => {
    setVaultStatus(msg);
    setBanner(msg);
  };

  const loadAll = async () => {
    try {
      const [sumData, txnData, subData, invData, intData, docData, chatRows] = await Promise.all([
        fetchSummary(),
        fetchTransactions(100),
        fetchSubscriptions(),
        fetchInventory(),
        fetchIntegrationsStatus(),
        fetchDocuments(),
        fetchAiHistory(),
      ]);
      setSummary(sumData);
      setTransactions(txnData);
      setSubscriptions(subData);
      setInventory(invData);
      setIntegrations(intData);
      setDocuments(docData);
      setAiMessages(
        chatRows.map((m) => ({
          role: m.role,
          text: m.message_text,
          highlights: m.highlights_json,
        }))
      );
    } catch (err) {
      setBanner(err instanceof Error ? err.message : "Backend unreachable");
    }
  };

  useEffect(() => {
    void loadAll();
    if (apiKey.trim()) {
      void loadVaultSecrets(apiKey.trim(), true);
    }
  }, []);

  const loadVaultSecrets = async (keyToUse: string, silent = false) => {
    if (!keyToUse.trim()) {
      notifyVault("Enter LIFEIQ_API_KEY first.");
      return;
    }
    try {
      const [list, gmails] = await Promise.all([
        fetchSecrets(keyToUse.trim()),
        fetchGmailAccounts(keyToUse.trim()),
      ]);
      setSecrets(list);
      setGmailAccounts(gmails);
      localStorage.setItem("lifeiq_api_key", keyToUse.trim());
      if (!silent) {
        notifyVault("Encrypted vault unlocked.");
      }
    } catch {
      notifyVault("Invalid X-API-Key — check LIFEIQ_API_KEY in .env.");
    }
  };

  const handleImportGoogleJson = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    if (!apiKey.trim()) {
      notifyVault("Enter LIFEIQ_API_KEY and click Unlock Vault first.");
      return;
    }
    try {
      const parsed = JSON.parse(await file.text()) as {
        web?: { client_id?: string; client_secret?: string };
        installed?: { client_id?: string; client_secret?: string };
      };
      const creds = parsed.web ?? parsed.installed;
      if (!creds?.client_id || !creds?.client_secret) {
        notifyVault("Could not find client_id and client_secret in that JSON file.");
        return;
      }
      await saveSecret(apiKey.trim(), "gmail_client_id", creds.client_id);
      await saveSecret(apiKey.trim(), "gmail_client_secret", creds.client_secret);
      await loadVaultSecrets(apiKey.trim(), true);
      await loadAll();
      notifyVault("Imported & encrypted Gmail Client ID and Secret from JSON!");
    } catch (err) {
      notifyVault(err instanceof Error ? err.message : "Failed to import Google JSON");
    }
  };

  const handleCsvUpload = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      const res = await uploadCsvStatement(file);
      setBanner(`Imported CSV: ${res.transactions_created} new, ${res.transactions_merged} merged.`);
      await loadAll();
    } catch (err) {
      setBanner(err instanceof Error ? err.message : "CSV upload failed");
    }
  };

  const handleSeedDemo = async () => {
    const res = await seedDemoData();
    setBanner(res.status === "seeded" ? "Sample LifeIQ data loaded!" : "Database already has records.");
    await loadAll();
  };

  const handleAskAi = async (questionText: string) => {
    const q = questionText.trim();
    if (!q) return;
    setAiMessages((prev) => [...prev, { role: "user", text: q }]);
    setAiInput("");
    try {
      const res = await askAssistant(q);
      setAiMessages((prev) => [...prev, { role: "ai", text: res.answer, highlights: res.highlights }]);
    } catch {
      setAiMessages((prev) => [...prev, { role: "ai", text: "Unable to query LifeIQ AI right now." }]);
    }
  };

  const handleAddSubscription = async (e: FormEvent) => {
    e.preventDefault();
    if (!subTitle || !subAmount) return;
    await addSubscription({
      title: subTitle,
      amount: Number(subAmount),
      billing_cycle: "MONTHLY",
      next_due_date: subDue || undefined,
    });
    setSubTitle("");
    setSubAmount("");
    setSubDue("");
    await loadAll();
  };

  const handleAddInventory = async (e: FormEvent) => {
    e.preventDefault();
    if (!invName || !invPurchase) return;
    await addInventoryItem({
      item_name: invName,
      purchase_date: invPurchase,
      warranty_expiry: invExpiry || undefined,
    });
    setInvName("");
    setInvPurchase("");
    setInvExpiry("");
    await loadAll();
  };

  useEffect(() => {
    if (isChatOpen) {
      chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
    }
  }, [aiMessages, isChatOpen]);

  const orders = transactions.filter((t) => Boolean(t.platform));
  const maxAppSeconds = Math.max(1, ...(summary?.top_apps.map((a) => a.total_seconds) ?? [1]));

  const navItems: [TabId, string, string][] = [
    ["overview", "Overview", "📊"],
    ["finances", "Finances", "💳"],
    ["orders", "Orders", "🛍️"],
    ["screentime", "Screen Time", "📱"],
    ["subscriptions", "Subscriptions & EMIs", "🗓️"],
    ["inventory", "Inventory", "📦"],
    ["settings", "Settings (Gmail & SMS)", "⚙️"],
  ];

  return (
    <div className="app-layout">
      {isSidebarOpen && (
        <div className="sidebar-backdrop" onClick={() => setIsSidebarOpen(false)} />
      )}

      <aside className={`sidebar ${isSidebarOpen ? "open" : ""} ${isSidebarCollapsed ? "collapsed" : ""}`}>
        <div className="sidebar-header">
          <div className="brand">
            <button
              className="hamburger-btn"
              onClick={() => {
                if (window.innerWidth <= 860) {
                  setIsSidebarOpen(false);
                } else {
                  setIsSidebarCollapsed((prev) => !prev);
                }
              }}
              aria-label="Toggle sidebar"
              title="Toggle menu"
            >
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round">
                <path d="M3 6h18M3 12h18M3 18h18" />
              </svg>
            </button>
            <div className="brand brand-text-group">
              <h1 className="brand-title">LifeIQ</h1>
              <span className="pill-beta">PERSONAL</span>
            </div>
          </div>
          <button
            className="btn-secondary sidebar-close-btn"
            style={{ padding: "4px 9px" }}
            onClick={() => setIsSidebarOpen(false)}
          >
            ✕
          </button>
        </div>

        <nav className="sidebar-nav">
          {navItems.map(([id, label, icon]) => (
            <button
              key={id}
              className={`sidebar-link ${activeTab === id ? "active" : ""}`}
              title={label}
              onClick={() => {
                setActiveTab(id);
                setIsSidebarOpen(false);
              }}
            >
              <span style={{ fontSize: "1.15rem" }}>{icon}</span>
              <span className="sidebar-label">{label}</span>
            </button>
          ))}
        </nav>

        <div className="sidebar-footer">
          <button
            className="sidebar-link"
            title={theme === "dark" ? "Light Mode" : "Dark Mode"}
            onClick={() => setTheme((prev) => (prev === "dark" ? "light" : "dark"))}
          >
            <span style={{ fontSize: "1.15rem" }}>{theme === "dark" ? "☀️" : "🌙"}</span>
            <span className="sidebar-label">{theme === "dark" ? "Light Mode" : "Dark Mode"}</span>
          </button>
        </div>
      </aside>

      <div className="main-area">
        <header className="mobile-topbar">
          <div className="brand">
            <button
              className="hamburger-btn"
              onClick={() => setIsSidebarOpen(true)}
              aria-label="Open menu"
            >
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round">
                <path d="M3 6h18M3 12h18M3 18h18" />
              </svg>
            </button>
            <h1 className="brand-title">LifeIQ</h1>
            <span className="pill-beta">PERSONAL</span>
          </div>
          <button
            className="btn-secondary"
            style={{ padding: "6px 10px" }}
            onClick={() => setTheme((prev) => (prev === "dark" ? "light" : "dark"))}
            aria-label="Toggle theme"
          >
            {theme === "dark" ? "☀️" : "🌙"}
          </button>
        </header>

        <main className="main-content">
          {banner && (
            <div className="card" style={{ marginBottom: 14, borderColor: "var(--accent)", display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
              <span>{banner}</span>
              <button className="btn-secondary" style={{ padding: "2px 8px" }} onClick={() => setBanner("")}>
                Dismiss
              </button>
            </div>
          )}

          {activeTab === "overview" && (
            <div>
              <section className="kpi-grid">
                <div className="card">
                  <div className="kpi-label">Total Spend (Debit)</div>
                  <div className="kpi-value">₹{Number(summary?.total_debit ?? 0).toLocaleString("en-IN")}</div>
                  <div className="kpi-sub">Credits: ₹{Number(summary?.total_credit ?? 0).toLocaleString("en-IN")}</div>
                </div>
                <div className="card">
                  <div className="kpi-label">Tracked Screen Time</div>
                  <div className="kpi-value">{formatDuration(summary?.total_screen_time_seconds ?? 0)}</div>
                  <div className="kpi-sub">{summary?.top_apps.length ?? 0} tracked apps</div>
                </div>
                <div className="card">
                  <div className="kpi-label">Active EMIs & Bills</div>
                  <div className="kpi-value">
                    {summary?.active_emi_count ?? 0} · ₹{Number(summary?.active_emi_monthly_total ?? 0).toLocaleString("en-IN")}
                  </div>
                  <div className="kpi-sub">Recurring monthly</div>
                </div>
                <div className="card">
                  <div className="kpi-label">Consolidated Records</div>
                  <div className="kpi-value">{summary?.transaction_count ?? 0}</div>
                  <div className="kpi-sub">{orders.length} platform orders</div>
                </div>
              </section>

              <section className="two-col">
                <div className="card">
                  <h3 style={{ marginTop: 0 }}>Spending by Category</h3>
                  <CategoryDonut items={summary?.category_breakdown ?? []} />
                </div>

                <div className="card">
                  <h3 style={{ marginTop: 0 }}>App Screen Time</h3>
                  {summary?.top_apps.length ? (
                    summary.top_apps.map((app) => (
                      <div className="bar-row" key={app.app_label}>
                        <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.86rem" }}>
                          <span>{app.app_label}</span>
                          <strong>{formatDuration(app.total_seconds)}</strong>
                        </div>
                        <div className="bar-track">
                          <div className="bar-fill" style={{ width: `${(app.total_seconds / maxAppSeconds) * 100}%` }} />
                        </div>
                      </div>
                    ))
                  ) : (
                    <p style={{ color: "var(--muted)" }}>Sync the Android companion app to view usage.</p>
                  )}
                </div>
              </section>

              <section className="two-col">
                <div className="card">
                  <h3 style={{ marginTop: 0 }}>Recent Consolidated Orders</h3>
                  {orders.slice(0, 5).map((o) => (
                    <div className="list-item" key={o.id}>
                      <div>
                        <strong>{o.platform}</strong>{" "}
                        <span style={{ color: "var(--muted)" }}>· {o.category}</span>
                      </div>
                      <strong>₹{Number(o.amount).toLocaleString("en-IN")}</strong>
                    </div>
                  ))}
                  {!orders.length && <p style={{ color: "var(--muted)" }}>No platform orders yet.</p>}
                </div>

                <div className="card">
                  <h3 style={{ marginTop: 0 }}>Upcoming Bills & Warranties</h3>
                  {subscriptions.slice(0, 3).map((s) => {
                    const days = daysUntil(s.next_due_date);
                    return (
                      <div className="list-item" key={s.id}>
                        <div>
                          <strong>{s.title}</strong>
                          <div style={{ fontSize: "0.78rem", color: "var(--muted)" }}>
                            ₹{Number(s.amount).toLocaleString("en-IN")} · {s.payment_source || s.billing_cycle}
                          </div>
                        </div>
                        <span className={`badge ${days !== null && days <= 5 ? "badge-warn" : ""}`}>
                          {days !== null ? `Due in ${days}d` : s.billing_cycle}
                        </span>
                      </div>
                    );
                  })}
                  {inventory.slice(0, 2).map((i) => {
                    const days = daysUntil(i.warranty_expiry);
                    return (
                      <div className="list-item" key={i.id}>
                        <div>
                          <strong>{i.item_name}</strong>
                          <div style={{ fontSize: "0.78rem", color: "var(--muted)" }}>Warranty tracking</div>
                        </div>
                        <span className={`badge ${days !== null && days <= 30 ? "badge-warn" : "badge-cyan"}`}>
                          {days !== null ? `Expires in ${days}d` : "Active"}
                        </span>
                      </div>
                    );
                  })}
                  {!subscriptions.length && !inventory.length && (
                    <p style={{ color: "var(--muted)" }}>Add bills or warranties in their tabs.</p>
                  )}
                </div>
              </section>
            </div>
          )}

      {(activeTab === "finances" || activeTab === "orders") && (
        <section className="card" style={{ overflowX: "auto" }}>
          <h3 style={{ marginTop: 0 }}>
            {activeTab === "orders" ? "Consolidated Food & Shopping Orders" : "All Consolidated Transactions"}
          </h3>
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
              {(activeTab === "orders" ? orders : transactions).map((t) => (
                <tr key={t.id}>
                  <td>{new Date(t.txn_time).toLocaleString("en-IN")}</td>
                  <td>
                    <strong>{t.merchant_clean}</strong>
                    {t.platform && <span style={{ color: "var(--muted)" }}> ({t.platform})</span>}
                  </td>
                  <td>{t.category}</td>
                  <td>{t.upi_app || t.payment_channel}</td>
                  <td>
                    <span className="badge">{t.sources.join(" + ")}</span>
                  </td>
                  <td style={{ color: t.txn_type === "CREDIT" ? "var(--accent)" : "var(--text)" }}>
                    {t.txn_type === "CREDIT" ? "+" : "-"}₹{Number(t.amount).toLocaleString("en-IN")}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      {activeTab === "screentime" && (
        <section className="card">
          <h3 style={{ marginTop: 0 }}>Android Screen Time Breakdown</h3>
          {summary?.top_apps.length ? (
            summary.top_apps.map((app) => (
              <div className="bar-row" key={app.app_label}>
                <div style={{ display: "flex", justifyContent: "space-between" }}>
                  <span>
                    <strong>{app.app_label}</strong>{" "}
                    <span className="badge badge-cyan">{app.app_category}</span>
                  </span>
                  <strong>{formatDuration(app.total_seconds)}</strong>
                </div>
                <div className="bar-track">
                  <div className="bar-fill" style={{ width: `${(app.total_seconds / maxAppSeconds) * 100}%` }} />
                </div>
              </div>
            ))
          ) : (
            <p style={{ color: "var(--muted)" }}>No usage logs synced yet.</p>
          )}
        </section>
      )}

      {activeTab === "subscriptions" && (
        <section className="card">
          <h3 style={{ marginTop: 0 }}>Subscriptions & EMIs</h3>
          <form className="form-grid" onSubmit={handleAddSubscription}>
            <input placeholder="Title (e.g., Airtel Fiber)" value={subTitle} onChange={(e) => setSubTitle(e.target.value)} />
            <input type="number" placeholder="Amount (₹)" value={subAmount} onChange={(e) => setSubAmount(e.target.value)} />
            <input type="date" value={subDue} onChange={(e) => setSubDue(e.target.value)} />
            <button type="submit" className="btn">Add Subscription / EMI</button>
          </form>
          {subscriptions.map((s) => (
            <div className="list-item" key={s.id}>
              <div>
                <strong>{s.title}</strong> · <span style={{ color: "var(--muted)" }}>{s.billing_cycle}</span>
              </div>
              <div>
                <strong>₹{Number(s.amount).toLocaleString("en-IN")}</strong>{" "}
                {s.next_due_date && <span className="badge">Due {s.next_due_date}</span>}
              </div>
            </div>
          ))}
        </section>
      )}

      {activeTab === "inventory" && (
        <section className="card">
          <h3 style={{ marginTop: 0 }}>Household Inventory & Warranty Vault</h3>
          <form className="form-grid" onSubmit={handleAddInventory}>
            <input placeholder="Item Name (e.g., MacBook Air)" value={invName} onChange={(e) => setInvName(e.target.value)} />
            <input type="date" title="Purchase Date" value={invPurchase} onChange={(e) => setInvPurchase(e.target.value)} />
            <input type="date" title="Warranty Expiry" value={invExpiry} onChange={(e) => setInvExpiry(e.target.value)} />
            <button type="submit" className="btn">Add Item</button>
          </form>
          {inventory.map((i) => (
            <div className="list-item" key={i.id}>
              <div>
                <strong>{i.item_name}</strong>{" "}
                <span style={{ color: "var(--muted)" }}>· Purchased {i.purchase_date}</span>
              </div>
              <span className="badge badge-cyan">
                {i.warranty_expiry ? `Warranty until ${i.warranty_expiry}` : "No expiry"}
              </span>
            </div>
          ))}
        </section>
      )}

      {activeTab === "settings" && (
        <div className="two-col">
          <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            <section className="card">
              <h3 style={{ marginTop: 0 }}>Data Import &amp; Demo Tools</h3>
              <p style={{ color: "var(--muted)", fontSize: "0.86rem" }}>
                Upload historical bank CSV statements for backfill, or load sample data while exploring the dashboard.
              </p>
              <div className="actions-row" style={{ marginBottom: 12 }}>
                <label className="btn">
                  Upload Historical CSV
                  <input type="file" accept=".csv" onChange={handleCsvUpload} hidden />
                </label>
                <button
                  className="btn-secondary"
                  onClick={async () => {
                    const res = await reparseRawLogs();
                    setBanner(
                      `Re-parsed ${res.checked} raw logs: ${res.transactions_created} new, ` +
                        `${res.transactions_merged} merged, ${res.still_unparsed} unparsed.`
                    );
                    await loadAll();
                  }}
                >
                  Re-parse Raw Logs
                </button>
                {(summary?.transaction_count ?? 0) === 0 && (
                  <button className="btn-secondary" onClick={handleSeedDemo}>
                    Load Demo Data
                  </button>
                )}
              </div>

              <div style={{ borderTop: "1px solid var(--border)", paddingTop: 12, marginBottom: 12 }}>
                <div style={{ fontSize: "0.84rem", marginBottom: 8 }}>
                  <strong>Upload Google Pay / Bank Statement PDF</strong>{" "}
                  <span style={{ color: "var(--muted)" }}>(stored locally + raw-loaded + staged)</span>
                </div>
                <div className="form-grid" style={{ marginBottom: 8 }}>
                  <select
                    value={pdfType}
                    onChange={(e) => setPdfType(e.target.value as "GPAY_PDF" | "BANK_PDF")}
                  >
                    <option value="GPAY_PDF">Google Pay (GPay) Statement PDF</option>
                    <option value="BANK_PDF">Bank Statement PDF</option>
                  </select>
                  <input
                    type="password"
                    placeholder="PDF password (optional)"
                    value={pdfPassword}
                    onChange={(e) => setPdfPassword(e.target.value)}
                  />
                  <label className="btn" style={{ textAlign: "center" }}>
                    Upload PDF
                    <input
                      type="file"
                      accept=".pdf"
                      hidden
                      onChange={async (e) => {
                        const file = e.target.files?.[0];
                        if (!file) return;
                        try {
                          setBanner("Storing PDF, loading raw blocks & staging...");
                          const res = await uploadStatementPdf(file, pdfType, pdfPassword);
                          setPdfPassword("");
                          setBanner(
                            `Stored ${file.name} (${res.page_count}p): ${res.raw_logged} raw blocks, ` +
                              `${res.transactions_created} new, ${res.transactions_merged} merged, ${res.unparsed_blocks} unparsed.`
                          );
                          await loadAll();
                        } catch (err) {
                          setBanner(err instanceof Error ? err.message : "PDF upload failed");
                        }
                      }}
                    />
                  </label>
                </div>
                {documents.map((d) => (
                  <div className="list-item" key={d.id}>
                    <span style={{ fontSize: "0.82rem" }}>
                      <strong>{d.original_filename}</strong>{" "}
                      <span style={{ color: "var(--muted)" }}>({d.page_count}p)</span>
                    </span>
                    <span className="badge badge-cyan">{d.source_type}</span>
                  </div>
                ))}
              </div>
              <div className="list-item">
                <span>CSV Rows Imported</span>
                <span className="badge">{integrations?.csv_rows_count ?? 0}</span>
              </div>
              <div className="list-item">
                <span>Unparsed Raw Events</span>
                <span className={`badge ${(integrations?.unparsed_events_count ?? 0) > 0 ? "badge-warn" : ""}`}>
                  {integrations?.unparsed_events_count ?? 0}
                </span>
              </div>
            </section>

            <section className="card">
              <h3 style={{ marginTop: 0 }}>Android SMS &amp; Companion Status</h3>
            <p style={{ color: "var(--muted)", fontSize: "0.86rem" }}>
              SMS, UPI Notifications, and App Usage are configured inside the <strong>LifeIQ Companion</strong> Android app.
              Point your Android app Settings tab to:
            </p>
            <div
              className="card"
              style={{
                background: "var(--input-bg)",
                marginBottom: 14,
                fontFamily: "monospace",
                fontSize: "0.82rem",
                wordBreak: "break-all",
              }}
            >
              {API_BASE}/api/v1/ingest/device
            </div>
            <div className="list-item">
              <span>Bank SMS Events Synced</span>
              <span className="badge">{integrations?.sms_events_count ?? 0}</span>
            </div>
            <div className="list-item">
              <span>Payment Notifications Synced</span>
              <span className="badge">{integrations?.notification_events_count ?? 0}</span>
            </div>
            <div className="list-item">
              <span>Screen-Time Log Entries</span>
              <span className="badge badge-cyan">{integrations?.usage_logs_count ?? 0}</span>
            </div>
            <div className="list-item">
              <span>Last Ingestion Timestamp</span>
              <span style={{ color: "var(--muted)", fontSize: "0.84rem" }}>
                {integrations?.last_device_sync_at
                  ? new Date(integrations.last_device_sync_at).toLocaleString("en-IN")
                  : "Waiting for first sync"}
              </span>
            </div>
          </section>
          </div>

          <section className="card">
            <h3 style={{ marginTop: 0 }}>Gmail, Bank PDF & AI Credentials (Encrypted Vault)</h3>
            <p style={{ color: "var(--muted)", fontSize: "0.84rem" }}>
              Credentials saved here are encrypted with Fernet in PostgreSQL (`integration_secrets`). Enter your{" "}
              <code>LIFEIQ_API_KEY</code> to unlock saving/managing secrets.
            </p>
            <div className="input-row" style={{ marginBottom: 12 }}>
              <input
                type="password"
                placeholder="Enter LIFEIQ_API_KEY (default: change-me-to-a-random-secret)"
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
              />
              <button className="btn" onClick={() => void loadVaultSecrets(apiKey)}>
                Unlock Vault
              </button>
            </div>
            <div className="actions-row" style={{ marginBottom: 12 }}>
              <label className="btn-secondary">
                Import client_secret_*.json
                <input type="file" accept=".json" onChange={handleImportGoogleJson} hidden />
              </label>
            </div>
            {vaultStatus && (
              <div className="card" style={{ background: "var(--input-bg)", borderColor: "var(--cyan)", marginBottom: 14, padding: "10px 12px", fontSize: "0.84rem" }}>
                {vaultStatus}
              </div>
            )}

            {SECRET_FIELDS.map((field) => {
              const saved = secrets.find((s) => s.secret_key === field.key);
              const isConfigured = saved || integrations?.configured_secret_keys.includes(field.key);
              return (
                <div key={field.key} style={{ marginBottom: 12 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 4, fontSize: "0.84rem" }}>
                    <span>{field.label}</span>
                    {isConfigured && (
                      <span className="badge">{saved ? saved.hint : "configured"}</span>
                    )}
                  </div>
                  <div className="input-row">
                    <input
                      type="password"
                      placeholder={field.placeholder}
                      value={secretInputs[field.key] ?? ""}
                      onChange={(e) =>
                        setSecretInputs((prev) => ({ ...prev, [field.key]: e.target.value }))
                      }
                    />
                    <button
                      className="btn-secondary"
                      onClick={async () => {
                        const val = secretInputs[field.key];
                        if (!apiKey.trim()) {
                          notifyVault("Enter LIFEIQ_API_KEY and click Unlock Vault first.");
                          return;
                        }
                        if (!val?.trim()) {
                          notifyVault(`Enter a value for ${field.label} before clicking Save.`);
                          return;
                        }
                        try {
                          await saveSecret(apiKey.trim(), field.key, val.trim());
                          setSecretInputs((prev) => ({ ...prev, [field.key]: "" }));
                          await loadVaultSecrets(apiKey.trim(), true);
                          await loadAll();
                          notifyVault(`Saved ${field.label} (encrypted).`);
                        } catch (err) {
                          notifyVault(err instanceof Error ? err.message : "Failed to save secret");
                        }
                      }}
                    >
                      Save
                    </button>
                    {isConfigured && apiKey && (
                      <button
                        className="btn-danger"
                        onClick={async () => {
                          await deleteSecret(apiKey, field.key);
                          await loadVaultSecrets(apiKey);
                          await loadAll();
                        }}
                      >
                        Clear
                      </button>
                    )}
                  </div>
                </div>
              );
            })}

            <hr style={{ border: "none", borderTop: "1px solid var(--border)", margin: "18px 0" }} />
            <h4 style={{ margin: "0 0 8px" }}>Connected Gmail Accounts (Multi-Account)</h4>
            <p style={{ color: "var(--muted)", fontSize: "0.82rem", marginTop: 0 }}>
              Save Client ID &amp; Secret above, unlock Vault, then connect as many Gmail accounts as you like.
            </p>
            <div className="actions-row" style={{ marginBottom: 12 }}>
              <button
                className="btn"
                onClick={async () => {
                  if (!apiKey.trim()) {
                    notifyVault("Enter LIFEIQ_API_KEY and click Unlock Vault first.");
                    return;
                  }
                  try {
                    const { auth_url } = await fetchGoogleAuthUrl(apiKey.trim());
                    notifyVault("Opening Google sign-in...");
                    const popup = window.open(auth_url, "_blank", "noopener,noreferrer");
                    if (!popup) {
                      window.location.href = auth_url;
                    }
                  } catch (err) {
                    notifyVault(err instanceof Error ? err.message : "Failed to start Gmail OAuth");
                  }
                }}
              >
                + Connect Gmail Account
              </button>
              <button
                className="btn-secondary"
                onClick={async () => {
                  if (!apiKey.trim()) {
                    notifyVault("Enter LIFEIQ_API_KEY and click Unlock Vault first.");
                    return;
                  }
                  try {
                    notifyVault("Syncing recent Gmail receipts (90d)...");
                    const res = await syncGmailAccounts(apiKey.trim(), false);
                    const errNote = res.errors.length ? ` (Errors: ${res.errors.join("; ")})` : "";
                    notifyVault(
                      `Gmail synced ${res.accounts_synced} account(s): ${res.raw_logged} raw, ${res.transactions_created} new, ${res.transactions_merged} merged.${errNote}`
                    );
                    await loadVaultSecrets(apiKey.trim(), true);
                    await loadAll();
                  } catch (err) {
                    notifyVault(err instanceof Error ? err.message : "Gmail sync failed");
                  }
                }}
              >
                Sync Gmail Now
              </button>
              <button
                className="btn-secondary"
                onClick={async () => {
                  if (!apiKey.trim()) {
                    notifyVault("Enter LIFEIQ_API_KEY and click Unlock Vault first.");
                    return;
                  }
                  try {
                    notifyVault("Loading raw Gmail history (up to 200 new emails/account)...");
                    const res = await syncGmailAccounts(apiKey.trim(), true);
                    const errNote = res.errors.length ? ` (Errors: ${res.errors.join("; ")})` : "";
                    notifyVault(
                      `Full Gmail raw load (${res.accounts_synced} account): ${res.raw_logged} raw emails saved, ${res.transactions_created} new, ${res.transactions_merged} merged.${errNote}`
                    );
                    await loadVaultSecrets(apiKey.trim(), true);
                    await loadAll();
                  } catch (err) {
                    notifyVault(err instanceof Error ? err.message : "Full Gmail sync failed");
                  }
                }}
              >
                Load All Gmail Raw
              </button>
            </div>
            {(gmailAccounts.length > 0
              ? gmailAccounts
              : (integrations?.connected_gmail_emails ?? []).map((email) => ({
                  email,
                  secret_key: `gmail_token:${email}`,
                  hint: "connected",
                }))
            ).map((acct) => (
              <div className="list-item" key={acct.secret_key}>
                <span>
                  <strong>{acct.email}</strong> <span className="badge">{acct.hint}</span>
                </span>
                {apiKey.trim() && (
                  <button
                    className="btn-danger"
                    onClick={async () => {
                      await deleteSecret(apiKey.trim(), acct.secret_key);
                      await loadVaultSecrets(apiKey.trim(), true);
                      await loadAll();
                    }}
                  >
                    Disconnect
                  </button>
                )}
              </div>
            ))}
            {gmailAccounts.length === 0 && (integrations?.connected_gmail_emails.length ?? 0) === 0 && (
              <p style={{ color: "var(--muted)", fontSize: "0.82rem", marginBottom: 0 }}>
                No Gmail accounts connected yet.
              </p>
            )}
          </section>
        </div>
      )}
        </main>
      </div>

      {isChatOpen && (
        <div className="card chat-popup">
          <div className="chat-popup-header">
            <div>
              <h3 style={{ margin: "0 0 2px", fontSize: "1rem" }}>LifeIQ AI Assistant</h3>
              <span style={{ fontSize: "0.75rem", color: "var(--accent)" }}>
                ● Saved in PostgreSQL
              </span>
            </div>
            <div style={{ display: "flex", gap: 6 }}>
              {aiMessages.length > 0 && (
                <button
                  className="btn-secondary"
                  style={{ padding: "4px 9px", fontSize: "0.75rem" }}
                  onClick={async () => {
                    await clearAiHistory();
                    setAiMessages([]);
                  }}
                >
                  Clear
                </button>
              )}
              <button
                className="btn-secondary"
                style={{ padding: "4px 9px", fontSize: "0.78rem" }}
                onClick={() => setIsChatOpen(false)}
                aria-label="Close chat"
              >
                ✕
              </button>
            </div>
          </div>

          <div className="chip-row">
            {["Food spend?", "Screen time?", "Active EMIs?", "Warranties?"].map((q) => (
              <button key={q} className="chip" onClick={() => void handleAskAi(q)}>
                {q}
              </button>
            ))}
          </div>

          <div className="ai-messages">
            {aiMessages.length === 0 && (
              <div className="bubble-ai">
                Ask me about your spending, food orders, screen time, upcoming EMIs, or warranties. Your chat history is stored in PostgreSQL.
              </div>
            )}
            {aiMessages.map((msg, i) => (
              <div key={i} className={msg.role === "user" ? "bubble-user" : "bubble-ai"}>
                <div>{msg.text}</div>
                {msg.highlights && msg.highlights.length > 0 && (
                  <ul style={{ margin: "6px 0 0", paddingLeft: 18, color: "var(--muted)" }}>
                    {msg.highlights.map((h) => (
                      <li key={h}>{h}</li>
                    ))}
                  </ul>
                )}
              </div>
            ))}
            <div ref={chatEndRef} />
          </div>

          <form
            className="input-row"
            onSubmit={(e) => {
              e.preventDefault();
              void handleAskAi(aiInput);
            }}
          >
            <input
              value={aiInput}
              onChange={(e) => setAiInput(e.target.value)}
              placeholder="Ask LifeIQ..."
            />
            <button type="submit" className="btn">
              Ask
            </button>
          </form>
        </div>
      )}

      <button
        className="chat-fab"
        onClick={() => setIsChatOpen((prev) => !prev)}
        aria-label={isChatOpen ? "Close LifeIQ AI Assistant" : "Open LifeIQ AI Assistant"}
        title={isChatOpen ? "Close AI Assistant" : "Open AI Assistant"}
      >
        {isChatOpen ? (
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round">
            <path d="M18 6L6 18M6 6l12 12" />
          </svg>
        ) : (
          <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
            <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
          </svg>
        )}
      </button>
    </div>
  );
}
