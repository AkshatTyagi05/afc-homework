from __future__ import annotations

SHIPPING_MODES = ("Road LTL", "Dedicated truck", "Installation crew")
WINDOW = 8


def delay_feature_vector(
    quantity: int,
    bom_depth: int,
    component_count: int,
    lead_time_days: int,
    customization: float,
    shipping_mode: str,
    plant_code: str,
) -> list[float]:
    return [
        quantity / 50.0,
        bom_depth / 4.0,
        component_count / 25.0,
        lead_time_days / 21.0,
        float(customization),
        1.0 if shipping_mode == "Road LTL" else 0.0,
        1.0 if shipping_mode == "Dedicated truck" else 0.0,
        1.0 if shipping_mode == "Installation crew" else 0.0,
        1.0 if plant_code == "GN-ECOTECH-12" else 0.0,
    ]


FEATURE_NAMES = [
    "order_qty_norm",
    "bom_depth_norm",
    "component_count_norm",
    "lead_time_norm",
    "customization",
    "mode_road_ltl",
    "mode_dedicated",
    "mode_installation",
    "plant_ecotech_12",
]
