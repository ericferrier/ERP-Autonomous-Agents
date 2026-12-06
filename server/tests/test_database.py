import asyncio
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import aiosqlite

from app.db.database import connect_database
from app.db.migrations import initialize_database


class DatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "sqlite.db"

    async def test_migration_seeds_once_and_preserves_existing_data(self) -> None:
        async with aiosqlite.connect(self.path) as database:
            await database.execute(
                "CREATE TABLE app_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            await database.execute(
                "INSERT INTO app_metadata VALUES ('existing', 'preserved')"
            )
            await database.commit()

        await initialize_database(self.path)
        async with connect_database(self.path) as database:
            await database.execute("UPDATE vendors SET name = 'ACME Updated' WHERE name = 'ACME'")
            await database.execute("DELETE FROM skus WHERE sku = 'SKU-1004'")
            await database.commit()

        await initialize_database(self.path)
        async with connect_database(self.path) as database:
            async with database.execute("PRAGMA user_version") as cursor:
                self.assertEqual((await cursor.fetchone())[0], 1)
            async with database.execute("SELECT value FROM app_metadata WHERE key = 'existing'") as cursor:
                self.assertEqual((await cursor.fetchone())[0], "preserved")
            async with database.execute("SELECT name FROM vendors ORDER BY id") as cursor:
                self.assertEqual(
                    [row[0] for row in await cursor.fetchall()],
                    ["ACME Updated", "Northwind Supply", "Legacy Vendor"],
                )
            async with database.execute("SELECT count(*) FROM skus") as cursor:
                self.assertEqual((await cursor.fetchone())[0], 4)

    async def test_concurrent_initialization(self) -> None:
        await asyncio.gather(initialize_database(self.path), initialize_database(self.path))
        async with connect_database(self.path) as database:
            async with database.execute("SELECT count(*) FROM vendors") as cursor:
                self.assertEqual((await cursor.fetchone())[0], 3)
            async with database.execute("SELECT count(*) FROM skus") as cursor:
                self.assertEqual((await cursor.fetchone())[0], 5)

    async def test_invalid_records_are_rejected(self) -> None:
        await initialize_database(self.path)
        async with connect_database(self.path) as database:
            await database.execute(
                "INSERT INTO purchase_orders (id, vendor_id) VALUES (1, 1), (2, 2)"
            )
            await database.execute(
                "INSERT INTO po_line_items "
                "(id, po_id, sku, description, qty_ordered, unit_cost_cents) "
                "VALUES (1, 1, 'SKU-9234', 'Material', 5, 1250)"
            )
            await database.execute(
                "INSERT INTO goods_receipts (id, po_id, received_by) VALUES (1, 2, 'Tester')"
            )
            await database.execute(
                "INSERT INTO invoices (vendor_id, po_id, invoice_number, amount_cents) "
                "VALUES (1, 1, 'INV-1', 6250)"
            )

            invalid_statements = (
                ("INSERT INTO purchase_orders (vendor_id) VALUES (999)", ()),
                ("UPDATE po_line_items SET qty_received = 6 WHERE id = 1", ()),
                ("UPDATE po_line_items SET unit_cost_cents = 12.5 WHERE id = 1", ()),
                ("UPDATE purchase_orders SET status = 'INVALID' WHERE id = 1", ()),
                (
                    "INSERT INTO goods_receipt_lines "
                    "(receipt_id, po_id, po_line_item_id, quantity) VALUES (1, 2, 1, 1)",
                    (),
                ),
                (
                    "INSERT INTO invoices (vendor_id, po_id, invoice_number, amount_cents) "
                    "VALUES (2, 1, 'INV-2', 100)",
                    (),
                ),
                (
                    "INSERT INTO invoices (vendor_id, po_id, invoice_number, amount_cents) "
                    "VALUES (1, 1, 'INV-1', 100)",
                    (),
                ),
                (
                    "INSERT INTO gl_entries (invoice_id, account_code, debit_cents, credit_cents) "
                    "VALUES (1, 'AP', 100, 100)",
                    (),
                ),
            )
            for statement, params in invalid_statements:
                with self.subTest(statement=statement):
                    with self.assertRaises(sqlite3.IntegrityError):
                        await database.execute(statement, params)

    async def test_failed_migration_rolls_back(self) -> None:
        async def broken_migration(database: aiosqlite.Connection) -> None:
            await database.execute("CREATE TABLE incomplete (id INTEGER PRIMARY KEY)")
            raise RuntimeError("migration failed")

        with patch("app.db.migrations.MIGRATIONS", (broken_migration,)):
            with self.assertRaisesRegex(RuntimeError, "migration failed"):
                await initialize_database(self.path)

        async with connect_database(self.path) as database:
            async with database.execute("PRAGMA user_version") as cursor:
                self.assertEqual((await cursor.fetchone())[0], 0)
            async with database.execute(
                "SELECT name FROM sqlite_master WHERE name = 'incomplete'"
            ) as cursor:
                self.assertIsNone(await cursor.fetchone())

        await initialize_database(self.path)

    async def test_newer_schema_is_not_downgraded(self) -> None:
        async with aiosqlite.connect(self.path) as database:
            await database.execute("PRAGMA user_version = 999")
        with self.assertRaisesRegex(RuntimeError, "newer than supported"):
            await initialize_database(self.path)
        async with connect_database(self.path) as database:
            async with database.execute("PRAGMA user_version") as cursor:
                self.assertEqual((await cursor.fetchone())[0], 999)


if __name__ == "__main__":
    unittest.main()
