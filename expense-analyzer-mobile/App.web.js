import React, { useEffect, useMemo, useRef, useState } from "react";
import { analyzeTransactions } from "./src/localAnalyzer";
import { loadEntries, saveEntries } from "./src/storage";
import "./src/web/dashboard.css";

const categoryColors = [
  "#236b57", "#73a68b", "#d49748", "#5679a3", "#9d6994",
  "#85a552", "#cc7365", "#5a9fa3", "#9c8565", "#7483b8",
  "#bc8093", "#8d9c67", "#459881", "#ba9650",
];
const amountFormat = new Intl.NumberFormat("en", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});
const dateFormat = new Intl.DateTimeFormat("en", {
  day: "numeric",
  month: "short",
  year: "numeric",
  timeZone: "UTC",
});

function todayString() {
  const now = new Date();
  const local = new Date(now.getTime() - now.getTimezoneOffset() * 60000);
  return local.toISOString().slice(0, 10);
}

function formatDate(value) {
  const date = new Date(`${value}T00:00:00Z`);
  return Number.isNaN(date.getTime()) ? value : dateFormat.format(date);
}

function isValidDate(value) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith("0000")) return false;
  const date = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(date.getTime()) && date.toISOString().slice(0, 10) === value;
}

function CategoryChart({ categories, total }) {
  const chartTotal = categories.reduce((sum, { amount }) => sum + amount, 0);
  let position = 0;
  const slices = categories.map(({ amount }, index) => {
    if (amount <= 0) return null;
    const start = position;
    position = Math.min(100, position + amount / chartTotal * 100);
    return `${categoryColors[index % categoryColors.length]} ${start}% ${position}%`;
  }).filter(Boolean);
  const fill = slices.length ? `conic-gradient(${slices.join(", ")})` : undefined;

  return (
    <div className="category-chart">
      <div className="donut" style={{ backgroundImage: fill }}>
        <div className="donut-center">
          <strong>{amountFormat.format(total)}</strong>
          <span>Total spent</span>
        </div>
      </div>
      {categories.length ? (
        <ul className="chart-legend" aria-label="Spending by category">
          {categories.map(({ category, amount }, index) => (
            <li key={category}>
              <span className="category-dot" style={{ backgroundColor: categoryColors[index % categoryColors.length] }} />
              <span>{category}</span>
              <strong>{amountFormat.format(amount)}</strong>
            </li>
          ))}
        </ul>
      ) : (
        <p className="empty-chart">Add an expense to see how your spending breaks down.</p>
      )}
    </div>
  );
}

function WeeklyChart({ weeks }) {
  const maxAmount = weeks.reduce((max, { amount }) => Math.max(max, amount), 0);
  if (!maxAmount) return <p className="empty-chart">Weekly totals will appear after you add expenses.</p>;

  return (
    <ul className="weekly-chart" aria-label="Spending by week">
      {weeks.map(({ year, week, amount }) => (
        <li key={`${year}-${week}`}>
          <span>Week {week}, {year}</span>
          <div className="bar-track" aria-hidden="true">
            <div style={{ width: `${amount / maxAmount * 100}%` }} />
          </div>
          <strong>{amountFormat.format(amount)}</strong>
        </li>
      ))}
    </ul>
  );
}

export default function App() {
  const [entries, setEntries] = useState([]);
  const [ready, setReady] = useState(false);
  const [date, setDate] = useState(todayString);
  const [description, setDescription] = useState("");
  const [amount, setAmount] = useState("");
  const [chart, setChart] = useState("categories");
  const [confirmClear, setConfirmClear] = useState(false);
  const [formError, setFormError] = useState("");
  const [storageError, setStorageError] = useState("");
  const nextId = useRef(1);
  const pendingWrite = useRef(Promise.resolve());
  const descriptionInput = useRef(null);

  useEffect(() => {
    document.documentElement.lang = "en";
    document.title = "Expense Analyzer";
    let active = true;
    loadEntries().then((stored) => {
      if (!active) return;
      setEntries(stored);
      nextId.current = stored.reduce((largest, entry) => Math.max(largest, entry.id || 0), 0) + 1;
      setReady(true);
    });
    return () => { active = false; };
  }, []);

  const report = useMemo(() => analyzeTransactions(entries), [entries]);
  const history = useMemo(
    () => [...entries].sort((a, b) => String(b.date).localeCompare(String(a.date))),
    [entries],
  );

  function updateEntries(updated) {
    setEntries(updated);
    pendingWrite.current = pendingWrite.current.then(async () => {
      const saved = await saveEntries(updated);
      setStorageError(saved ? "" : "Could not save your changes on this device.");
    });
  }

  function addExpense(event) {
    event.preventDefault();
    const value = amount.trim().replace(",", ".");
    const parsedAmount = Number(value);
    if (!description.trim()) {
      setFormError("Enter an expense description.");
      descriptionInput.current.focus();
      return;
    }
    if (!/^(?:\d+(?:\.\d{0,2})?|\.\d{1,2})$/.test(value) || !Number.isFinite(parsedAmount) || parsedAmount <= 0) {
      setFormError("Enter a positive amount with up to two decimal places.");
      return;
    }
    if (!isValidDate(date.trim())) {
      setFormError("Enter a valid date in YYYY-MM-DD format.");
      return;
    }
    const expense = { id: nextId.current++, date: date.trim(), description: description.trim(), amount: parsedAmount };
    updateEntries([expense, ...entries]);
    setDescription("");
    setAmount("");
    setFormError("");
    descriptionInput.current.focus();
  }

  return (
    <div className="expense-app">
      <header className="app-header">
        <div className="app-header-inner">
          <span className="app-mark" aria-hidden="true"><i /><i /><i /></span>
          <span>Expense Analyzer</span>
        </div>
      </header>

      <main className="dashboard">
        <h1>Spending overview</h1>
        <div className="dashboard-grid">
          <div className="dashboard-column">
            <section className="panel report-panel" aria-labelledby="breakdown-heading">
              <div className="panel-heading">
                <h2 id="breakdown-heading">Spending breakdown</h2>
                <div className="chart-options" role="group" aria-label="Chart view">
                  <button type="button" aria-pressed={chart === "categories"} onClick={() => setChart("categories")}>Categories</button>
                  <button type="button" aria-pressed={chart === "weeks"} onClick={() => setChart("weeks")}>Weeks</button>
                </div>
              </div>
              {chart === "categories" ? (
                <CategoryChart categories={report.by_category} total={report.total} />
              ) : (
                <>
                  <p className="weekly-total">Total spent <strong>{amountFormat.format(report.total)}</strong></p>
                  <WeeklyChart weeks={report.by_week} />
                </>
              )}
            </section>

            <section className="panel expenses-panel" aria-labelledby="expenses-heading">
              <div className="panel-heading">
                <h2 id="expenses-heading">Expenses</h2>
                <span className="muted" role="status">{ready ? `${entries.length} ${entries.length === 1 ? "expense" : "expenses"}` : "Loading expenses…"}</span>
              </div>
              {report.transactions.length ? (
                <table className="expense-table">
                  <thead><tr><th scope="col">Description</th><th scope="col">Category</th><th scope="col">Amount</th></tr></thead>
                  <tbody>
                    {report.transactions.map((expense) => (
                      <tr key={expense.id}>
                        <td><strong>{expense.description}</strong><small>{formatDate(expense.date)}</small></td>
                        <td><span className="category-label">{expense.category}</span></td>
                        <td>{amountFormat.format(expense.amount)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                ready && <p className="empty-list">Your expenses will appear here.</p>
              )}
            </section>
          </div>

          <div className="dashboard-column">
            <section className="panel add-panel" aria-labelledby="add-heading">
              <h2 id="add-heading">Add an expense</h2>
              <form onSubmit={addExpense}>
                <label htmlFor="expense-description">Description</label>
                <input id="expense-description" ref={descriptionInput} value={description} onChange={(event) => setDescription(event.target.value)} placeholder="e.g. Grocery shopping" required />
                <div className="form-row">
                  <div>
                    <label htmlFor="expense-amount">Amount</label>
                    <input id="expense-amount" inputMode="decimal" value={amount} onChange={(event) => setAmount(event.target.value)} placeholder="0.00" required />
                  </div>
                  <div>
                    <label htmlFor="expense-date">Date</label>
                    <input id="expense-date" value={date} onChange={(event) => setDate(event.target.value)} placeholder="YYYY-MM-DD" required />
                  </div>
                </div>
                {formError && <p className="form-error" role="alert">{formError}</p>}
                <button type="submit" className="primary-button" disabled={!ready}>
                  <span aria-hidden="true">+</span> Add expense
                </button>
              </form>
              {storageError && <p className="form-error" role="alert">{storageError}</p>}
            </section>

            <section className="panel history-panel" aria-labelledby="history-heading">
              <div className="panel-heading">
                <h2 id="history-heading">History</h2>
                {history.length > 0 && !confirmClear && (
                  <button type="button" className="text-button" onClick={() => setConfirmClear(true)}>Clear history</button>
                )}
              </div>
              {confirmClear && (
                <div className="clear-confirmation">
                  <p>Delete all saved expenses?</p>
                  <div>
                    <button type="button" className="secondary-button" onClick={() => setConfirmClear(false)}>Cancel</button>
                    <button type="button" className="delete-button" onClick={() => { updateEntries([]); setConfirmClear(false); }}>Delete all</button>
                  </div>
                </div>
              )}
              {history.length ? (
                <ul className="history-list">
                  {history.map((expense) => (
                    <li key={expense.id}>
                      <div className="history-description">
                        <strong>{expense.description}</strong>
                        <small>{formatDate(expense.date)}</small>
                      </div>
                      <span>{amountFormat.format(expense.amount)}</span>
                      <button
                        type="button"
                        className="remove-button"
                        aria-label={`Delete ${expense.description}`}
                        onClick={() => {
                          if (history.length === 1) setConfirmClear(false);
                          updateEntries(entries.filter(({ id }) => id !== expense.id));
                        }}
                      ><span aria-hidden="true">×</span></button>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="empty-list">{ready ? "No saved expenses." : "Loading history…"}</p>
              )}
            </section>
          </div>
        </div>
      </main>
    </div>
  );
}
