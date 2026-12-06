from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import BomLine, Inventory, Item, Plant
from app.errors import ApiError


def get_item(db: Session, sku_code: str) -> Item:
    item = db.scalar(select(Item).where(Item.sku_code == sku_code))
    if item is None:
        raise ApiError(404, "sku_not_found", f"No item with SKU {sku_code}.", {"sku_code": sku_code})
    return item


def get_plant(db: Session, plant_code: str) -> Plant:
    plant = db.scalar(select(Plant).where(Plant.code == plant_code))
    if plant is None:
        raise ApiError(
            404,
            "plant_not_found",
            f"No plant with code {plant_code}.",
            {"plant_code": plant_code},
        )
    return plant


def child_rows(db: Session, item_id: int) -> list[tuple[Item, float]]:
    rows = db.execute(
        select(Item, BomLine.qty_per)
        .join(BomLine, BomLine.component_item_id == Item.id)
        .where(BomLine.parent_item_id == item_id)
        .order_by(Item.sku_code)
    ).all()
    return [(item, float(qty)) for item, qty in rows]


def bom_tree(db: Session, sku_code: str) -> dict:
    root = get_item(db, sku_code)

    def walk(item: Item, qty_per: float, path: set[str]) -> dict:
        nodes = []
        for child, child_qty in child_rows(db, item.id):
            if child.sku_code in path:
                continue
            nodes.append(walk(child, child_qty, path | {child.sku_code}))
        return {
            "sku_code": item.sku_code,
            "name": item.name,
            "item_type": item.item_type,
            "uom": item.uom,
            "qty_per": qty_per,
            "children": nodes,
        }

    return walk(root, 1.0, {root.sku_code})


def complexity(db: Session, item: Item) -> tuple[int, int]:
    seen: set[str] = set()
    max_depth = 0

    def walk(current: Item, depth: int, path: set[str]) -> None:
        nonlocal max_depth
        kids = child_rows(db, current.id)
        if kids:
            max_depth = max(max_depth, depth)
        for child, _qty in kids:
            if child.sku_code in path:
                continue
            seen.add(child.sku_code)
            walk(child, depth + 1, path | {child.sku_code})

    walk(item, 1, {item.sku_code})
    return max_depth, len(seen)


def leaf_requirements(db: Session, item: Item) -> list[tuple[Item, float]]:
    totals: dict[int, float] = {}
    items: dict[int, Item] = {}

    def walk(current: Item, multiplier: float, path: set[str]) -> None:
        kids = child_rows(db, current.id)
        if not kids:
            totals[current.id] = totals.get(current.id, 0.0) + multiplier
            items[current.id] = current
            return
        for child, qty in kids:
            if child.sku_code in path:
                continue
            walk(child, multiplier * qty, path | {child.sku_code})

    kids = child_rows(db, item.id)
    if not kids:
        return [(item, 1.0)]
    for child, qty in kids:
        walk(child, qty, {item.sku_code, child.sku_code})
    return [(items[item_id], round(qty, 4)) for item_id, qty in sorted(totals.items())]


def explode(db: Session, sku_code: str, quantity: int, plant_code: str) -> tuple[Item, Plant, list[dict]]:
    root = get_item(db, sku_code)
    plant = get_plant(db, plant_code)
    if root.item_type != "finished":
        raise ApiError(
            422,
            "not_a_finished_sku",
            "BOM explosion for an order expects a finished AFC SKU.",
            {"sku_code": sku_code, "item_type": root.item_type},
        )
    lines: list[dict] = []

    def walk(parent: Item, multiplier: float, level: int, path: set[str]) -> None:
        for child, qty_per in child_rows(db, parent.id):
            if child.sku_code in path:
                continue
            required = round(multiplier * qty_per, 3)
            inv = db.scalar(
                select(Inventory).where(
                    Inventory.item_id == child.id,
                    Inventory.plant_id == plant.id,
                )
            )
            on_hand = float(inv.on_hand) if inv else 0.0
            allocated = float(inv.allocated) if inv else 0.0
            available = round(on_hand - allocated, 3)
            deficit = round(max(0.0, required - available), 3)
            lines.append(
                {
                    "level": level,
                    "parent_sku": parent.sku_code,
                    "sku_code": child.sku_code,
                    "name": child.name,
                    "item_type": child.item_type,
                    "uom": child.uom,
                    "qty_per": qty_per,
                    "required_qty": required,
                    "on_hand": on_hand,
                    "allocated": allocated,
                    "available": available,
                    "deficit": deficit,
                }
            )
            walk(child, required, level + 1, path | {child.sku_code})

    walk(root, float(quantity), 1, {root.sku_code})
    # A material may appear under more than one subassembly. Compare stock with
    # gross consolidated requirements, not each path in isolation.
    totals: dict[str, float] = {}
    for line in lines:
        totals[line["sku_code"]] = totals.get(line["sku_code"], 0.0) + line["required_qty"]
    for line in lines:
        line["total_required"] = round(totals[line["sku_code"]], 3)
        line["deficit"] = round(max(0.0, line["total_required"] - line["available"]), 3)
    return root, plant, lines
