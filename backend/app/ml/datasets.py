"""Small, local-only CSV adapters. These datasets are proxies, not AFC records."""
from __future__ import annotations

import csv
import math
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

from app.config import KAGGLE_DIR


def csv_candidates(kind: str) -> list[Path]:
    if not KAGGLE_DIR.exists():
        return []
    names = ('superstore',) if kind == 'superstore' else ('dataco', 'data-co', 'supplychain', 'supply_chain')
    return sorted(p for p in KAGGLE_DIR.rglob('*.csv') if any(s in p.name.lower().replace(' ', '') for s in names))


def _rows(path: Path):
    # Kaggle exports are often UTF-8 with BOM or Windows-1252.
    for encoding in ('utf-8-sig', 'cp1252'):
        try:
            with path.open(encoding=encoding, newline='') as f:
                yield from csv.DictReader(f)
            return
        except UnicodeDecodeError:
            continue


def _date(value: str):
    value = (value or '').strip()
    for fmt in ('%m/%d/%Y', '%d/%m/%Y', '%Y-%m-%d', '%m/%d/%y', '%Y-%m-%d %H:%M:%S'):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            pass
    return None


def superstore_weekly():
    """Return category -> Monday -> quantities and accepted-row count per file."""
    totals, sources = defaultdict(lambda: defaultdict(float)), []
    for path in csv_candidates('superstore'):
        count = 0
        for row in _rows(path):
            if (row.get('Category') or '').strip().lower() != 'furniture':
                continue
            category = (row.get('Sub-Category') or row.get('Sub Category') or '').strip().lower()
            if category not in ('chairs', 'tables', 'bookcases', 'furnishings'):
                continue
            dt = _date(row.get('Order Date', ''))
            try:
                qty = float(row.get('Quantity', ''))
            except (ValueError, TypeError):
                continue
            if dt is None or not math.isfinite(qty) or qty <= 0 or qty > 10000:
                continue
            totals[category][dt - timedelta(days=dt.weekday())] += qty
            count += 1
        sources.append((path, count))
    return totals, sources


def dataco_records():
    """Adapt observed labels/quantities/lead times; unavailable AFC inputs are proxies."""
    records, sources = [], []
    mode_map = {'standard class': 'Road LTL', 'second class': 'Road LTL',
                'first class': 'Dedicated truck', 'same day': 'Dedicated truck'}
    for path in csv_candidates('dataco'):
        count = 0
        for row in _rows(path):
            try:
                label = int(float(row.get('Late_delivery_risk', '')))
                lead = int(float(row.get('Days for shipment (scheduled)', '')))
                qty = int(float(row.get('Order Item Quantity', '')))
            except (TypeError, ValueError, OverflowError):
                continue
            mode = mode_map.get((row.get('Shipping Mode') or '').strip().lower())
            if label not in (0, 1) or lead < 1 or qty < 1 or not mode:
                continue
            records.append((min(qty, 500), 2, 8, min(lead, 60), 0.25, mode, 'GN-ECOTECH-12', label))
            count += 1
        sources.append((path, count))
    return records, sources
