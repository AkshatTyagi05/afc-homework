from __future__ import annotations

import hashlib
import json
import uuid
from datetime import date, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import Item, Plant, SyncLog
from app.errors import ApiError

LOCATION_IDS = {
    "GN-ECOTECH-12": "LOC-ECOTECH-12",
    "GN-ECOTECH-II": "LOC-ECOTECH-II",
}
SHIP_METHODS = {
    "Road LTL": "SHIP-ROAD-LTL",
    "Dedicated truck": "SHIP-DEDICATED",
    "Installation crew": "SHIP-INSTALL-CREW",
}


def _loads(raw: str) -> dict:
    if not raw:
        return {}
    return json.loads(raw)


def _diff(local: dict, payload: dict) -> list[dict]:
    sales = payload["salesOrder"]
    line = sales["item"]["items"][0]
    return [
        {
            "field": "customer",
            "local": local["customer_name"],
            "netsuite": sales["entity"]["refName"],
        },
        {
            "field": "sku",
            "local": local["sku_code"],
            "netsuite": line["item"]["refName"],
        },
        {
            "field": "quantity",
            "local": local["quantity"],
            "netsuite": line["quantity"],
        },
        {
            "field": "location",
            "local": local["plant_code"],
            "netsuite": sales["location"]["refName"],
        },
        {
            "field": "shipDate",
            "local": local["target_delivery_date"],
            "netsuite": sales["shipDate"],
        },
        {
            "field": "shipMethod",
            "local": local["shipping_mode"],
            "netsuite": sales["shipMethod"]["refName"],
        },
    ]


def build_payload(
    item: Item,
    plant: Plant,
    quantity: int,
    customer_name: str,
    target_delivery_date: date,
    shipping_mode: str,
    idempotency_key: str,
) -> tuple[dict, dict]:
    location_id = LOCATION_IDS[plant.code]
    ship_id = SHIP_METHODS[shipping_mode]
    external_id = f"AFC-{idempotency_key}"
    rate = round(item.standard_cost, 2)
    local = {
        "customer_name": customer_name,
        "sku_code": item.sku_code,
        "sku_name": item.name,
        "quantity": quantity,
        "plant_code": plant.code,
        "target_delivery_date": target_delivery_date.isoformat(),
        "shipping_mode": shipping_mode,
        "currency": "INR",
        "rate_note": "Illustrative demo cost, not an AFC catalogue price.",
    }
    payload = {
        "salesOrder": {
            "externalId": external_id,
            "entity": {"id": "CUST-AFC-DEMO", "refName": customer_name},
            "subsidiary": {"id": "SUB-AFC-IN", "refName": "AFC System Pvt Ltd"},
            "tranDate": date.today().isoformat(),
            "shipDate": target_delivery_date.isoformat(),
            "location": {"id": location_id, "refName": plant.code},
            "shipMethod": {"id": ship_id, "refName": shipping_mode},
            "currency": {"id": "INR", "refName": "INR"},
            "memo": "SmartBOM demo order. Amounts are illustrative, not catalogue prices.",
            "item": {
                "items": [
                    {
                        "item": {"id": item.sku_code, "refName": item.sku_code},
                        "quantity": quantity,
                        "rate": rate,
                        "description": item.name,
                    }
                ]
            },
        },
        "workOrder": {
            "externalId": f"WO-{external_id}",
            "assemblyItem": {"id": item.sku_code, "refName": item.sku_code},
            "quantity": quantity,
            "location": {"id": location_id, "refName": plant.code},
            "startDate": date.today().isoformat(),
            "endDate": target_delivery_date.isoformat(),
            "memo": "Released from SmartBOM mock connector against the multi-level BOM.",
            "orderStatus": {"id": "B", "refName": "Released"},
        },
        "itemFulfillment": {
            "externalId": f"IF-{external_id}",
            "createdFrom": {"externalId": external_id, "type": "salesOrder"},
            "shipStatus": {"id": "B", "refName": "Packed"},
            "tranDate": target_delivery_date.isoformat(),
            "shipMethod": {"id": ship_id, "refName": shipping_mode},
            "item": {
                "items": [
                    {
                        "item": {"id": item.sku_code, "refName": item.sku_code},
                        "quantity": quantity,
                        "location": {"id": location_id, "refName": plant.code},
                    }
                ]
            },
        },
    }
    return local, payload


def _latest(db: Session, key: str) -> SyncLog | None:
    return db.scalar(
        select(SyncLog).where(SyncLog.idempotency_key == key).order_by(SyncLog.id.desc()).limit(1)
    )


def _record(
    db: Session,
    key: str,
    status: str,
    attempt: int,
    local: dict,
    payload: dict,
    response: dict | None,
    error: str,
) -> SyncLog:
    row = SyncLog(
        idempotency_key=key,
        status=status,
        attempt=attempt,
        entity_types="salesOrder,workOrder,itemFulfillment",
        request_payload=json.dumps(local),
        netsuite_payload=json.dumps(payload),
        response_payload=json.dumps(response or {}),
        error_message=error,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def sync_order(
    db: Session,
    item: Item,
    plant: Plant,
    quantity: int,
    customer_name: str,
    target_delivery_date: date,
    shipping_mode: str,
    idempotency_key: str | None,
    force_error: bool,
    retry: bool,
) -> SyncLog:
    if settings.live_netsuite and not settings.mock_netsuite:
        raise ApiError(
            403,
            "live_netsuite_blocked",
            "LIVE_NETSUITE is set, but this demo never calls Oracle. Set MOCK_NETSUITE=true.",
            {"live_netsuite": True, "called_oracle": False},
        )
    if not settings.mock_netsuite:
        raise ApiError(
            409,
            "connector_disabled",
            "MOCK_NETSUITE is off and no live call is permitted.",
        )

    key = (idempotency_key or str(uuid.uuid4())).strip()
    if not key:
        raise ApiError(422, "invalid_idempotency_key", "Idempotency key cannot be blank.")
    prior = _latest(db, key)
    local, payload = build_payload(
        item, plant, quantity, customer_name, target_delivery_date, shipping_mode, key
    )
    if prior and _loads(prior.request_payload) != local:
        raise ApiError(409, "idempotency_conflict", "This idempotency key is already associated with a different order.", {"idempotency_key": key})
    if prior and prior.status == "succeeded":
        return prior
    if prior and prior.status == "failed" and not retry:
        raise ApiError(409, "retry_required", "Use retry=true to retry the failed sync with the same idempotency key.", {"idempotency_key": key, "retryable": True})
    if retry and (prior is None or prior.status != "failed"):
        raise ApiError(
            400,
            "retry_without_failure",
            "Retry requires a previous failed sync with the same idempotency key.",
            {"idempotency_key": key},
        )

    attempt = (prior.attempt + 1) if prior else 1
    should_fail = force_error and not retry and (prior is None or prior.status != "failed")
    if should_fail:
        fault = {
            "status": 503,
            "title": "Service Unavailable",
            "o:errorDetails": [
                {
                    "detail": (
                        f"Concurrent item fulfillment lock on location {LOCATION_IDS[plant.code]}. "
                        "Retry the request."
                    ),
                    "o:errorCode": "CONCURRENCY_LIMIT_EXCEEDED",
                }
            ],
        }
        row = _record(
            db,
            key,
            "failed",
            attempt,
            local,
            payload,
            fault,
            fault["o:errorDetails"][0]["detail"],
        )
        raise ApiError(
            409,
            "netsuite_transient",
            "Mock NetSuite returned a retryable fault on itemFulfillment.",
            {
                "sync_id": row.id,
                "attempt": row.attempt,
                "retryable": True,
                "idempotency_key": key,
                "error_code": "CONCURRENCY_LIMIT_EXCEEDED",
            },
        )

    digest = hashlib.sha256(key.encode()).hexdigest()[:8].upper()
    response = {
        "mode": "mock",
        "called_oracle": False,
        "salesOrder": {"id": f"SO-{digest}", "externalId": payload["salesOrder"]["externalId"]},
        "workOrder": {"id": f"WO-{digest}", "externalId": payload["workOrder"]["externalId"]},
        "itemFulfillment": {
            "id": f"IF-{digest}",
            "externalId": payload["itemFulfillment"]["externalId"],
        },
    }
    return _record(db, key, "succeeded", attempt, local, payload, response, "")


def log_view(row: SyncLog) -> dict:
    local = _loads(row.request_payload)
    payload = _loads(row.netsuite_payload)
    response = _loads(row.response_payload)
    # SQLite does not store time zones, so the value comes back "naive". We always
    # wrote UTC, so label it as UTC; otherwise browsers show it shifted by the local offset.
    created_at = row.created_at
    if created_at is not None and created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    return {
        "id": row.id,
        "idempotency_key": row.idempotency_key,
        "status": row.status,
        "attempt": row.attempt,
        "entity_types": row.entity_types.split(","),
        "error_message": row.error_message,
        "created_at": created_at,
        "local_order": local,
        "netsuite_payload": payload,
        "response": response or None,
        "diff": _diff(local, payload) if payload else [],
    }
