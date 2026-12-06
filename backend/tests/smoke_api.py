"""Exercise a running local API. No real ERP calls are made."""
import json, sys, urllib.request, urllib.error, uuid

BASE = 'http://127.0.0.1:8000'

def request(method, path, body=None, expected=200):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method, headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=120) as response:
            status, payload = response.status, json.load(response)
    except urllib.error.HTTPError as exc:
        status, payload = exc.code, json.load(exc)
    assert status == expected, (path, status, payload)
    return payload

health = request('GET', '/health')
assert health['status'] == 'ok' and not health['live_calls_enabled'] and all(health['models'].values()), health
print('PASS /health:', health)
catalog = request('GET', '/api/v1/catalog/skus')
sku = 'AFC-WS-PANELPRO-1200'; plant = 'GN-ECOTECH-12'
assert sku in [x['sku_code'] for x in catalog['skus']]
assert plant in [p['code'] for p in catalog['plants']]
print('PASS catalog:', len(catalog['skus']), 'finished SKUs;', catalog['data_mode'])
bom = request('GET', f'/api/v1/catalog/skus/{sku}/bom')
assert bom['children'] and any(c['children'] for c in bom['children']), bom
print('PASS multi-level BOM tree')
order = {'sku_code':sku, 'quantity':100, 'plant_code':plant, 'target_delivery_date':'2027-02-01'}
explosion = request('POST', '/api/v1/orders/simulate-bom', order)
assert len(explosion['lines']) and explosion['has_deficit'], explosion
print('PASS explosion:', len(explosion['lines']), 'lines;', explosion['deficit_count'], 'distinct shortages')
forecast = request('POST', '/api/v1/ml/forecast-demand', {'sku_code':sku,'horizon_weeks':8,'include_components':True})
assert len([p for p in forecast['series'] if p['source']=='forecast']) == 8 and forecast['components']
print('PASS TensorFlow forecast:', forecast['metrics'])
risk = request('POST', '/api/v1/ml/predict-dispatch-risk', {'sku_code':sku, 'quantity':100, 'plant_code':plant, 'shipping_mode':'Road LTL', 'lead_time_days':5, 'customization':0.7})
assert 0 <= risk['delay_probability'] <= 1 and risk['risk_tier'] in ('low','medium','high')
print('PASS TensorFlow delay risk:', risk['delay_probability'], risk['risk_tier'])
key = 'smoke-'+uuid.uuid4().hex
sync = {**order, 'customer_name':'Demo Corporate Customer', 'shipping_mode':'Road LTL', 'idempotency_key':key, 'force_error':True}
failed = request('POST', '/api/v1/erp/netsuite/sync-order',sync,409)
assert failed['error']['code']=='netsuite_transient' and failed['error']['details']['retryable']
print('PASS forced transient error:', failed['error']['details']['idempotency_key'])
sync['force_error']=False; sync['retry']=True
success = request('POST', '/api/v1/erp/netsuite/sync-order',sync)
assert success['status']=='succeeded' and success['attempt']==2 and success['response']['called_oracle'] is False
assert set(success['entities'])=={'salesOrder','workOrder','itemFulfillment'}
print('PASS retry with same key:', success['sync_id'], success['entities'])
replay = request('POST', '/api/v1/erp/netsuite/sync-order', sync)
assert replay['sync_id']==success['sync_id']
conflict = request('POST','/api/v1/erp/netsuite/sync-order',{**sync,'quantity':101},409)
assert conflict['error']['code']=='idempotency_conflict'
print('PASS idempotent replay and conflicting key rejection')
logs = request('GET','/api/v1/erp/netsuite/sync-logs')['logs']
assert len([l for l in logs if l['idempotency_key']==key])==2
assert {l['status'] for l in logs if l['idempotency_key']==key}=={'failed','succeeded'}
print('PASS logs: failed and succeeded attempts')
invalid=request('POST','/api/v1/orders/simulate-bom',{**order,'quantity':0},422)
assert invalid['error']['code']=='validation_error'
missing=request('GET','/api/v1/catalog/skus/NONEXISTENT/bom', expected=404)
assert missing['error']['code']=='sku_not_found'
print('PASS validation and unknown SKU')
