"""Read-only, finite-capacity illustrative MRP. Dates are UTC calendar days."""
from __future__ import annotations

import math
from collections import defaultdict, deque
from datetime import date, datetime, time, timedelta, timezone
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.db.models import BomLine, Inventory, Item, Plant
from app.db.enterprise_models import CapacityReservation, ItemPolicy, RoutingStep, TelemetryLog, WorkCenter

UNIT_ALIASES = {
    'GN-ECOTECH-12': ('UNIT-1-GN-MAIN', 'Unit 1 — Main (illustrative mapping)'),
    'GN-ECOTECH-II': ('UNIT-2-GN-SEATING', 'Unit 2 — Seating (illustrative mapping)'),
}

ASSUMPTIONS = [
    'Illustrative unit aliases, machines, rates, yields and planning only; not verified AFC operations, actual capacity, or a capacity guarantee.',
    'BIFMA X5.1 lab QA is an illustrative planning center; the plan does not assert testing, compliance or certification.',
    'BWR and CRCA material grades are configurable unverified labels only, not enforced material-selection, substitution, or certification rules.',
    'Dispatch = zone installation date minus installation and transit calendar-day offsets; production is required by dispatch minus the QA offset. QA offset is an additional buffer, separate from any QA routing operation.',
    'Phased zone milestones are separate, but shared SKU quantities are pooled and planned by the earliest affected zone deadline; this is conservative, not a split-delivery allocation.',
    'All dates are UTC calendar days, including weekends and holidays; operation end dates are inclusive and precede their downstream need date.',
    'Stock is pooled across plants once after existing allocations and safety stock; inter-plant transfer timing is not modeled.',
    'BOM quantities are per input unit; routing yields compound backwards; fractional quantities and hours are allowed.',
    'Existing capacity reservations are counted, but unsaved simulations, unrecorded jobs, maintenance, transfers and supplier confirmations are not.',
    'Finish and dimensions are informational; they do not change recipes or capacity.',
    'Telemetry factors are supplied estimates/heuristics, not measured capacity; stale or absent telemetry uses nominal capacity with unknown status. Fresh factors are held constant across the entire schedule.',
    'Zone kit blocking is conservative and project-wide for shared components; no stock is reserved or allocated to individual zones.',
    'No purchase orders, work orders, allocations or dispatches are created by simulation.',
]


def _number(value, label, positive=False):
    if isinstance(value, bool):
        raise ValueError(f'{label} must be numeric')
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f'{label} must be numeric') from None
    if not math.isfinite(number) or number < 0 or (positive and number == 0):
        raise ValueError(f'{label} must be finite and {"positive" if positive else "nonnegative"}')
    return number


def _date(value, name):
    try:
        return value if isinstance(value, date) and not isinstance(value, datetime) else date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError(f'{name} must be an ISO date') from None


def telemetry_for(db: Session, center: WorkCenter, as_of: date) -> dict:
    end = datetime.combine(as_of + timedelta(days=1), time.min)
    row = db.scalar(select(TelemetryLog).where(TelemetryLog.work_center_id == center.id, TelemetryLog.observed_at < end).order_by(TelemetryLog.observed_at.desc(), TelemetryLog.id.desc()).limit(1))
    if row is None:
        return {'telemetry_status': 'unknown', 'capacity_factor': 1.0, 'telemetry': None}
    age = (as_of - row.observed_at.date()).days
    valid = math.isfinite(row.capacity_factor) and 0 <= row.capacity_factor <= 1
    fresh = age <= 2 and valid
    return {'telemetry_status': ('anomaly' if row.anomaly else 'observed') if fresh else 'stale' if valid else 'invalid',
            'capacity_factor': float(row.capacity_factor) if fresh else 1.0,
            'telemetry': {'observed_at': row.observed_at.isoformat() + 'Z', 'age_days': age, 'anomaly': row.anomaly,
                          'source': row.source, 'is_simulated': row.is_simulated, 'model_version': row.model_version,
                          'factor_kind': 'supplied estimate or heuristic, not measured capacity', 'reported_capacity_factor': row.capacity_factor}}


def overview(db: Session, as_of: date | None = None) -> dict:
    as_of = as_of or datetime.now(timezone.utc).date()
    plants = []
    for plant in db.scalars(select(Plant).order_by(Plant.code)):
        centers = []
        for wc in db.scalars(select(WorkCenter).where(WorkCenter.plant_id == plant.id).order_by(WorkCenter.code)):
            tele = telemetry_for(db, wc, as_of)
            records = list(db.scalars(select(CapacityReservation).where(CapacityReservation.work_center_id == wc.id, CapacityReservation.day == as_of)))
            reserved = sum(_number(row.hours, 'reservation hours') for row in records) if records else None
            effective = _number(wc.capacity_hours_per_day, 'center capacity') * tele['capacity_factor']
            utilization = {'as_of_date': as_of.isoformat(), 'reservation_count': len(records), 'reserved_hours': reserved,
                           'nominal_capacity_hours': wc.capacity_hours_per_day, 'effective_capacity_hours': effective,
                           'utilization_pct': reserved / effective * 100 if reserved is not None and effective > 0 else None,
                           'evidence': 'enterprise_capacity_reservations for this center and date; denominator uses configured capacity and current factor',
                           'capacity_factor_status': tele['telemetry_status']}
            centers.append({'code': wc.code, 'name': wc.name, 'capacity_hours_per_day': wc.capacity_hours_per_day,
                            'capacity_utilization': utilization, **tele})
        alias, label = UNIT_ALIASES.get(plant.code, (None, None))
        plants.append({'code': plant.code, 'name': plant.name, 'city': plant.city, 'unit_code': alias, 'unit_label': label, 'work_centers': centers})
    return {'plants': plants, 'as_of_date': as_of.isoformat(), 'assumptions': ASSUMPTIONS,
            'kpis': {'on_time_dispatch_rate': None, 'at_risk_project_count': None,
                     'evidence': 'No authoritative persisted dispatch or project status records in this MRP extension.'}}


def simulate_mrp(db: Session, request: dict, *, today: date | None = None) -> dict:
    if not isinstance(request, dict):
        raise ValueError('request must be an object')
    project = request.get('project_name')
    if not isinstance(project, str) or not project.strip():
        raise ValueError('project_name must be nonempty')
    due = _date(request.get('installation_date'), 'installation_date')
    as_of = _date(request.get('as_of_date'), 'as_of_date') if request.get('as_of_date') else (today or datetime.now(timezone.utc).date())
    offsets = {}
    for key in ('transit_days', 'installation_days', 'qa_days'):
        value = request.get(key, 0)
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 3650:
            raise ValueError(f'{key} must be an integer from 0 to 3650')
        offsets[key] = value
    safety = request.get('safety_stock', {})
    if not isinstance(safety, dict):
        raise ValueError('safety_stock must be an object')
    safety = {k: _number(v, f'safety_stock.{k}') for k, v in safety.items()}
    zones = request.get('zones')
    if not isinstance(zones, list) or not zones:
        raise ValueError('zones must be a nonempty array')
    items = {i.id: i for i in db.scalars(select(Item))}
    by_sku = {i.sku_code: i for i in items.values()}
    for sku in safety:
        if sku not in by_sku:
            raise ValueError(f'unknown safety stock SKU {sku}')
    demand = defaultdict(float)
    root_deadlines = {}
    zone_roots = []
    normalized_zones = []
    for zone in zones:
        if not isinstance(zone, dict) or not isinstance(zone.get('name'), str) or not zone['name'].strip() or not isinstance(zone.get('site_ready'), bool):
            raise ValueError('each zone requires a name and boolean site_ready')
        zone_due = _date(zone['installation_date'], 'zone installation_date') if zone.get('installation_date') else due
        try:
            dispatch = zone_due - timedelta(days=offsets['installation_days'] + offsets['transit_days'])
            production = dispatch - timedelta(days=offsets['qa_days'])
        except OverflowError:
            raise ValueError('zone dates and offsets fall outside the supported calendar') from None
        lines = zone.get('items')
        if not isinstance(lines, list) or not lines:
            raise ValueError('each zone requires at least one item')
        roots, normalized_lines = set(), []
        for line in lines:
            if not isinstance(line, dict) or line.get('sku_code') not in by_sku:
                raise ValueError(f'unknown SKU {line.get("sku_code") if isinstance(line, dict) else None}')
            item = by_sku[line['sku_code']]
            if item.item_type != 'finished':
                raise ValueError(f'{item.sku_code} is not a finished item')
            qty = _number(line.get('quantity'), 'quantity', True)
            finish, dimensions = line.get('finish'), line.get('dimensions')
            if finish is not None and not isinstance(finish, str):
                raise ValueError('finish must be a string or null')
            if dimensions is not None and not isinstance(dimensions, (dict, str)):
                raise ValueError('dimensions must be an object, string or null')
            demand[item.id] += qty
            root_deadlines[item.id] = min(root_deadlines.get(item.id, production), production)
            roots.add(item.id)
            normalized_lines.append({'sku_code': item.sku_code, 'quantity': qty, 'finish': finish, 'dimensions': dimensions})
        zone_roots.append(roots)
        normalized_zones.append({'name': zone['name'], 'site_ready': zone['site_ready'], 'items': normalized_lines,
                                 'installation_date': zone_due.isoformat(), 'dispatch_date': dispatch.isoformat(),
                                 'production_required_date': production.isoformat()})
    inputs = {'project_name': project, 'installation_date': due.isoformat(), 'as_of_date': as_of.isoformat(), 'zones': normalized_zones, 'safety_stock': safety, **offsets}

    edges = defaultdict(list)
    for edge in db.scalars(select(BomLine)):
        if edge.parent_item_id not in items or edge.component_item_id not in items:
            raise ValueError('BOM references a missing item')
        qty = _number(edge.qty_per, 'BOM quantity', True)
        edges[edge.parent_item_id].append((edge.component_item_id, qty))
    # Traverse only the requested reachable DAG; reject cycles rather than silently undercount.
    reachable, visiting, visited, order = set(), set(), set(), []
    def visit(node):
        if node in visiting:
            raise ValueError(f'BOM cycle at {items[node].sku_code}')
        if node in visited:
            return
        visiting.add(node); reachable.add(node)
        for child, _ in edges[node]:
            visit(child)
        visiting.remove(node); visited.add(node); order.append(node)
    for root in list(demand):
        visit(root)
    order.reverse()
    policies = {p.item_id: p for p in db.scalars(select(ItemPolicy))}
    inventory = defaultdict(lambda: [0.0, 0.0])
    for row in db.scalars(select(Inventory)):
        inventory[row.item_id][0] += _number(row.on_hand, 'on_hand')
        inventory[row.item_id][1] += _number(row.allocated, 'allocated')
    routings = defaultdict(list)
    for step in db.scalars(select(RoutingStep).order_by(RoutingStep.sequence)):
        routings[step.item_id].append(step)
    centers = {w.id: w for w in db.scalars(select(WorkCenter))}
    plants = {p.id: p for p in db.scalars(select(Plant))}
    availability = {i: telemetry_for(db, w, as_of) for i, w in centers.items()}
    reservations = defaultdict(float)
    for row in db.scalars(select(CapacityReservation)):
        reservations[(row.work_center_id, row.day)] += _number(row.hours, 'reservation hours')
    planned = defaultdict(float)
    need_date = dict(root_deadlines)
    materials, operations, purchase_orders, alerts = [], [], [], []
    kit_short = set()
    global_problem = False
    warned_centers = set()
    for node in order:
        gross = demand[node]
        if gross <= 1e-10:
            continue
        item = items[node]
        policy = policies.get(node)
        on_hand, allocated = inventory[node]
        buffer = safety.get(item.sku_code, _number(policy.safety_stock or 0, 'safety stock') if policy else 0)
        available = max(0.0, on_hand - allocated - buffer)
        net = max(0.0, gross - available)
        materials.append({'sku_code': item.sku_code, 'name': item.name, 'item_type': item.item_type, 'uom': item.uom,
                          'material_grade_assumption': policy.material_grade_assumption if policy else None,
                          'gross_required': gross, 'on_hand': on_hand, 'allocated': allocated, 'safety_stock': buffer, 'available': available, 'net_required': net})
        if net <= 1e-10:
            continue
        if policy and policy.hardware_kit:
            kit_short.add(node)
        deadline = need_date.get(node, due)
        steps = routings[node]
        if edges[node] and not steps:
            alerts.append({'code': 'missing_routing', 'severity': 'error', 'message': f'{item.sku_code} has no routing; capacity and timing are unknown.'})
            global_problem = True
        input_qty = net
        # The latest sequence runs first in the backwards calculation.
        for step in reversed(steps):
            wc = centers.get(step.work_center_id)
            if wc is None or wc.plant_id not in plants:
                raise ValueError('routing references a missing work center or plant')
            yield_rate = _number(step.yield_rate, 'yield rate', True)
            if yield_rate > 1:
                raise ValueError('yield rate must not exceed 1')
            input_qty /= yield_rate
            hours = input_qty * _number(step.hours_per_unit, 'hours per unit', True)
            tele = availability[wc.id]
            if tele['telemetry_status'] in ('unknown', 'stale', 'invalid') and wc.id not in warned_centers:
                alerts.append({'code': 'telemetry_unknown', 'severity': 'warning', 'message': f'{wc.code}: telemetry {tele["telemetry_status"]}; nominal capacity assumed, not verified.'})
                warned_centers.add(wc.id)
            capacity = _number(wc.capacity_hours_per_day, 'center capacity') * tele['capacity_factor']
            remain, cursor, chunks = hours, deadline - timedelta(days=1), []
            if capacity > 0:
                for _ in range(3650):
                    free = max(0.0, capacity - reservations[(wc.id, cursor)] - planned[(wc.id, cursor)])
                    use = min(free, remain)
                    if use > 1e-10:
                        chunks.append((cursor, use)); planned[(wc.id, cursor)] += use; remain -= use
                    if remain <= 1e-10:
                        break
                    cursor -= timedelta(days=1)
            impossible = remain > 1e-8
            start = min((d for d, _ in chunks), default=None)
            end = max((d for d, _ in chunks), default=None)
            late = impossible or start is None or start < as_of
            if late:
                global_problem = True
                alerts.append({'code': 'work_order_late' if not impossible else 'capacity_unavailable', 'severity': 'error', 'message': f'{item.sku_code} / {wc.code}: required capacity cannot be met on time.'})
            operations.append({'sku_code': item.sku_code, 'plant_code': plants[wc.plant_id].code, 'work_center': wc.code, 'sequence': step.sequence,
                               'quantity': input_qty, 'hours': hours, 'yield_rate': yield_rate, 'start_date': start.isoformat() if start else None,
                               'end_date': end.isoformat() if end else None, 'late': late, 'capacity_shortfall_hours': max(0.0, remain),
                               'daily_hours': [{'date': d.isoformat(), 'hours': h} for d, h in sorted(chunks)], **tele})
            if start:
                deadline = start
            else:
                global_problem = True
        if edges[node]:
            for child, qty in edges[node]:
                demand[child] += input_qty * qty
                need_date[child] = min(need_date.get(child, deadline), deadline)
        else:
            lead = policy.lead_time_days if policy else None
            vendor = policy.vendor if policy else None
            if lead is None or lead < 0 or not vendor:
                order_date = None
                late = True
                global_problem = True
                alerts.append({'code': 'vendor_unknown', 'severity': 'error', 'message': f'{item.sku_code}: vendor or lead time not configured.'})
            else:
                order_date = deadline - timedelta(days=lead)
                late = order_date < as_of
                if late:
                    global_problem = True
                    alerts.append({'code': 'purchase_order_late', 'severity': 'error', 'message': f'{item.sku_code}: latest order date has passed.'})
            purchase_orders.append({'sku_code': item.sku_code, 'quantity': net, 'vendor': vendor, 'lead_time_days': lead, 'required_date': deadline.isoformat(), 'order_date': order_date.isoformat() if order_date else None, 'late': late})
    result_zones = []
    for z, roots in zip(normalized_zones, zone_roots):
        dependencies = set()
        def collect(n):
            if n in dependencies:
                return
            dependencies.add(n)
            for c, _ in edges[n]:
                collect(c)
        for n in roots:
            collect(n)
        reasons = []
        if _date(z['dispatch_date'], 'dispatch_date') < as_of:
            reasons.append('dispatch_date_past')
            alerts.append({'code': 'dispatch_date_past', 'severity': 'error', 'message': f"{z['name']}: dispatch milestone precedes the planning date."})
        if not z['site_ready']:
            reasons.append('site_not_ready')
        if dependencies & kit_short:
            reasons.append('hardware_kit_shortage')
        if global_problem:
            reasons.append('project_plan_late_or_unverified')
        result_zones.append({'name': z['name'], 'site_ready': z['site_ready'],
                             'installation_date': z['installation_date'], 'dispatch_date': z['dispatch_date'],
                             'production_required_date': z['production_required_date'],
                             'dispatch_blocked': bool(reasons), 'blocking_reasons': reasons})
    if kit_short:
        alerts.append({'code': 'hardware_kit_shortage', 'severity': 'error', 'message': 'Required hardware kit components are short; dispatch is blocked for affected zones.'})
    return {'inputs': inputs, 'materials': materials, 'operations': operations, 'purchase_orders': purchase_orders, 'zones': result_zones, 'alerts': alerts, 'assumptions': ASSUMPTIONS}
