"""Train both models after seeding: .venv/bin/python backend/train_models.py"""
import json
from app.db.session import SessionLocal
from app.ml import demand_model, delay_model


def main():
    db=SessionLocal()
    try:
        print('Demand metrics:',json.dumps(demand_model.train(db),sort_keys=True))
        print('Delay metrics:',json.dumps(delay_model.train(),sort_keys=True))
    finally: db.close()

if __name__=='__main__': main()
