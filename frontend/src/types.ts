export type Shipping = 'Road LTL' | 'Dedicated truck' | 'Installation crew';
export interface Catalog { plants: {code: string; name: string; city: string}[]; skus: {sku_code: string; name: string; item_type: string}[]; data_mode: string }
export interface Order { sku_code: string; quantity: number; plant_code: string; target_delivery_date: string }
export interface BomLine { level: number; parent_sku: string; sku_code: string; name: string; item_type: string; uom: string; qty_per: number; required_qty: number; total_required: number; on_hand: number; allocated: number; available: number; deficit: number }
export interface Bom { sku_code: string; sku_name: string; quantity: number; plant_name: string; plant_code: string; target_delivery_date: string; lines: BomLine[]; deficit_count: number; has_deficit: boolean }
export interface Forecast { sku_name: string; horizon_weeks: number; metrics: Record<string, unknown>; data_note: string; series: { week_start: string; quantity: number; source: 'history' | 'forecast' }[]; components: {sku_code: string; name: string; uom: string; qty_per_parent: number; total_forecast_qty: number}[] }
export interface Risk { delay_probability: number; risk_tier: 'low' | 'medium' | 'high'; features_used: Record<string, unknown>; model_metrics: Record<string, unknown> }
export interface SyncRequest extends Order { customer_name: string; shipping_mode: Shipping; idempotency_key: string; force_error: boolean; retry: boolean }
export interface Diff { field: string; local: unknown; netsuite: unknown }
export interface SyncLog { id: number; idempotency_key: string; status: string; attempt: number; entity_types: string[]; error_message: string; created_at: string; local_order: Record<string, unknown>; netsuite_payload: Record<string, unknown>; response: Record<string, unknown> | null; diff: Diff[] }
