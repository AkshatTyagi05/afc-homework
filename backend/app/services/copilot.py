"""Deterministic, read-only operational question parser; never executes arbitrary SQL."""
from __future__ import annotations
import re
from datetime import date
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.db.models import Item


def parse_question(db: Session, question: str) -> dict:
    text = question.strip()
    if not text or len(text) > 2000:
        return {'intent':'unsupported', 'reason':'Enter an operational question of at most 2,000 characters.'}
    lower = text.lower()
    if ('work order' in lower or 'work orders' in lower) and ('block' in lower or 'seat' in lower):
        return {'intent': 'blocked_work_orders', 'plant': 'UNIT-2-GN-SEATING' if ('unit 2' in lower or 'unit-2' in lower or 'seating' in lower) else None}
    if not any(word in lower for word in ('stock', 'shortage', 'material', 'deficit')):
        return {'intent':'unsupported', 'reason':'Supported questions concern projected material shortages or blocked work orders.'}
    items = db.scalars(select(Item).where(Item.item_type == 'finished').order_by(Item.sku_code)).all()
    matches = []
    for item in items:
        if item.sku_code.lower() in lower or item.name.lower() in lower:
            matches.append(item)
        elif item.line.lower() in lower and len(item.line) >= 4:
            matches.append(item)
    # Do not guess when the phrase matches several distinct catalog SKUs.
    matches = list({item.sku_code: item for item in matches}.values())
    qty_match = re.search(r'\b([1-9][0-9,]*)\s*[- ]?\s*(?:units?|pieces?|chairs?|workstations?|desks?|tables?|lockers?)\b', lower)
    if not qty_match:
        qty_match = re.search(r'\b(?:order|quantity|qty)\s*(?:of|:|=)?\s*([1-9][0-9,]*)\b', lower)
    if len(matches)!=1 or not qty_match:
        return {'intent':'clarify','reason':'Specify one exact catalog SKU and an order quantity, for example: 1200 units of AFC-WS-PANELPRO-1200.'}
    quantity = int(qty_match.group(1).replace(',', ''))
    if quantity > 10000:
        return {'intent':'clarify','reason':'The local simulator accepts at most 10,000 units per line.'}
    explicit = re.search(r'\b(20\d{2}-\d{2}-\d{2})\b', text)
    if explicit:
        try: target = date.fromisoformat(explicit.group(1))
        except ValueError: return {'intent':'clarify','reason':'The installation date is not a valid ISO date.'}
        assumption = None
    elif 'next month' in lower:
        today = date.today()
        target = date(today.year + (today.month == 12), today.month % 12 + 1, 15)
        assumption = 'No exact installation date was provided; the 15th of next month is a planning assumption.'
    else:
        return {'intent':'clarify','reason':'Specify an installation date as YYYY-MM-DD or say next month.'}
    return {'intent':'material_shortages','sku':matches[0].sku_code,'quantity':quantity,'installation_date':target.isoformat(),'date_assumption':assumption}


def answer_question(db: Session, question: str) -> dict:
    parsed = parse_question(db, question)
    base = {'intent': parsed['intent'], 'answer': '', 'citations': [], 'assumptions': [], 'recommendations': []}
    if parsed['intent'] in ('unsupported', 'clarify'):
        base['answer'] = parsed['reason']
        return base
    if parsed['intent'] == 'blocked_work_orders':
        return blocked_orders(db, parsed['plant'])
    from app.services.mrp_engine import simulate_mrp
    request = {'project_name': 'Copilot what-if (not an order)',
               'installation_date': parsed['installation_date'],
               'zones': [{'name': 'Proposed site', 'site_ready': False,
                          'items': [{'sku_code': parsed['sku'], 'quantity': parsed['quantity'], 'finish': None, 'dimensions': None}]}]}
    try:
        plan = simulate_mrp(db, request)
    except ValueError as exc:
        base['answer'] = f'Unable to calculate a plan: {exc}'
        return base
    shortages = [m for m in plan.get('materials', []) if m.get('net_required',0) > 0]
    base['answer'] = (f"For {parsed['quantity']} × {parsed['sku']} at installation {parsed['installation_date']}, "
                      f"{len(shortages)} materials have positive net requirements including safety stock. "
                      + ('; '.join(f"{m['sku_code']}: {m['net_required']} {m['uom']}" for m in shortages) if shortages else 'No positive net requirement is predicted by the current demo data.'))
    base['citations'] = [{'source':'MRP simulation; local items/BOM/inventory/configuration',
                          'sku_code':m['sku_code'], 'gross_required':m['gross_required'],
                          'on_hand':m['on_hand'], 'allocated':m['allocated'],
                          'safety_stock':m['safety_stock'], 'net_required':m['net_required'], 'uom':m['uom']} for m in shortages]
    base['assumptions'] = ([parsed['date_assumption']] if parsed.get('date_assumption') else []) + plan.get('assumptions', [])
    base['assumptions'].append('What-if only: no order, inventory reservation or purchase was created; site readiness was not asserted.')
    if shortages:
        base['recommendations'].append('Review the simulated purchase orders, vendor lead times and safety stock with a planner before accepting the order.')
    base['recommendations'].append('Verify inventory, routing and site readiness against actual plant records; demo seed data is illustrative.')
    return base


def blocked_orders(db: Session, plant: str | None) -> dict:
    # ERP adapter owns the mock records; never substitute a fabricated answer.
    return {'intent':'blocked_work_orders', 'answer':'Blocked-work-order lookup is unavailable until mock ERP work-order records are connected.',
            'citations':[], 'assumptions':['Only locally simulated ERP records can be queried; no live NetSuite connection exists.'], 'recommendations':['Inspect the mock ERP audit console.']}
