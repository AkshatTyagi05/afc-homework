"""HTTP smoke test against seeded localhost; writes simulated ERP/telemetry."""
import json, urllib.request, urllib.error, uuid
from datetime import date, timedelta
BASE='http://127.0.0.1:8000/api/v1'
def req(path,body=None,expected=200):
    request=urllib.request.Request(BASE+path,data=None if body is None else json.dumps(body).encode(),headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(request,timeout=120) as r: code=r.status; data=json.load(r)
    except urllib.error.HTTPError as e: code=e.code; data=json.load(e)
    assert code==expected,(path,code,data)
    return data
now=date.today(); d1=now+timedelta(days=365); d2=d1+timedelta(days=14)
project={'project_name':'API smoke - simulated','installation_date':d1.isoformat(),'transit_days':3,'installation_days':2,'qa_days':2,'zones':[
 {'name':'Floor 1','site_ready':True,'installation_date':d1.isoformat(),'items':[{'sku_code':'AFC-WS-PANELPRO-1200','quantity':1200}]},
 {'name':'Floor 2','site_ready':False,'installation_date':d2.isoformat(),'items':[{'sku_code':'AFC-CH-MESH-ERG01','quantity':1500}]}]}
ov=req('/enterprise/overview'); assert len(ov['plants'])==2 and sum(len(p['work_centers']) for p in ov['plants'])==11; print('PASS overview: 2 unit aliases, 11 centers')
plan=req('/enterprise/mrp/simulate',project); assert plan['materials'] and plan['operations'] and plan['purchase_orders']; assert len({z['dispatch_date'] for z in plan['zones']})==2 and plan['zones'][1]['dispatch_blocked']; print('PASS MRP:',len(plan['materials']),'materials,',len(plan['operations']),'operations, phased zones and readiness blocker')
forecast=req('/ml/enterprise-forecast',{'sku_code':'AFC-WS-PANELPRO-1200','plant_code':'GN-ECOTECH-12','horizon_weeks':12}); assert len(forecast['weekly'])==12 and forecast['materials'] and all(w['p10']<=w['p50']<=w['p90'] for w in forecast['weekly']); print('PASS quantile forecast and materials')
risk=req('/ml/enterprise-risk',{'quantity':450,'bom_depth':2,'component_count':11,'lead_time_days':15,'customization':.5,'shipping_mode':'Road LTL','plant_code':'GN-ECOTECH-12'}); assert 0<=risk['delay_probability']<=1 and risk['explanation']['attributions']; print('PASS risk and integrated-gradient attribution')
metrics=req('/ml/metrics'); assert 'roc_auc' in metrics['risk'] and 'coverage_p10_p90' in metrics['forecast']; print('PASS model metrics:',metrics['model_version'])
answer=req('/ai/copilot-query',{'query':'Which raw materials will stock out if we accept a 1,200-unit Panel Pro order for Gurugram next month?'}); assert answer['intent']=='material_shortages' and answer['citations']; print('PASS deterministic copilot, citations:',len(answer['citations']))
key='enterprise-smoke-'+uuid.uuid4().hex
push=req('/enterprise/erp/push-project',{'idempotency_key':key,'project':project}); assert push['sales_order'] and push['work_orders']; replay=req('/enterprise/erp/push-project',{'idempotency_key':key,'project':project}); assert replay['replayed']; req('/enterprise/erp/push-project',{'idempotency_key':key,'project':{**project,'project_name':'different'}},409); print('PASS mock project push and idempotency:',push['status'],len(push['work_orders']),'work orders')
fault=req('/ml/telemetry/inject',{'temperature':60,'vibration':.4,'power':25,'utilization':.7,'fault':'overheat','work_center_code':'U1-CNC-ROUTER'}); assert fault['persisted'] and fault['simulated']; ov2=req('/enterprise/overview'); center=next(w for p in ov2['plants'] for w in p['work_centers'] if w['code']=='U1-CNC-ROUTER'); assert abs(center['capacity_factor']-fault['capacity_factor'])<1e-8; print('PASS fault telemetry persisted and planning factor applied')
webhook=req('/enterprise/erp/webhook-simulate',{'event_id':'smoke-'+uuid.uuid4().hex,'record_type':'workOrder','external_id':'smoke-webhook','payload':{'memo':'simulated test'}}); print('PASS signed mock webhook:',webhook)
req('/webhooks/netsuite',{'event_id':'unsigned','record_type':'workOrder','external_id':'bad','payload':{}},401); print('PASS unsigned webhook rejected')
print('PASS all enterprise HTTP checks')
