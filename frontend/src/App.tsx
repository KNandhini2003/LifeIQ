import { useState, useEffect, FormEvent, ReactNode } from "react";
import { Page, Row, pages, request } from "./api";

const fmt = (value: number, currency: string) =>
  new Intl.NumberFormat("en-IN", { style: "currency", currency }).format(value);
const when = (s: string) => new Date(s).toLocaleString();
const details = (counts: Row) =>
  Object.entries(counts)
    .filter(([, v]) => v)
    .map(([k, v]) => k.replace(/_/g, " ") + " " + v)
    .join(" · ") || "No changes";

function Table({ headers, rows }: { headers: string[]; rows: ReactNode[][] }) {
  return (
    <div className="table">
      <table>
        <thead>
          <tr>
            {headers.map((h) => (
              <th key={h}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((cells, i) => (
            <tr key={i}>
              {cells.map((v, j) => (
                <td key={j}>{v}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {!rows.length && <p>No records here yet.</p>}
    </div>
  );
}

export default function App() {
  const [key, setKey] = useState("");
  const [page, setPage] = useState<Page>("overview");
  const [cfg, setCfg] = useState<Row>();
  const [rows, setRows] = useState<Row[]>([]);
  const [offset, setOffset] = useState(0);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [selected, select] = useState<Row>();
  const [proof, setProof] = useState<Row[]>([]);
  const [raw, setRaw] = useState<Row>();
  const [draft, edit] = useState("");
  const [filter, filterBy] = useState("");
  const [period, choosePeriod] = useState("");
  const [revision, reload] = useState(0);
  const refresh = () => reload((n) => n + 1);
  const api = (path: string, method?: string, data?: Row | FormData) =>
    request(key, path, method, data);
  const open = (p: Page) => {
    setPage(p);
    setOffset(0);
    setRows([]);
    setMessage("");
    select(undefined);
    setRaw(undefined);
    filterBy("");
    refresh();
  };
  useEffect(() => {
    if (!key) return;
    let active = true;
    setBusy(true);
    Promise.all([
      request(key, "settings"),
      page === "settings"
        ? []
        : request(
            key,
            page +
              "?offset=" +
              offset +
              (filter ? "&category=" + encodeURIComponent(filter) : ""),
          ),
    ])
      .then(([config, data]) => {
        if (active) {
          setCfg(config);
          setRows(data);
          edit(JSON.stringify(config.policy, null, 2));
        }
      })
      .catch((e) => {
        if (active) {
          setMessage(e.message);
          if (!cfg) setKey("");
        }
      })
      .finally(() => {
        if (active) setBusy(false);
      });
    return () => {
      active = false;
    };
  }, [key, page, revision, offset, filter]);

  async function run(action: () => Promise<any>, update = true) {
    setBusy(true);
    setMessage("");
    try {
      const result = await action();
      if (update) {
        setMessage(result?.received !== undefined ? details(result) : "Saved");
        refresh();
      }
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  function form(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    return new FormData(e.currentTarget);
  }
  if (!key || !cfg)
    return (
      <main className="login">
        <section>
          <div className="logo">
            Life<span>IQ</span>
          </div>
          <h1>Your private dashboard</h1>
          <p>
            Enter the owner key from secrets/next_owner.txt. It stays in this
            tab until you refresh or lock.
          </p>
          <form onSubmit={(e) => setKey(String(form(e).get("key")).trim())}>
            <input
              type="password"
              name="key"
              required
              placeholder="Owner key"
            />
            <button disabled={busy}>Unlock</button>
          </form>
          <p role="alert">{message}</p>
        </section>
      </main>
    );
  const categories = Object.entries(cfg.policy.categories) as [
    string,
    string,
  ][];
  const options = categories.map(([id, label]) => (
    <option key={id} value={id}>
      {label}
    </option>
  ));
  const inspect = (id: string) =>
    run(async () => setRaw(await api("raw/" + id)), false);
  const current =
    rows.find((r) => r.month_start + r.currency === period) ||
    rows.find((r) => r.currency === cfg.policy.currency) ||
    rows[0];
  let editing: Row | undefined;
  try {
    editing = JSON.parse(draft);
  } catch {
    /* Partial edits are validated on save. */
  }
  function updateGmail(change: Row) {
    if (editing)
      edit(
        JSON.stringify(
          { ...editing, gmail: { ...editing.gmail, ...change } },
          null,
          2,
        ),
      );
  }
  return (
    <div className="shell">
      <aside>
        <div className="logo">
          Life<span>IQ</span>
        </div>
        <nav>
          {Object.entries(pages).map(([id, title]) => (
            <button
              key={id}
              className={page === id ? "active" : ""}
              onClick={() => open(id as Page)}
            >
              {title}
            </button>
          ))}
        </nav>
        <button onClick={() => location.reload()}>Lock</button>
      </aside>
      <main>
        <header>
          <div>
            <small>PERSONAL WORKSPACE</small>
            <h1>{pages[page]}</h1>
          </div>
          <button className="light" onClick={refresh} disabled={busy}>
            {busy ? "Working…" : "Refresh"}
          </button>
        </header>
        {message && (
          <p className="notice" role="status">
            {message}
          </p>
        )}
        {raw && (
          <section>
            <button onClick={() => setRaw(undefined)}>Close source</button>
            <pre>{JSON.stringify(raw, null, 2)}</pre>
          </section>
        )}
        {page === "overview" && (
          <>
            {current ? (
              <>
                <select
                  aria-label="Reporting month"
                  value={current.month_start + current.currency}
                  onChange={(e) => choosePeriod(e.target.value)}
                >
                  {rows.map((r) => (
                    <option
                      key={r.month_start + r.currency}
                      value={r.month_start + r.currency}
                    >
                      {r.month_start.slice(0, 7)} / {r.currency}
                    </option>
                  ))}
                </select>
                <div className="cards">
                  <section>
                    Income
                    <strong>{fmt(current.income, current.currency)}</strong>
                  </section>
                  <section>
                    Expenses
                    <strong>{fmt(current.expenses, current.currency)}</strong>
                  </section>
                  <section>
                    Net
                    <strong>
                      {fmt(current.income - current.expenses, current.currency)}
                    </strong>
                  </section>
                </div>
                {current.breakdown?.length > 0 && (
                  <section>
                    <h2>Spending by category</h2>
                    {current.breakdown.map((b: Row) => (
                      <div className="bar" key={b.label}>
                        <span>{b.label}</span>
                        <meter
                          value={Math.abs(b.amount)}
                          max={Math.max(
                            ...current.breakdown.map((entry: Row) =>
                              Math.abs(entry.amount),
                            ),
                          )}
                        />
                        <b>{fmt(b.amount, current.currency)}</b>
                      </div>
                    ))}
                  </section>
                )}
              </>
            ) : (
              <section>
                <h2>Start with a statement</h2>
                <p>
                  Import a Google Pay PDF, a bank statement or a CSV to see
                  monthly totals.
                </p>
                <button onClick={() => open("raw")}>Import records</button>
              </section>
            )}
            <h2>Monthly activity</h2>
            <p>
              Totals include classified, settled income and expenses. Reviews,
              transfers and investments are excluded.
            </p>
            <Table
              headers={["Month", "Payments", "Income", "Expenses", "Review"]}
              rows={rows.map((r) => [
                r.month_start.slice(0, 7),
                r.payments,
                fmt(r.income, r.currency),
                fmt(r.expenses, r.currency),
                r.review,
              ])}
            />
          </>
        )}
        {page === "transactions" && (
          <>
            <select
              value={filter}
              onChange={(e) => {
                filterBy(e.target.value);
                setOffset(0);
              }}
            >
              <option value="">All categories</option>
              {options}
            </select>
            {selected && (
              <section key={selected.transaction_id}>
                <h2>{selected.merchant_name}</h2>
                <p>
                  {selected.description} · {selected.transaction_id}
                </p>
                <form
                  onSubmit={(e) => {
                    const f = form(e);
                    run(async () => {
                      await api(
                        "transactions/" + selected.transaction_id,
                        "PUT",
                        {
                          category: f.get("category"),
                          subcategory: f.get("sub") || null,
                          nature: f.get("nature"),
                          self_transfer: f.has("self"),
                          recurring: f.has("recurring"),
                          settled: f.has("settled"),
                          refund_of: f.get("refund") || null,
                        },
                      );
                      select(undefined);
                    });
                  }}
                >
                  <select
                    name="category"
                    required
                    defaultValue={selected.category || ""}
                  >
                    <option value="">Choose category</option>
                    {options}
                  </select>
                  <input
                    name="sub"
                    placeholder="Subcategory"
                    defaultValue={selected.sub_category}
                  />
                  <select
                    name="nature"
                    defaultValue={selected.transaction_nature}
                  >
                    {[
                      "INCOME",
                      "EXPENSE",
                      "REFUND",
                      "TRANSFER",
                      "INVESTMENT",
                      "LIABILITY",
                      "CASH",
                      "UNKNOWN",
                    ].map((n) => (
                      <option key={n}>{n}</option>
                    ))}
                  </select>
                  <input
                    name="refund"
                    placeholder="Original ID for refund"
                    defaultValue={selected.metadata.manual?.refund_of}
                  />
                  <label>
                    <input
                      type="checkbox"
                      name="self"
                      defaultChecked={selected.is_self_transfer}
                    />{" "}
                    Self transfer
                  </label>
                  <label>
                    <input
                      type="checkbox"
                      name="recurring"
                      defaultChecked={selected.is_recurring}
                    />{" "}
                    Recurring
                  </label>
                  <label>
                    <input
                      type="checkbox"
                      name="settled"
                      defaultChecked={selected.transaction_status === "SETTLED"}
                    />{" "}
                    Settled
                  </label>
                  <button disabled={busy}>Save correction</button>
                </form>
                {proof.map((p) => (
                  <button
                    className="light"
                    key={p.raw_id}
                    onClick={() => inspect(p.raw_id)}
                  >
                    View {p.source_type}
                  </button>
                ))}
                <button className="light" onClick={() => select(undefined)}>
                  Close
                </button>
              </section>
            )}
            <Table
              headers={[
                "Date",
                "Merchant",
                "Category",
                "Amount",
                "Status",
                "Sources",
              ]}
              rows={rows.map((r) => [
                r.local_date,
                <button
                  className="link"
                  onClick={() =>
                    run(async () => {
                      setRaw(undefined);
                      setProof(
                        await api("raw?transaction_id=" + r.transaction_id),
                      );
                      select(r);
                    }, false)
                  }
                >
                  {r.merchant_name}
                </button>,
                r.category_label || "Uncategorized",
                fmt(r.signed_amount, r.currency),
                r.transaction_status,
                r.source_count,
              ])}
            />
          </>
        )}
        {page === "usage" && (
          <Table
            headers={[
              "Date",
              "Device",
              "App",
              "Category",
              "Minutes",
              "Share",
              "Change (s)",
            ]}
            rows={rows.map((r) => [
              r.usage_date,
              r.device_id,
              r.app_name,
              r.app_category,
              r.minutes,
              r.share_percent + "%",
              r.change_seconds ?? "—",
            ])}
          />
        )}
        {page === "audit" && (
          <Table
            headers={[
              "Started",
              "Source",
              "Trigger",
              "Scope",
              "Event",
              "Status",
              "Attempt",
              "Result",
              "Seconds",
            ]}
            rows={rows.map((r) => [
              when(r.started_at),
              r.source_type,
              r.trigger_type,
              r.scope_id,
              r.event_type,
              r.status,
              r.attempt_number,
              r.error_message || details(r.counts),
              r.duration?.toFixed(2),
            ])}
          />
        )}
        {page === "raw" && (
          <>
            <section>
              <h2>Upload statement</h2>
              <form
                onSubmit={(e) => {
                  const f = form(e);
                  run(() => api("import", "POST", f));
                }}
              >
                <select name="source">
                  <option value="GPAY_PDF">Google Pay PDF</option>
                  <option value="BANK_PDF">Bank PDF</option>
                  <option value="BANK_CSV">Bank CSV</option>
                </select>
                <input required name="scope" placeholder="Account alias" />
                <input
                  name="password"
                  type="password"
                  placeholder="PDF password (optional)"
                />
                <input required name="file" type="file" accept=".csv,.pdf" />
                <button disabled={busy}>Import</button>
              </form>
            </section>
            <section>
              <h2>Gmail receipts</h2>
              <p>
                Leave both dates empty for incremental sync. Select a range for
                historical backfill.
              </p>
              {cfg.accounts.length ? (
                <form
                  onSubmit={(e) => {
                    const f = form(e);
                    const params = new URLSearchParams();
                    f.forEach((v, k) => {
                      if (v) params.set(k, String(v));
                    });
                    run(async () => {
                      const result = await api("gmail/sync?" + params, "POST");
                      setMessage(details(Object.values(result)[0] as Row));
                      refresh();
                    }, false);
                  }}
                >
                  <select name="email">
                    {cfg.accounts.map((a: string) => (
                      <option key={a}>{a}</option>
                    ))}
                  </select>
                  <label>
                    From <input type="date" name="start" />
                  </label>
                  <label>
                    To <input type="date" name="end" />
                  </label>
                  <button disabled={busy}>Sync Gmail</button>
                </form>
              ) : (
                <button onClick={() => open("settings")}>
                  Connect in Settings
                </button>
              )}
            </section>
            <h2>Source records needing review</h2>
            <Table
              headers={["Date", "Source", "Status", "Reason", "Actions"]}
              rows={rows.map((r) => {
                const path = "raw/" + r.raw_id + "/retry";
                return [
                  when(r.created_at),
                  r.source_type,
                  r.processing_status,
                  r.error_message,
                  <>
                    <button className="link" onClick={() => inspect(r.raw_id)}>
                      Inspect
                    </button>
                    <button
                      className="link"
                      disabled={busy}
                      onClick={() => run(() => api(path, "POST"))}
                    >
                      Retry
                    </button>
                    {r.processing_status === "REVIEW" && (
                      <>
                        <button
                          className="link"
                          onClick={() =>
                            run(() => api(path + "?distinct=true", "POST"))
                          }
                        >
                          Separate payment
                        </button>
                        <button
                          className="link"
                          onClick={() => {
                            const id = prompt("Transaction ID to link");
                            if (id)
                              run(() =>
                                api(
                                  path + "?link=" + encodeURIComponent(id),
                                  "POST",
                                ),
                              );
                          }}
                        >
                          Link
                        </button>
                      </>
                    )}
                  </>,
                ];
              })}
            />
          </>
        )}
        {page === "settings" && (
          <>
            <section>
              <h2>Credentials</h2>
              <form
                onSubmit={(e) => {
                  const f = form(e);
                  e.currentTarget.reset();
                  run(() => api("credentials/" + f.get("key"), "PUT", f));
                }}
              >
                <select name="key">
                  {[
                    "gmail_client_id",
                    "gmail_client_secret",
                    "bank_pdf_password",
                  ].map((k) => (
                    <option key={k}>{k}</option>
                  ))}
                </select>
                <input
                  required
                  type="password"
                  name="value"
                  placeholder="New value"
                />
                <button>Save encrypted</button>
              </form>
              {cfg.credentials.map((k: string) => (
                <p key={k}>
                  {k} · configured{" "}
                  <button
                    className="link"
                    onClick={() => {
                      if (confirm("Remove " + k + "?"))
                        run(() =>
                          api("credentials/" + encodeURIComponent(k), "DELETE"),
                        );
                    }}
                  >
                    Remove
                  </button>
                </p>
              ))}
              <button
                className="light"
                onClick={() =>
                  run(async () => {
                    location.assign((await api("oauth/google/url")).url);
                  }, false)
                }
              >
                Connect Google account
              </button>
            </section>
            <section>
              <h2>Configuration · v{cfg.version}</h2>
              <p>
                Set the daily Gmail time and query under gmail. Copy its fields
                into accounts under an email address to override them. Rules run
                in order. Keep category IDs stable and edit the labels. Saving
                changes affects future imports.
              </p>
              {editing?.gmail && (
                <div className="inputs">
                  <label>
                    <input
                      type="checkbox"
                      checked={!!editing.gmail.enabled}
                      onChange={(e) =>
                        updateGmail({ enabled: e.target.checked })
                      }
                    />{" "}
                    Daily Gmail sync
                  </label>
                  <label>
                    Run at{" "}
                    <input
                      type="time"
                      value={editing.gmail.run_time || ""}
                      onChange={(e) =>
                        updateGmail({ run_time: e.target.value })
                      }
                    />{" "}
                    {String(editing.timezone)}
                  </label>
                  <label>
                    Gmail query{" "}
                    <input
                      value={editing.gmail.query || ""}
                      onChange={(e) => updateGmail({ query: e.target.value })}
                    />
                  </label>
                </div>
              )}
              <textarea
                spellCheck={false}
                value={draft}
                onChange={(e) => edit(e.target.value)}
              />
              <button
                disabled={busy}
                onClick={() =>
                  run(() =>
                    api(
                      "settings?version=" + cfg.version,
                      "PUT",
                      JSON.parse(draft),
                    ),
                  )
                }
              >
                Validate and save
              </button>
              <button
                className="light"
                disabled={busy}
                onClick={() => {
                  if (
                    confirm(
                      "Apply the saved rules to all historical payments? Manual decisions will be preserved.",
                    )
                  )
                    run(() => api("reclassify", "POST"));
                }}
              >
                Reclassify history
              </button>
            </section>
          </>
        )}
        {page !== "settings" && page !== "overview" && (
          <footer>
            <button
              disabled={!offset || busy}
              onClick={() => setOffset(offset - 100)}
            >
              Previous
            </button>
            Page {offset / 100 + 1}
            <button
              disabled={rows.length < 100 || busy}
              onClick={() => setOffset(offset + 100)}
            >
              Next
            </button>
          </footer>
        )}
      </main>
    </div>
  );
}
