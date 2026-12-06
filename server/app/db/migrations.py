from pathlib import Path

import aiosqlite

from app.db.database import connect_database


async def migrate_v1(database: aiosqlite.Connection) -> None:
    statements = (
        """
        CREATE TABLE IF NOT EXISTS app_metadata (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE vendors (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL COLLATE NOCASE UNIQUE CHECK (length(trim(name)) > 0),
            payment_terms TEXT NOT NULL CHECK (payment_terms IN ('NET30', 'NET60')),
            is_active INTEGER NOT NULL CHECK (is_active IN (0, 1)),
            expense_account TEXT NOT NULL CHECK (length(trim(expense_account)) > 0)
        ) STRICT
        """,
        """
        CREATE TABLE skus (
            sku TEXT PRIMARY KEY COLLATE NOCASE,
            description TEXT NOT NULL CHECK (length(trim(description)) > 0)
        ) STRICT
        """,
        """
        CREATE TABLE purchase_orders (
            id INTEGER PRIMARY KEY,
            vendor_id INTEGER NOT NULL REFERENCES vendors(id),
            status TEXT NOT NULL DEFAULT 'DRAFT'
                CHECK (status IN ('DRAFT', 'SUBMITTED', 'RECEIVED', 'CLOSED')),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
            UNIQUE (id, vendor_id)
        ) STRICT
        """,
        """
        CREATE TABLE po_line_items (
            id INTEGER PRIMARY KEY,
            po_id INTEGER NOT NULL REFERENCES purchase_orders(id),
            sku TEXT NOT NULL REFERENCES skus(sku),
            description TEXT NOT NULL CHECK (length(trim(description)) > 0),
            qty_ordered INTEGER NOT NULL CHECK (qty_ordered > 0),
            qty_received INTEGER NOT NULL DEFAULT 0
                CHECK (qty_received >= 0 AND qty_received <= qty_ordered),
            unit_cost_cents INTEGER NOT NULL CHECK (unit_cost_cents > 0),
            UNIQUE (id, po_id)
        ) STRICT
        """,
        """
        CREATE TABLE goods_receipts (
            id INTEGER PRIMARY KEY,
            po_id INTEGER NOT NULL REFERENCES purchase_orders(id),
            received_by TEXT NOT NULL CHECK (length(trim(received_by)) > 0),
            received_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
            UNIQUE (id, po_id)
        ) STRICT
        """,
        """
        CREATE TABLE goods_receipt_lines (
            id INTEGER PRIMARY KEY,
            receipt_id INTEGER NOT NULL,
            po_id INTEGER NOT NULL,
            po_line_item_id INTEGER NOT NULL,
            quantity INTEGER NOT NULL CHECK (quantity > 0),
            UNIQUE (receipt_id, po_line_item_id),
            FOREIGN KEY (receipt_id, po_id) REFERENCES goods_receipts(id, po_id),
            FOREIGN KEY (po_line_item_id, po_id) REFERENCES po_line_items(id, po_id)
        ) STRICT
        """,
        """
        CREATE TABLE invoices (
            id INTEGER PRIMARY KEY,
            vendor_id INTEGER NOT NULL,
            po_id INTEGER NOT NULL,
            invoice_number TEXT NOT NULL CHECK (length(trim(invoice_number)) > 0),
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            status TEXT NOT NULL DEFAULT 'PENDING'
                CHECK (status IN ('PENDING', 'MATCHED', 'APPROVED', 'PAID')),
            UNIQUE (vendor_id, invoice_number),
            FOREIGN KEY (po_id, vendor_id) REFERENCES purchase_orders(id, vendor_id)
        ) STRICT
        """,
        """
        CREATE TABLE gl_entries (
            id INTEGER PRIMARY KEY,
            invoice_id INTEGER NOT NULL REFERENCES invoices(id),
            account_code TEXT NOT NULL CHECK (length(trim(account_code)) > 0),
            debit_cents INTEGER NOT NULL DEFAULT 0 CHECK (debit_cents >= 0),
            credit_cents INTEGER NOT NULL DEFAULT 0 CHECK (credit_cents >= 0),
            posted_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
            CHECK ((debit_cents > 0 AND credit_cents = 0)
                OR (credit_cents > 0 AND debit_cents = 0))
        ) STRICT
        """,
        "CREATE INDEX idx_po_vendor ON purchase_orders(vendor_id)",
        "CREATE INDEX idx_po_lines_po ON po_line_items(po_id)",
        "CREATE INDEX idx_receipts_po ON goods_receipts(po_id)",
        "CREATE INDEX idx_receipt_lines_po_line ON goods_receipt_lines(po_line_item_id)",
        "CREATE INDEX idx_invoices_po ON invoices(po_id)",
        "CREATE INDEX idx_gl_entries_invoice ON gl_entries(invoice_id)",
    )
    for statement in statements:
        await database.execute(statement)

    await database.executemany(
        "INSERT INTO vendors (name, payment_terms, is_active, expense_account) "
        "VALUES (?, ?, ?, ?)",
        (
            ("ACME", "NET30", 1, "EXP-MATERIALS"),
            ("Northwind Supply", "NET60", 1, "EXP-SUPPLIES"),
            ("Legacy Vendor", "NET30", 0, "EXP-MATERIALS"),
        ),
    )
    await database.executemany(
        "INSERT INTO skus (sku, description) VALUES (?, ?)",
        (
            ("SKU-9234", "Building material"),
            ("SKU-1001", "Lumber"),
            ("SKU-1002", "Drywall"),
            ("SKU-1003", "Fasteners"),
            ("SKU-1004", "Insulation"),
        ),
    )


MIGRATIONS = (migrate_v1,)


async def initialize_database(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    async with connect_database(path) as database:
        await database.execute("BEGIN IMMEDIATE")
        try:
            async with database.execute("PRAGMA user_version") as cursor:
                row = await cursor.fetchone()
            if row is None:
                raise RuntimeError("Could not read the SQLite schema version")
            version = int(row[0])
            if version > len(MIGRATIONS):
                raise RuntimeError(
                    f"Database schema version {version} is newer than supported "
                    f"version {len(MIGRATIONS)}"
                )
            for index in range(version, len(MIGRATIONS)):
                await MIGRATIONS[index](database)
                await database.execute(f"PRAGMA user_version = {index + 1}")
            await database.commit()
        except BaseException:
            await database.rollback()
            raise
