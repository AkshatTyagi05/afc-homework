"""Pytest-compatible unittest tests: no production database or network required."""
import unittest
from datetime import date, datetime
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.db.session import get_db
from app.db.models import Base, BomLine, Inventory, Item, Plant
from app.db.enterprise_models import CapacityReservation, ItemPolicy, RoutingStep, TelemetryLog, WorkCenter
from app.services.mrp_engine import simulate_mrp, overview
from app.api.v1.routes.enterprise_mrp import MRPRequest, mrp_simulate, router


class MRPTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite:///:memory:', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()
        self.p1 = Plant(code='P1', name='Example 1', city='Demo')
        self.p2 = Plant(code='P2', name='Example 2', city='Demo')
        self.root = Item(sku_code='FIN', name='Finished', category='test', line='test', item_type='finished', uom='ea', standard_cost=1)
        self.sub = Item(sku_code='SUB', name='Assembly', category='test', line='test', item_type='assembly', uom='ea', standard_cost=1)
        self.raw = Item(sku_code='KIT', name='Kit', category='test', line='test', item_type='raw', uom='set', standard_cost=1)
        self.db.add_all([self.p1, self.p2, self.root, self.sub, self.raw]); self.db.flush()
        self.c1 = WorkCenter(plant_id=self.p1.id, code='A', name='Assembly', capacity_hours_per_day=2)
        self.c2 = WorkCenter(plant_id=self.p2.id, code='B', name='Components', capacity_hours_per_day=2)
        self.db.add_all([self.c1, self.c2]); self.db.flush()
        self.db.add_all([
            BomLine(parent_item_id=self.root.id, component_item_id=self.sub.id, qty_per=1),
            BomLine(parent_item_id=self.root.id, component_item_id=self.raw.id, qty_per=2),
            BomLine(parent_item_id=self.sub.id, component_item_id=self.raw.id, qty_per=3),
            Inventory(item_id=self.sub.id, plant_id=self.p1.id, on_hand=1, allocated=0),
            Inventory(item_id=self.raw.id, plant_id=self.p1.id, on_hand=6, allocated=1),
            ItemPolicy(item_id=self.raw.id, safety_stock=1, vendor='Sample', lead_time_days=3, hardware_kit=True),
            RoutingStep(item_id=self.root.id, work_center_id=self.c1.id, sequence=1, hours_per_unit=1, yield_rate=1),
            RoutingStep(item_id=self.sub.id, work_center_id=self.c2.id, sequence=1, hours_per_unit=1, yield_rate=1),
        ]); self.db.commit()
        self.req = {'project_name': 'Example', 'installation_date': '2027-01-20', 'as_of_date': '2027-01-01',
                    'zones': [{'name': 'A', 'site_ready': True, 'items': [{'sku_code': 'FIN', 'quantity': 1}]},
                              {'name': 'B', 'site_ready': False, 'items': [{'sku_code': 'FIN', 'quantity': 1}]}]}

    def tearDown(self):
        self.db.close(); self.engine.dispose()

    def sim(self):
        return simulate_mrp(self.db, self.req)

    def test_multilevel_nets_assembly_before_explosion_and_stock_once(self):
        r = self.sim(); materials = {m['sku_code']: m for m in r['materials']}
        self.assertEqual(materials['FIN']['gross_required'], 2)
        self.assertEqual(materials['SUB']['net_required'], 1)
        self.assertEqual(materials['KIT']['gross_required'], 7)
        self.assertEqual(materials['KIT']['available'], 4)
        self.assertEqual(materials['KIT']['net_required'], 3)
        self.assertEqual(len(r['purchase_orders']), 1)
        self.assertEqual(r['purchase_orders'][0]['quantity'], 3)
        self.assertIn('hardware_kit_shortage', r['zones'][0]['blocking_reasons'])
        self.assertIn('site_not_ready', r['zones'][1]['blocking_reasons'])

    def test_backward_schedule_and_reservation_on_two_plants(self):
        self.db.add(CapacityReservation(work_center_id=self.c1.id, day=date(2027,1,19), hours=1)); self.db.commit()
        r = self.sim(); ops = {o['sku_code']: o for o in r['operations']}
        self.assertEqual((ops['FIN']['start_date'], ops['FIN']['end_date']), ('2027-01-18','2027-01-19'))
        self.assertEqual((ops['SUB']['start_date'], ops['SUB']['end_date']), ('2027-01-17','2027-01-17'))
        self.assertEqual(ops['FIN']['plant_code'], 'P1'); self.assertEqual(ops['SUB']['plant_code'], 'P2')
        self.assertEqual(r['purchase_orders'][0]['required_date'], '2027-01-17')
        self.assertEqual(r['purchase_orders'][0]['order_date'], '2027-01-14')

    def test_yield_compounds_and_stock_not_negative(self):
        step = self.db.scalar(select(RoutingStep).where(RoutingStep.item_id == self.root.id))
        step.yield_rate = 0.5
        inv = self.db.scalar(select(Inventory).where(Inventory.item_id == self.raw.id)); inv.allocated = 20
        self.db.commit(); r = self.sim(); materials = {m['sku_code']: m for m in r['materials']}
        self.assertEqual(materials['SUB']['gross_required'], 4)
        self.assertEqual(materials['KIT']['gross_required'], 17)
        self.assertEqual(materials['KIT']['available'], 0)
        self.assertEqual(materials['KIT']['net_required'], 17)

    def test_fresh_telemetry_derates_and_provenance(self):
        self.db.add(TelemetryLog(work_center_id=self.c1.id, observed_at=datetime(2026,12,31,12), anomaly=True,
                                 capacity_factor=0.5, source='model heuristic', is_simulated=True, model_version='v1'))
        self.db.commit(); op = next(o for o in self.sim()['operations'] if o['sku_code'] == 'FIN')
        self.assertEqual(op['start_date'], '2027-01-18')
        self.assertEqual(op['telemetry_status'], 'anomaly')
        self.assertEqual(op['telemetry']['age_days'], 1)
        self.assertTrue(op['telemetry']['is_simulated'])
        self.assertEqual(op['capacity_factor'], 0.5)
        self.assertIn('heuristic', op['telemetry']['factor_kind'])

    def test_stale_and_future_telemetry_never_healthy(self):
        self.db.add_all([TelemetryLog(work_center_id=self.c1.id, observed_at=datetime(2026,12,20), anomaly=True, capacity_factor=.2, source='old', is_simulated=False),
                         TelemetryLog(work_center_id=self.c1.id, observed_at=datetime(2027,1,2), anomaly=False, capacity_factor=1, source='future', is_simulated=False)])
        self.db.commit(); op = next(o for o in self.sim()['operations'] if o['sku_code'] == 'FIN')
        self.assertEqual(op['telemetry_status'], 'stale'); self.assertEqual(op['capacity_factor'], 1)
        self.assertEqual(op['telemetry']['source'], 'old')
        self.assertTrue(any(a['code'] == 'telemetry_unknown' for a in self.sim()['alerts']))

    def test_zero_capacity_and_late_po(self):
        self.c1.capacity_hours_per_day = 0
        self.req['as_of_date'] = '2027-01-19'; self.db.commit()
        r = self.sim(); op = next(o for o in r['operations'] if o['sku_code'] == 'FIN')
        self.assertIsNone(op['start_date']); self.assertTrue(op['late']); self.assertEqual(op['capacity_shortfall_hours'], 2)
        self.assertTrue(r['purchase_orders'][0]['late']); self.assertTrue(r['zones'][0]['dispatch_blocked'])

    def test_cycle_and_bad_quantity_rejected(self):
        self.db.add(BomLine(parent_item_id=self.sub.id, component_item_id=self.root.id, qty_per=1)); self.db.commit()
        with self.assertRaisesRegex(ValueError, 'cycle'): self.sim()
        self.req['zones'][0]['items'][0]['quantity'] = -1
        with self.assertRaisesRegex(ValueError, 'positive'): self.sim()

    def test_safety_override_and_read_only(self):
        self.req['safety_stock'] = {'KIT': 3}
        before = self.db.scalar(select(Inventory).where(Inventory.item_id == self.raw.id)).allocated
        r = self.sim(); kit = next(m for m in r['materials'] if m['sku_code'] == 'KIT')
        self.assertEqual(kit['available'], 2); self.assertEqual(kit['net_required'], 5)
        self.assertEqual(self.db.scalar(select(Inventory).where(Inventory.item_id == self.raw.id)).allocated, before)
        self.assertEqual(len(overview(self.db, date(2027,1,1))['plants']), 2)

    def test_phased_dates_offsets_and_large_order(self):
        self.req.update(transit_days=2, installation_days=1, qa_days=2, as_of_date='2023-01-01')
        self.req['zones'][0]['items'][0]['quantity'] = 500
        self.req['zones'][1]['items'][0]['quantity'] = 100
        self.req['zones'][1]['installation_date'] = '2027-01-25'
        r = self.sim()
        self.assertEqual((r['zones'][0]['dispatch_date'], r['zones'][0]['production_required_date']), ('2027-01-17','2027-01-15'))
        self.assertEqual((r['zones'][1]['dispatch_date'], r['zones'][1]['production_required_date']), ('2027-01-22','2027-01-20'))
        op = next(x for x in r['operations'] if x['sku_code'] == 'FIN')
        self.assertEqual(op['quantity'], 600)
        self.assertEqual(op['end_date'], '2027-01-14')
        self.assertAlmostEqual(sum(d['hours'] for d in op['daily_hours']), 600)
        self.assertTrue(all(d['hours'] <= 2 for d in op['daily_hours']))
        self.assertFalse(op['late'])
        self.assertEqual(len(r['materials']), 3)
        self.req['qa_days'] = -1
        with self.assertRaisesRegex(ValueError, 'qa_days'): self.sim()

    def test_overview_utilization_requires_evidence(self):
        plant = overview(self.db, date(2027,1,1))['plants'][0]
        self.assertIsNone(plant['work_centers'][0]['capacity_utilization']['utilization_pct'])
        self.db.add(CapacityReservation(work_center_id=self.c1.id, day=date(2027,1,1), hours=1)); self.db.commit()
        result = overview(self.db, date(2027,1,1))
        util = result['plants'][0]['work_centers'][0]['capacity_utilization']
        self.assertEqual((util['reserved_hours'], util['effective_capacity_hours'], util['utilization_pct']), (1,2,50))
        self.assertEqual(util['reservation_count'], 1)
        self.assertIsNone(result['kpis']['on_time_dispatch_rate'])
        self.assertIsNone(result['kpis']['at_risk_project_count'])

    def test_api_contract(self):
        self.assertEqual(router.prefix, '/enterprise')
        response = mrp_simulate(MRPRequest.model_validate(self.req), self.db)
        self.assertTrue({'inputs','materials','operations','purchase_orders','zones','alerts','assumptions'} <= response.keys())
        self.assertEqual({r.path for r in router.routes}, {'/enterprise/overview','/enterprise/mrp/simulate'})
        with self.assertRaises(Exception): MRPRequest.model_validate({**self.req, 'zones': []})

    def test_http_endpoints_and_invalid_input(self):
        app = FastAPI()
        app.include_router(router, prefix='/api/v1')
        app.dependency_overrides[get_db] = lambda: self.db
        with TestClient(app) as client:
            response = client.post('/api/v1/enterprise/mrp/simulate', json=self.req)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['materials'][-1]['sku_code'], 'KIT')
            self.assertEqual(client.get('/api/v1/enterprise/overview?as_of_date=2027-01-01').status_code, 200)
            self.assertEqual(client.post('/api/v1/enterprise/mrp/simulate', json={**self.req, 'zones': []}).status_code, 422)
            bad = {**self.req, 'safety_stock': {'KIT': -1}}
            self.assertEqual(client.post('/api/v1/enterprise/mrp/simulate', json=bad).status_code, 422)

    def test_seed_routes_and_unverified_material_labels(self):
        import enterprise_seed
        self.p1.code = 'GN-ECOTECH-12'; self.p2.code = 'GN-ECOTECH-II'
        def item(sku, category, typ):
            return Item(sku_code=sku, name=sku, category=category, line='sample', item_type=typ, uom='ea', standard_cost=1)
        chair = item('CHAIR', 'Seating', 'finished')
        seat = item('SA-CHAIR-SEAT', 'Components', 'assembly')
        board = item('RM-PRELAM-BOARD', 'Components', 'raw')
        steel = item('RM-CRCA-STEEL', 'Components', 'raw')
        self.db.add_all([chair, seat, board, steel]); self.db.commit()
        original_engine, original_session = enterprise_seed.engine, enterprise_seed.SessionLocal
        enterprise_seed.engine, enterprise_seed.SessionLocal = self.engine, sessionmaker(bind=self.engine)
        try:
            enterprise_seed.seed()
            db = sessionmaker(bind=self.engine)()
            try:
                chair_route = db.scalars(select(RoutingStep).where(RoutingStep.item_id == chair.id).order_by(RoutingStep.sequence)).all()
                seat_route = db.scalars(select(RoutingStep).where(RoutingStep.item_id == seat.id).order_by(RoutingStep.sequence)).all()
                self.assertEqual([db.get(WorkCenter, s.work_center_id).code for s in chair_route], ['U2-GAS-CASTOR', 'U2-BIFMA-QA'])
                self.assertEqual([db.get(WorkCenter, s.work_center_id).code for s in seat_route], ['U2-FOAM', 'U2-UPHOLSTERY'])
                self.assertIn('BWR', db.scalar(select(ItemPolicy).where(ItemPolicy.item_id == board.id)).material_grade_assumption)
                self.assertIn('CRCA', db.scalar(select(ItemPolicy).where(ItemPolicy.item_id == steel.id)).material_grade_assumption)
            finally:
                db.close()
        finally:
            enterprise_seed.engine, enterprise_seed.SessionLocal = original_engine, original_session

    def test_seed_is_additive_and_idempotent(self):
        import enterprise_seed
        self.p1.code = 'GN-ECOTECH-12'; self.p2.code = 'GN-ECOTECH-II'; self.db.commit()
        original_engine, original_session = enterprise_seed.engine, enterprise_seed.SessionLocal
        enterprise_seed.engine, enterprise_seed.SessionLocal = self.engine, sessionmaker(bind=self.engine)
        try:
            enterprise_seed.seed(); enterprise_seed.seed()
            db = sessionmaker(bind=self.engine)()
            try:
                self.assertEqual(len(db.scalars(select(WorkCenter)).all()), 13)
                self.assertEqual({p['unit_code'] for p in overview(db, date(2027,1,1))['plants']}, {'UNIT-1-GN-MAIN', 'UNIT-2-GN-SEATING'})
                self.assertEqual(len(db.scalars(select(RoutingStep)).all()), 2)
                self.assertEqual(len(db.scalars(select(TelemetryLog)).all()), 0)
                self.assertEqual(db.scalar(select(ItemPolicy).where(ItemPolicy.item_id == self.raw.id)).vendor, 'Sample')
            finally:
                db.close()
        finally:
            enterprise_seed.engine, enterprise_seed.SessionLocal = original_engine, original_session


if __name__ == '__main__':
    unittest.main()
