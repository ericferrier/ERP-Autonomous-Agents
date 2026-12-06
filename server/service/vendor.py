"""Vendor and SKU catalog lookups."""

from dataclasses import dataclass

import aiosqlite

from service.errors import BusinessRuleError


@dataclass(frozen=True)
class Vendor:
    id: int
    name: str
    payment_terms: str
    is_active: bool


@dataclass(frozen=True)
class Sku:
    sku: str
    description: str


@dataclass(frozen=True)
class Catalog:
    vendors: tuple[Vendor, ...]
    skus: tuple[Sku, ...]

    def vendor_named(self, name: str) -> Vendor | None:
        wanted = name.strip().casefold()
        return next((vendor for vendor in self.vendors if vendor.name.casefold() == wanted), None)

    def sku(self, code: str) -> Sku | None:
        wanted = code.strip().upper()
        return next((sku for sku in self.skus if sku.sku.upper() == wanted), None)


def _vendor(row: aiosqlite.Row) -> Vendor:
    return Vendor(
        id=row["id"],
        name=row["name"],
        payment_terms=row["payment_terms"],
        is_active=bool(row["is_active"]),
    )


async def load_catalog(database: aiosqlite.Connection) -> Catalog:
    async with database.execute(
        "SELECT id, name, payment_terms, is_active FROM vendors ORDER BY name"
    ) as cursor:
        vendors = tuple(_vendor(row) for row in await cursor.fetchall())
    async with database.execute("SELECT sku, description FROM skus ORDER BY sku") as cursor:
        skus = tuple(Sku(row["sku"], row["description"]) for row in await cursor.fetchall())
    return Catalog(vendors=vendors, skus=skus)


async def find_vendor_by_name(database: aiosqlite.Connection, name: str) -> Vendor:
    async with database.execute(
        "SELECT id, name, payment_terms, is_active FROM vendors WHERE name = ? COLLATE NOCASE",
        (name.strip(),),
    ) as cursor:
        row = await cursor.fetchone()
    if row is None:
        raise BusinessRuleError(
            f"Vendor {name!r} does not exist.",
            code="vendor_not_found",
            details={"vendor_name": name},
        )
    return _vendor(row)
