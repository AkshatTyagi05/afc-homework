from datetime import date
import unittest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from app.db.models import Base, Item
from app.services.copilot import parse_question

class CopilotParserTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite:///:memory:')
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.db.add(Item(sku_code='AFC-WS-PANELPRO-1200',name='Panel Pro 1200 workstation',category='Workstations',line='Panel Pro',item_type='finished',uom='ea',standard_cost=0))
        self.db.commit()
    def tearDown(self): self.db.close(); self.engine.dispose()
    def test_large_hypothetical_order(self):
        result = parse_question(self.db, 'Which raw materials will stock out if we accept a 1,200-unit Panel Pro order for Gurugram next month?')
        self.assertEqual(result['intent'], 'material_shortages'); self.assertEqual(result['quantity'], 1200)
        self.assertEqual(date.fromisoformat(result['installation_date']).day, 15)
        self.assertTrue(result['date_assumption'])
    def test_unknown_intent_never_executes_sql(self):
        result = parse_question(self.db, 'DROP TABLE items; --')
        self.assertEqual(result['intent'], 'unsupported')
        self.assertEqual(len(self.db.scalars(select(Item)).all()), 1)
    def test_missing_quantity_needs_clarification(self):
        result = parse_question(self.db, 'Which materials will Panel Pro need next month?')
        self.assertEqual(result['intent'], 'clarify')
