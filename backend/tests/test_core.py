import unittest
from datetime import date
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from app.db.models import Base, Item, Plant, BomLine, Inventory, SyncLog
from app.services.bom_engine import explode
from app.services.netsuite_connector import sync_order
from app.errors import ApiError

class CoreTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite:///:memory:')
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()
        self.plant = Plant(code='GN-ECOTECH-12', name='Demo', city='Noida')
        self.root = Item(sku_code='FIN', name='Finished', category='test', line='test', item_type='finished', uom='ea', standard_cost=100)
        self.sub = Item(sku_code='SUB', name='Assembly', category='test', line='test', item_type='assembly', uom='ea', standard_cost=10)
        self.raw = Item(sku_code='RAW', name='Fastener', category='test', line='test', item_type='raw', uom='ea', standard_cost=1)
        self.db.add_all([self.plant,self.root,self.sub,self.raw]); self.db.flush()
        self.db.add_all([BomLine(parent_item_id=self.root.id,component_item_id=self.sub.id,qty_per=1), BomLine(parent_item_id=self.root.id,component_item_id=self.raw.id,qty_per=2), BomLine(parent_item_id=self.sub.id,component_item_id=self.raw.id,qty_per=3), Inventory(item_id=self.raw.id,plant_id=self.plant.id,on_hand=6,allocated=0)])
        self.db.commit()
    def tearDown(self):
        self.db.close(); self.engine.dispose()
    def test_consolidated_stock_deficit(self):
        _,_,lines = explode(self.db,'FIN',2,'GN-ECOTECH-12')
        rows = [r for r in lines if r['sku_code'] == 'RAW']
        self.assertEqual([r['required_qty'] for r in rows], [4,6])
        self.assertTrue(all(r['total_required'] == 10 and r['deficit'] == 4 for r in rows))
    def test_retry_and_idempotency(self):
        args = (self.db,self.root,self.plant,2,'Demo Customer',date(2027,1,5),'Road LTL','test-key')
        with self.assertRaises(ApiError) as e: sync_order(*args, True, False)
        self.assertEqual(e.exception.code,'netsuite_transient')
        with self.assertRaises(ApiError) as e: sync_order(*args, False, False)
        self.assertEqual(e.exception.code,'retry_required')
        row = sync_order(*args,False,True)
        self.assertEqual((row.status,row.attempt),('succeeded',2))
        self.assertEqual(sync_order(*args,False,True).id,row.id)
        with self.assertRaises(ApiError) as e: sync_order(self.db,self.root,self.plant,3,'Demo Customer',date(2027,1,5),'Road LTL','test-key',False,False)
        self.assertEqual(e.exception.code,'idempotency_conflict')
        self.assertEqual(len(self.db.scalars(select(SyncLog)).all()),2)

if __name__ == '__main__': unittest.main()
