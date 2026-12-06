# P2P decisions and follow-up

The defaults below are provisional and can be revised as the workflows are
implemented and clarified.

## Decisions to confirm

The three defaults below are implemented in `server/service/` and covered by
`server/tests/test_p2p.py`; changing a decision only requires updating that
service and its tests.

- [ ] **Partial receipts:** Allow an invoice to match when its amount is within
  the available received value, even if some PO items remain unreceived. Return
  a `partial_receipt_pending` flag.
- [ ] **GL entry direction:** Follow the challenge's specified debit to AP
  Control and credit to Expense. This is opposite the usual direction for
  recognizing an expense and payable; confirm the intended accounting treatment.
- [ ] **Multiple invoices:** Reserve received value when an invoice is matched
  so matched and approved invoices cannot collectively claim it twice, including
  under concurrent requests. Define when reservations are released if invoice
  cancellation or rejection is added.

## Frontend follow-up

- [x] Add a simple form for natural-language instructions, such as
  `Create a PO for 50 units of SKU-9234 from vendor ACME at $12.50/unit`.
  Decided: Planner (OpenAI, rule-based fallback) → human approval checkbox →
  Executor (same P2P services as the REST API) → Error agent. The Error agent
  explains failures and may propose a recovery plan, which needs a new
  approval; it never writes autonomously. The UI only reports what the server
  confirms.
- [ ] Replace the in-process per-run approval lock with a distributed lock
  (for example Redis) before running more than one API worker.
