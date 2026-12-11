"""Reference data loaded from sample_data/*.json (all synthetic and labelled)."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .config import SAMPLE_DIR


@dataclass(frozen=True)
class CatalogItem:
    sku: str
    name: str
    name_roman: str
    name_ur: str
    unit: str                      # kg | litre | dozen | pack | piece
    step: float
    price_pkr: int
    initial_stock: float
    aliases: Tuple[str, ...]
    piece_per_unit: Optional[int] = None
    bare_number_unit: Optional[str] = None

    @property
    def unit_family(self) -> str:
        return {"kg": "mass", "litre": "volume", "dozen": "dozen"}.get(self.unit, "count")


@dataclass(frozen=True)
class Zone:
    zone_id: str
    name: str
    galis: Tuple[int, ...]
    landmarks: Tuple[Tuple[str, Tuple[str, ...]], ...]


@dataclass(frozen=True)
class PricingRule:
    private_trip_fee_pkr: int
    shared_run_base_pkr: int
    shared_per_stop_pkr: int
    round_up_to_pkr: int
    label: str

    def as_dict(self) -> dict:
        return {
            "label": self.label,
            "private_trip_fee_pkr": self.private_trip_fee_pkr,
            "shared_run_base_pkr": self.shared_run_base_pkr,
            "shared_per_stop_pkr": self.shared_per_stop_pkr,
            "round_up_to_pkr": self.round_up_to_pkr,
        }


@dataclass
class Reference:
    catalog: Dict[str, CatalogItem]
    ambiguous_terms: Dict[str, List[str]]
    zones: Dict[str, Zone]
    shop_name: str
    mohalla: str
    first_slot_hour: int
    last_slot_hour: int
    slot_minutes: int
    pricing: PricingRule
    seed_customers: List[dict]
    riders: Dict[str, dict]
    neighbor_messages: List[dict]
    labels: Dict[str, str]

    def zone_for_area(self, area: Optional[str]) -> Optional[str]:
        if not area:
            return None
        m = re.fullmatch(r"Gali (\d+)", area)
        for zone in self.zones.values():
            if m and int(m.group(1)) in zone.galis:
                return zone.zone_id
            if any(area == canonical for canonical, _ in zone.landmarks):
                return zone.zone_id
        return None

    def zone_name(self, zone_id: Optional[str]) -> Optional[str]:
        return self.zones[zone_id].name if zone_id in self.zones else None

    def served_areas_text(self) -> str:
        parts = []
        for zone in self.zones.values():
            if zone.galis:
                parts.append(f"Gali {min(zone.galis)}-{max(zone.galis)}")
            parts.extend(canonical for canonical, _ in zone.landmarks)
        merged = []
        # merge consecutive gali ranges for readability: "Gali 1-6, Gali 7-12" -> "Gali 1-12"
        galis = sorted(g for z in self.zones.values() for g in z.galis)
        if galis and galis == list(range(galis[0], galis[-1] + 1)):
            merged.append(f"Gali {galis[0]}-{galis[-1]}")
            merged.extend(p for p in parts if not p.startswith("Gali "))
            return ", ".join(merged)
        return ", ".join(parts)


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def load_reference(sample_dir: Path = SAMPLE_DIR) -> Reference:
    cat = _read(sample_dir / "catalog.json")
    shop = _read(sample_dir / "shop.json")
    people = _read(sample_dir / "people.json")

    catalog = {}
    for it in cat["items"]:
        catalog[it["sku"]] = CatalogItem(
            sku=it["sku"],
            name=it["name"],
            name_roman=it["name_roman"],
            name_ur=it["name_ur"],
            unit=it["unit"],
            step=float(it["step"]),
            price_pkr=int(it["price_pkr"]),
            initial_stock=float(it["stock"]),
            aliases=tuple(it.get("aliases", [])),
            piece_per_unit=it.get("piece_per_unit"),
            bare_number_unit=it.get("bare_number_unit"),
        )

    zones = {}
    for z in shop["zones"]:
        zones[z["zone_id"]] = Zone(
            zone_id=z["zone_id"],
            name=z["name"],
            galis=tuple(int(g) for g in z.get("galis", [])),
            landmarks=tuple((lm["canonical"], tuple(lm.get("aliases", []))) for lm in z.get("landmarks", [])),
        )

    pr = shop["pricing_rule"]
    pricing = PricingRule(
        private_trip_fee_pkr=int(pr["private_trip_fee_pkr"]),
        shared_run_base_pkr=int(pr["shared_run_base_pkr"]),
        shared_per_stop_pkr=int(pr["shared_per_stop_pkr"]),
        round_up_to_pkr=int(pr.get("round_up_to_pkr", 10)),
        label=pr.get("_label", "SAMPLE PRICING RULE"),
    )

    return Reference(
        catalog=catalog,
        ambiguous_terms={k: list(v) for k, v in cat.get("ambiguous_terms", {}).items()},
        zones=zones,
        shop_name=shop["shop_name"],
        mohalla=shop["mohalla"],
        first_slot_hour=int(shop.get("first_slot_hour", 10)),
        last_slot_hour=int(shop.get("last_slot_hour", 20)),
        slot_minutes=int(shop.get("slot_minutes", 60)),
        pricing=pricing,
        seed_customers=list(people.get("customers", [])),
        riders={r["rider_id"]: r for r in people.get("riders", [])},
        neighbor_messages=list(people.get("seeded_neighbors", {}).get("messages", [])),
        labels={
            "catalog": cat.get("_label", ""),
            "shop": shop.get("_label", ""),
            "people": people.get("_label", ""),
            "pricing": pricing.label,
        },
    )
