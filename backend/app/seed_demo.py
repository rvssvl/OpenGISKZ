#!/usr/bin/env python3
"""Seed a small curated set of realistic Astana Left Bank passports for MVP showcase.

Leaves ~450 other buildings grey in OSM baseline so the Before/After contrast and
the 15-second capture flow immediately shine.
"""

from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

from app.config import settings
from app.media import generate_before_after_card
from app.schemas import (
    BarrierSpec,
    BuildingPassport,
    EntranceSpec,
    FacadeSpec,
    GroundFloorSpec,
    LastMilePointCreate,
    LogisticsSpec,
    PassportMeta,
    SignageItem,
)
from app.storage import store, utc_now_iso

DEMO_SEEDS: list[dict] = [
    {
        "osm_id": "way/230361901",
        "name": "ЖК «Водно-Зелёный бульвар» (корп. 1)",
        "levels": 26,
        "height_m": 84.4,
        "sections": 2,
        "facade": FacadeSpec(
            material="ventilated_panel",
            primary_color="#D9C7AE",
            accent_color="#4E6D8A",
            roof_color="#3B4A5A",
            roof_type="stepped",
            window_style="loggia",
            balconies=True,
            window_ratio=0.52,
        ),
        "ground_floor": GroundFloorSpec(
            has_commercial=True,
            color="#2D3748",
            height_m=5.0,
            signage=[
                SignageItem(name="Coffee Boom", category="cafe", floor=1, side="street"),
                SignageItem(name="Europharma", category="pharmacy", floor=1, side="street"),
                SignageItem(name="Small Market", category="shop", floor=1, side="courtyard"),
            ],
        ),
        "logistics": LogisticsSpec(
            entrances=[
                EntranceSpec(number="1", side="courtyard", has_ramp=True),
                EntranceSpec(number="2", side="courtyard", has_ramp=True),
                EntranceSpec(number="3", side="street", has_ramp=True),
            ],
            barriers=[BarrierSpec(kind="lift_gate", access="private", note="Въезд во двор со стороны Қонаева")],
            dropoff_note="Такси удобнее останавливать на кармане со стороны ул. Қонаева у 1-го этажа.",
        ),
        "summary_ru": "Высотный ЖК с тёплым бежевым вентилируемым фасадом, панорамными лоджиями и активным коммерческим стилобатом.",
    },
    {
        "osm_id": "way/108096984",
        "name": "ТРЦ «Керуен»",
        "levels": 4,
        "height_m": 18.5,
        "sections": 3,
        "facade": FacadeSpec(
            material="glass_curtain",
            primary_color="#4B7BA3",
            accent_color="#D6C6A8",
            roof_color="#334155",
            roof_type="flat",
            window_style="panoramic",
            balconies=False,
            window_ratio=0.72,
        ),
        "ground_floor": GroundFloorSpec(
            has_commercial=True,
            color="#1E293B",
            height_m=5.5,
            signage=[
                SignageItem(name="Galmart", category="shop", floor=1, side="street"),
                SignageItem(name="Starbucks", category="cafe", floor=1, side="street"),
                SignageItem(name="Kinopark 7", category="other", floor=4, side="street"),
            ],
        ),
        "logistics": LogisticsSpec(
            entrances=[
                EntranceSpec(number="Главный (Достык)", side="street", has_ramp=True),
                EntranceSpec(number="Западный", side="west", has_ramp=True),
            ],
            barriers=[BarrierSpec(kind="lift_gate", access="customers", note="Подземный паркинг со стороны Достык")],
            dropoff_note="Высадка такси у главного входа со стороны ул. Достык, 9.",
        ),
        "summary_ru": "Торгово-развлекательный центр с синим витражным остеклением и бежевыми каменными пилонами.",
    },
    {
        "osm_id": "way/230400884",
        "name": "ЖК «Алматы»",
        "levels": 12,
        "height_m": 39.6,
        "sections": 4,
        "facade": FacadeSpec(
            material="stone",
            primary_color="#DFC49C",
            accent_color="#8B5A3C",
            roof_color="#5C4438",
            roof_type="pitched",
            window_style="grid",
            balconies=True,
            window_ratio=0.40,
        ),
        "ground_floor": GroundFloorSpec(
            has_commercial=True,
            color="#5C4B3C",
            height_m=4.2,
            signage=[
                SignageItem(name="Кофейня Утро", category="cafe", floor=1, side="street"),
                SignageItem(name="Аптека 24/7", category="pharmacy", floor=1, side="street"),
            ],
        ),
        "logistics": LogisticsSpec(
            entrances=[
                EntranceSpec(number="1", side="courtyard", has_ramp=True),
                EntranceSpec(number="2", side="courtyard", has_ramp=True),
                EntranceSpec(number="3", side="courtyard", has_ramp=False),
                EntranceSpec(number="4", side="courtyard", has_ramp=True),
            ],
            barriers=[BarrierSpec(kind="lift_gate", access="private", note="Шлагбаум на въезде со стороны Достык")],
            dropoff_note="Подъезды 1–4 со двора, со стороны Достык только входы в коммерцию.",
        ),
        "summary_ru": "Жилой комплекс в тёплом песочно-терракотовом камне с коммерческим первым этажом вдоль ул. Достык.",
    },
    {
        "osm_id": "way/230400898",
        "name": "ForteBank (Достык, 8/1)",
        "levels": 6,
        "height_m": 22.0,
        "sections": 1,
        "facade": FacadeSpec(
            material="glass_curtain",
            primary_color="#3B6C8C",
            accent_color="#A82055",
            roof_color="#2B3948",
            roof_type="flat",
            window_style="ribbon",
            balconies=False,
            window_ratio=0.68,
        ),
        "ground_floor": GroundFloorSpec(
            has_commercial=True,
            color="#26313E",
            height_m=4.8,
            signage=[
                SignageItem(name="ForteBank", category="bank", floor=1, side="street"),
                SignageItem(name="Forte Premier", category="bank", floor=1, side="street"),
            ],
        ),
        "logistics": LogisticsSpec(
            entrances=[EntranceSpec(number="Главный", side="street", has_ramp=True)],
            barriers=[],
            dropoff_note="Свободный подъезд прямо ко входу со стороны ул. Достык.",
        ),
        "summary_ru": "Деловое здание с ленточным тонированным остеклением и фирменным малиновым акцентом ForteBank.",
    },
    {
        "osm_id": "way/230401355",
        "name": "ЖК «Тулпар»",
        "levels": 9,
        "height_m": 30.0,
        "sections": 3,
        "facade": FacadeSpec(
            material="brick",
            primary_color="#C98A63",
            accent_color="#EAE0D2",
            roof_color="#4A3D35",
            roof_type="flat",
            window_style="loggia",
            balconies=True,
            window_ratio=0.38,
        ),
        "ground_floor": GroundFloorSpec(
            has_commercial=True,
            color="#463E39",
            height_m=4.0,
            signage=[
                SignageItem(name="Минимаркет Достык", category="shop", floor=1, side="street"),
                SignageItem(name="Стоматология", category="clinic", floor=1, side="street"),
            ],
        ),
        "logistics": LogisticsSpec(
            entrances=[
                EntranceSpec(number="1", side="courtyard", has_ramp=True),
                EntranceSpec(number="2", side="courtyard", has_ramp=True),
                EntranceSpec(number="3", side="courtyard", has_ramp=True),
            ],
            barriers=[BarrierSpec(kind="gate", access="private", note="Ворота во двор со стороны Сауран")],
            dropoff_note="Въезд во двор по звонку жильцов, курьерам удобнее заходить через калитку с ул. Сауран.",
        ),
        "summary_ru": "9-этажный кирпичный ЖК терракотово-кремового оттенка с остеклёнными лоджиями.",
    },
    {
        "osm_id": "way/230361896",
        "name": "Қазмедиа орталығы",
        "levels": 22,
        "height_m": 74.0,
        "sections": 1,
        "facade": FacadeSpec(
            material="glass_curtain",
            primary_color="#2D5F8B",
            accent_color="#89B4D4",
            roof_color="#1F364D",
            roof_type="flat",
            window_style="panoramic",
            balconies=False,
            window_ratio=0.82,
        ),
        "ground_floor": GroundFloorSpec(
            has_commercial=True,
            color="#1B2A3A",
            height_m=5.5,
            signage=[
                SignageItem(name="Қазмедиа орталығы", category="office", floor=1, side="street"),
            ],
        ),
        "logistics": LogisticsSpec(
            entrances=[EntranceSpec(number="Главный вход", side="street", has_ramp=True)],
            barriers=[BarrierSpec(kind="lift_gate", access="private", note="КПП по пропускам")],
            dropoff_note="Высадка гостей на проезде вдоль ул. Қонаева, 4.",
        ),
        "summary_ru": "Высотный стеклянный медиацентр с синим зеркальным фасадом и медиаэкраном.",
    },
]


LAST_MILE_SEEDS: list[dict] = [
    {
        "kind": "entrance",
        "osm_id": "way/230400884",
        "lat": 51.12622,
        "lon": 71.42268,
        "ref": "1",
        "flats": "1-48",
        "access": "yes",
        "side": "courtyard",
        "has_ramp": True,
        "note": "Подъезд со двора, проезд через шлагбаум с Достык",
    },
    {
        "kind": "entrance",
        "osm_id": "way/230400884",
        "lat": 51.12630,
        "lon": 71.42292,
        "ref": "2",
        "flats": "49-96",
        "access": "yes",
        "side": "courtyard",
        "has_ramp": True,
        "note": "Второй подъезд со двора",
    },
    {
        "kind": "dropoff",
        "osm_id": "way/230400884",
        "lat": 51.12655,
        "lon": 71.42282,
        "ref": "Карман со стороны Достык",
        "access": "delivery_ok",
        "side": "street",
        "note": "Удобная остановка такси и курьеров без заезда под шлагбаум",
    },
    {
        "kind": "barrier",
        "osm_id": "way/230400884",
        "lat": 51.12648,
        "lon": 71.42235,
        "ref": "Шлагбаум ЖК Алматы",
        "access": "private",
        "side": "courtyard",
        "note": "Въезд по номеру авто, пешком калитка открыта",
    },
    {
        "kind": "passage",
        "osm_id": "way/230400884",
        "lat": 51.12644,
        "lon": 71.42242,
        "ref": "Калитка во двор ЖК Алматы",
        "access": "yes",
        "side": "street",
        "note": "Свободный пеший проход для курьеров со стороны Достык",
    },
    {
        "kind": "dropoff",
        "osm_id": "way/108096984",
        "lat": 51.12734,
        "lon": 71.42525,
        "ref": "Главный вход ТРЦ Керуен",
        "access": "yes",
        "side": "street",
        "note": "Высадка такси со стороны ул. Достык, 9",
    },
    {
        "kind": "dropoff",
        "osm_id": "way/230361901",
        "lat": 51.13095,
        "lon": 71.42655,
        "ref": "Карман Қонаева 12",
        "access": "delivery_ok",
        "side": "street",
        "note": "Остановка на 5 минут у Coffee Boom / Europharma",
    },
]


def seed() -> tuple[int, int]:
    count = 0
    now = utc_now_iso()
    for item in DEMO_SEEDS:
        osm_id = item["osm_id"]
        bldg = store.get_osm_building(osm_id)
        if not bldg:
            continue
        card_name = f"seed_{osm_id.replace('/', '_')}_card.png"
        card_dst = settings.cards_dir / card_name
        card_url = f"/api/media/cards/{card_name}"

        passport = BuildingPassport(
            osm_id=osm_id,
            name=item["name"],
            levels=item["levels"],
            height_m=item["height_m"],
            sections=item["sections"],
            facade=item["facade"],
            ground_floor=item["ground_floor"],
            logistics=item["logistics"],
            meta=PassportMeta(
                source="seed",
                vlm_provider="seed_showcase",
                confidence=0.95,
                contributor="OpenGISKZ пилот",
                updated_at=now,
                preview_url=None,
                card_url=card_url,
                detected_address=bldg["properties"].get("address") or None,
                frames_used=0,
                privacy_blurred_regions=0,
                summary_ru=item["summary_ru"],
            ),
        )
        generate_before_after_card(passport, bldg["properties"], None, card_dst)
        store.save_passport(passport)
        count += 1

    lm_count = 0
    for lm in LAST_MILE_SEEDS:
        store.add_last_mile_point(
            LastMilePointCreate(
                kind=lm["kind"],
                osm_id=lm.get("osm_id"),
                lat=lm["lat"],
                lon=lm["lon"],
                ref=lm.get("ref", ""),
                flats=lm.get("flats"),
                access=lm.get("access", "yes"),
                side=lm.get("side", "courtyard"),
                has_ramp=lm.get("has_ramp"),
                note=lm.get("note"),
                contributor="OpenGISKZ пилот",
            )
        )
        lm_count += 1
    return count, lm_count


if __name__ == "__main__":
    n, m = seed()
    print(f"Seeded {n} showcase passports and {m} exact last-mile points for Astana Left Bank.")
