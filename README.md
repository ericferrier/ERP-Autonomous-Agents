# ERP-Autonomous-Agents
A multi-agent ERP application built with Python and LangGraph, demonstrating autonomous AI agents collaborating across sales, procurement, inventory, finance, and business operations through orchestrated workflows.

The project explores agent orchestration, stateful workflows, tool use, and human-in-the-loop decision-making in a modular ERP-style environment.

Status: Demonstration project. Adapt the modules, integrations,
and workflows to match the capabilities implemented in this
repository.

Project goals
Traditional ERP systems coordinate business data and processes across
departments. This demo explores an agentic approach: dedicated agents
handle domain-specific tasks while a LangGraph workflow coordinates
execution, shared state, handoffs, and review points.

The goal is to demonstrate a practical, extensible architecture---not to
replace a production ERP platform.
Conceptual capabilities
The application can be organized around specialized business agents such
as:
- Sales Agent --- supports order intake, customer requests, and
  sales workflow tasks.
- Procurement Agent --- assists with purchase requests, supplier
  research, and purchasing workflows.
- Inventory Agent --- reasons over stock availability,
  replenishment needs, and inventory movements.
- Finance Agent --- supports invoice review, expense
  categorization, and finance-related workflows.
- Operations Agent --- coordinates cross-functional tasks and
  tracks workflow progress.
- Reporting Agent --- consolidates results and produces
  operational summaries.

LangGraph provides the workflow orchestration layer. A typical execution
flow may look like this:
1. A user submits a business request.
2. A supervisor or routing node identifies the relevant workflow.
3. One or more specialized agents execute domain tasks using approved
   tools.
4. Workflow state is updated and passed between nodes.
5. Validation or human approval is requested when required.
6. The application returns a consolidated result.

### **Test**

Given a natural language instruction like `"Create a PO for 750 units of SKU-8324 from vendor SUPABASE at $8.60/unit and review offer for $5,000 bulk price"`, parse and execute via your own API

## Run

From this directory, start the API, Redis cache, and Vite/React test client:

```sh
docker compose up --build
```

- Frontend: <http://localhost:5173>
- API docs: <http://localhost:8001/docs>
- Dependency health: <http://localhost:8001/api/health>

The API host port defaults to `8001` to avoid conflicts with an existing local
service. Set `API_PORT=8000` before starting Compose to use port `8000` instead.

The frontend health check also confirms that it can reach the API, Redis, SQLite,
and ChromaDB. The development cache endpoints are `GET /api/cache/{key}` and
`PUT /api/cache/{key}` with a JSON body such as
`{"value":"example","ttl_seconds":60}`.

SQLite (`server/app/data/sqlite.db`) and the embedded ChromaDB store
(`server/app/data/chroma/`) persist on the host. Compose mounts the data
directory at `/app/app/data` in the API container. The application creates the
database and Chroma store on first startup; generated data is ignored by Git.
Redis is an ephemeral cache and is not published to the host. Stop the stack with
`docker compose down`; SQLite and ChromaDB data remains on the host.

An earlier version of this stack stored data in `app/data/`. If migrating an
existing installation, stop the API before copying `app/data/app.db` to
`server/app/data/sqlite.db` and `app/data/chroma/` to
`server/app/data/chroma/`. Do not overwrite an existing destination; retain the
old files until the migrated data has been verified.

This is a local development stack, not a production deployment configuration.

## P2P data layer

On API startup, transactional SQLite migrations use `PRAGMA user_version` to
track the schema. The initial migration preserves the existing `app_metadata`
table and seeds three vendors (including active `ACME` and an inactive vendor)
and five SKUs (including `SKU-9234`). Seeds run only when the migration is
first applied, so restarting does not overwrite or recreate edited data.

SQLite stores quantities as whole units and monetary values as integer cents.
The schema includes purchase orders, lines, receipts, receipt lines, invoices,
and GL entries. Enable foreign keys through `app.db.database.connect_database`
for every application connection; cross-row business rules and balanced postings
will be enforced by the P2P services when implemented.

Run the server tests in the API container:

```sh
docker compose exec -T api python -m unittest discover -s tests -v
```

## Server layout

```text
server/
  app/
    main.py        # create_app() factory: lifespan, error handlers, routers
    config.py      # Settings loaded from environment variables
    api/           # Routers, dependencies (settings, Redis, Chroma, SQLite), error handlers
    schemas/       # Pydantic request/response models
    db/            # Connection helper and versioned migrations
  service/         # P2P business logic (framework-independent)
    purchase_order.py  # PO lifecycle and goods receipts
    invoice.py         # Invoice creation and 3-way matching
    ledger.py          # Approval and GL posting
  tests/
```

Services raise `service.errors` exceptions (`NotFoundError` → 404,
`ConflictError` → 409, `BusinessRuleError` → 422). These exceptions and
request-validation failures return a consistent envelope:

```json
{"error": {"code": "validation_error", "message": "The request is invalid.", "details": {"issues": []}}}
```

## P2P API

Interactive docs: http://127.0.0.1:8001/docs. Paths are also proxied through
the frontend at http://127.0.0.1:5173.

| Method | Path                            | Purpose                                                  |
| ------ | ------------------------------- | -------------------------------------------------------- |
| POST   | `/purchase-orders`              | Create a DRAFT PO (active vendor, catalog SKUs)          |
| GET    | `/purchase-orders/{id}`         | PO detail with per-line receipt status and receipts      |
| POST   | `/purchase-orders/{id}/submit`  | DRAFT → SUBMITTED                                        |
| POST   | `/purchase-orders/{id}/receive` | Record a (partial) goods receipt; RECEIVED when complete |
| POST   | `/invoices`                     | Create a PENDING invoice against a submitted PO          |
| GET    | `/invoices/{id}`                | Invoice detail                                           |
| POST   | `/invoices/{id}/match`          | 3-way match against received value                       |
| POST   | `/invoices/{id}/approve`        | Approve a MATCHED invoice and post GL entries            |

Money is accepted as a JSON number or string with at most two decimals and is
returned as an exact decimal string (`"12.50"`). Request bodies reject unknown
fields.

Business rules:

- Inactive vendors cannot receive new POs (`422 vendor_inactive`).
- Receipts cannot exceed the ordered quantity (`422 over_receipt`, with the
  remaining quantity per line).
- Matching rejects an invoice above the received value not already claimed by
  other MATCHED/APPROVED/PAID invoices on the PO
  (`422 amount_exceeds_received_value`). `details.suggested_action` is
  `await_goods_receipt` (retryable) when receipts are still pending, otherwise
  `request_corrected_invoice`. Successful matches report
  `partial_receipt_pending`.
- Only MATCHED invoices can be approved (`409 invoice_not_matched`). Approval
  posts a balanced pair: debit `AP-CONTROL`, credit the vendor's expense
  account (see `TODO.md`).
- Invalid state transitions return `409 invalid_po_status` or
  `409 invalid_invoice_status`.

Example:

```sh
curl -X POST http://127.0.0.1:8001/purchase-orders -H 'content-type: application/json' \
  -d '{"vendor_id": 1, "line_items": [{"sku": "SKU-9234", "qty_ordered": 50, "unit_cost": "12.50"}]}'
```

## P2P agent

The frontend console at <http://localhost:5173> turns an instruction such as
`Create a PO for 50 units of SKU-9234 from vendor ACME at $12.50/unit` into a
plan, waits for human approval, and executes it.

```text
instruction → Planner → [approval checkbox] → Executor → done
                 ↑                               │ failure
                 └──── recovery plan ← Error agent
```

- **Planner** (`server/agent/llm.py`) asks OpenAI for a typed plan. If no key is
  set or the call fails, it falls back to the rule-based parser
  (`server/agent/rules.py`). Every plan is validated against the vendor and SKU
  catalog before it can be approved.
- **Approval** is a LangGraph interrupt. Nothing is written until the user
  approves the current `plan_version`. Steps that post GL entries are flagged.
- **Executor** (`server/agent/executor.py`) runs each step through the same
  services as the REST API. Each step commits on its own, and the first failure
  stops the run.
- **Error agent** explains the failure and may propose a recovery plan, which
  needs a fresh approval. It never writes on its own; it gets at most 2
  recovery rounds.

| Method | Path                            | Purpose                                        |
| ------ | ------------------------------- | ---------------------------------------------- |
| `POST` | `/agent/runs`                   | Plan an instruction (`{"instruction": "..."}`) |
| `GET`  | `/agent/runs/{run_id}`          | Read run state                                 |
| `POST` | `/agent/runs/{run_id}/decision` | `{"approved": true, "plan_version": 1}`        |

To enable the LLM, copy `server/.env.example` to `server/.env`, then set
`OPENAI_API_KEY`, and optionally `OPENAI_MODEL` (default `gpt-4.1-mini`).
`server/.env` is ignored by Git and Docker builds. Run state is checkpointed in
`server/app/data/agent_checkpoints.db`. The per-run approval lock is
in-process, so run a single API worker.
