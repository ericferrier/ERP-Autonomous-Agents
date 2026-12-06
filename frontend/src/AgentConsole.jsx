import { useEffect, useState } from "react";
import { requestJson } from "./api.js";

const EXAMPLES = [
  "Create a PO for 50 units of SKU-9234 from vendor ACME at $12.50/unit",
  "Create a PO for 50 units of SKU-9234 from vendor ACME at $12.50/unit, submit it, receive 20 units, record invoice INV-100 for $625 and match it",
  "Create a PO for 10 units of SKU-1001 from vendor Legacy Vendor at $4/unit",
];

const STATUS_LABELS = {
  awaiting_approval: "Awaiting approval",
  completed: "Completed",
  failed: "Failed",
  rejected: "Rejected",
  invalid_plan: "Plan not executable",
};

function summarize(result) {
  if (!result) return "";
  if (result.gl_entries) {
    return `Invoice #${result.invoice.id} ${result.invoice.status} · debit $${result.total_debit} / credit $${result.total_credit}`;
  }
  if (result.match) {
    const pending = result.match.partial_receipt_pending ? " · partial receipt pending" : "";
    return `Invoice #${result.invoice.id} ${result.invoice.status}${pending}`;
  }
  if (result.invoice_number) {
    return `Invoice #${result.id} (${result.invoice_number}) ${result.status} · $${result.amount}`;
  }
  if (result.line_items) {
    return `PO #${result.id} ${result.status} · received $${result.received_value} of $${result.ordered_value}`;
  }
  return "";
}

function PlanCard({ run }) {
  const { plan } = run;
  return (
    <div className="panel">
      <div className="panel-head">
        <h2>
          Plan v{run.plan_version}
          {run.plan_version > 1 && <span className="pill warn">Recovery plan</span>}
        </h2>
        <span className="pill">{plan.source === "llm" ? "OpenAI planner" : "Rule-based parser"}</span>
      </div>
      {plan.summary && <p className="muted">{plan.summary}</p>}
      {plan.notes.map((note) => (
        <p className="note" key={note}>
          {note}
        </p>
      ))}
      {plan.steps.length > 0 && (
        <ol className="steps">
          {plan.steps.map((step) => (
            <li key={step.number}>
              <span>{step.description}</span>
              {step.high_impact && <span className="pill danger">Posts GL entries</span>}
            </li>
          ))}
        </ol>
      )}
      {plan.issues.length > 0 && (
        <div className="message error" role="alert">
          <strong>This plan cannot be executed:</strong>
          <ul>
            {plan.issues.map((issue) => (
              <li key={issue}>{issue}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

function ExecutionLog({ run }) {
  if (run.executed.length === 0) return null;
  return (
    <div className="panel">
      <h2>Execution</h2>
      <ol className="log">
        {run.executed.map((record) => (
          <li key={`${record.round}-${record.step}`} className={record.status}>
            <span className="mark">{record.status === "succeeded" ? "✓" : "✕"}</span>
            <div>
              <div>
                {run.plan_version > 1 && <span className="muted">Round {record.round} · </span>}
                {record.description}
              </div>
              <div className="muted">
                {record.status === "succeeded"
                  ? summarize(record.result)
                  : `${record.error.code}: ${record.error.message}`}
              </div>
            </div>
          </li>
        ))}
      </ol>
    </div>
  );
}

export default function AgentConsole() {
  const [instruction, setInstruction] = useState(EXAMPLES[0]);
  const [run, setRun] = useState(null);
  const [approved, setApproved] = useState(false);
  const [busy, setBusy] = useState("");
  const [requestError, setRequestError] = useState("");

  useEffect(() => {
    setApproved(false);
  }, [run?.run_id, run?.plan_version]);

  async function call(label, action) {
    setBusy(label);
    setRequestError("");
    try {
      setRun(await action());
    } catch (error) {
      setRequestError(error.code ? `${error.code}: ${error.message}` : error.message);
    } finally {
      setBusy("");
    }
  }

  function plan(event) {
    event.preventDefault();
    call("plan", () =>
      requestJson("/agent/runs", { method: "POST", body: { instruction: instruction.trim() } }),
    );
  }

  function decide(isApproved) {
    call(isApproved ? "execute" : "reject", () =>
      requestJson(`/agent/runs/${run.run_id}/decision`, {
        method: "POST",
        body: { approved: isApproved, plan_version: run.plan_version },
      }),
    );
  }

  const stepCount = run?.plan?.steps.length ?? 0;

  return (
    <section className="card">
      <form onSubmit={plan}>
        <label className="field-label" htmlFor="instruction">
          Instruction
        </label>
        <textarea
          id="instruction"
          rows={3}
          maxLength={1000}
          value={instruction}
          onChange={(event) => setInstruction(event.target.value)}
          placeholder={EXAMPLES[0]}
        />
        <div className="examples">
          {EXAMPLES.map((example, index) => (
            <button
              type="button"
              className="chip"
              key={example}
              onClick={() => setInstruction(example)}
              title={example}
            >
              Example {index + 1}
            </button>
          ))}
        </div>
        <button type="submit" disabled={Boolean(busy) || !instruction.trim()}>
          {busy === "plan" ? "Planning..." : "Plan"}
        </button>
      </form>

      {requestError && (
        <div className="message error" role="alert">
          {requestError}
        </div>
      )}

      {run && (
        <div className="run" aria-live="polite">
          <div className="run-head">
            <span className={`pill status-${run.status}`}>{STATUS_LABELS[run.status] ?? run.status}</span>
            <code className="muted">run {run.run_id.slice(0, 8)}</code>
          </div>

          {run.error && (
            <div className="message error" role="alert">
              <strong>
                Step {run.error.step} failed — {run.error.code}
              </strong>
              <div>{run.error.message}</div>
            </div>
          )}
          {run.recovery && (
            <div className="message info">
              <strong>Error agent ({run.recovery.source === "llm" ? "OpenAI" : "rules"}):</strong>{" "}
              {run.recovery.explanation}
            </div>
          )}

          {run.plan && <PlanCard run={run} />}

          {run.awaiting_approval && (
            <div className="panel approval">
              <label className="checkbox">
                <input
                  type="checkbox"
                  checked={approved}
                  onChange={(event) => setApproved(event.target.checked)}
                />
                <span>
                  I have reviewed plan v{run.plan_version} and approve executing{" "}
                  {stepCount === 1 ? "this step" : `these ${stepCount} steps`}.
                </span>
              </label>
              <div className="actions">
                <button onClick={() => decide(true)} disabled={!approved || Boolean(busy)}>
                  {busy === "execute" ? "Executing..." : "Execute plan"}
                </button>
                <button className="secondary" onClick={() => decide(false)} disabled={Boolean(busy)}>
                  {busy === "reject" ? "Rejecting..." : "Reject"}
                </button>
              </div>
            </div>
          )}

          <ExecutionLog run={run} />
        </div>
      )}
    </section>
  );
}
