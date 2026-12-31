#!/usr/bin/env python3
"""OpenGISKZ Open-Source Telegram Bot (MIT License).

Transparent community intake & peer-moderation bot:
1. Share location -> pick "Last Mile (road/driveway/barrier/entrance)" or a nearby building for 3D.
2. Send a photo or short video (5-15s) with an optional text note (or send a quick text note).
3. Enqueues media into OpenGISKZ durable SQLite queue -> auto-blurs faces/plates -> runs open VLM
   & open anti-fake validator (`backend/app/validator.py`).
4. Returns Before/After PNG card (for buildings) or confirmation (for last-mile points).
5. Routes `pending_review` items to `MODERATION_CHAT_ID` with transparent Approve / Reject buttons.

All tokens and chat IDs are strictly loaded from environment variables (never hardcoded).
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import Any

import httpx

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
API_BASE = os.getenv("OPENGISKZ_API_URL", "http://127.0.0.1:8000").rstrip("/")
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "").strip()
MODERATION_CHAT_ID = os.getenv("MODERATION_CHAT_ID", "").strip()

if not BOT_TOKEN:
    print("ERROR: Set TELEGRAM_BOT_TOKEN in environment or bot/.env before running.", file=sys.stderr)
    sys.exit(1)

TG_API = f"https://api.telegram.org/bot{BOT_TOKEN}"
TG_FILE_BASE = f"https://api.telegram.org/file/bot{BOT_TOKEN}"

# Ephemeral per-chat draft state (in-memory only, no PII stored on disk)
USER_STATE: dict[int, dict[str, Any]] = {}


def _admin_headers() -> dict[str, str]:
    return {"X-Admin-Token": ADMIN_TOKEN} if ADMIN_TOKEN else {}


async def tg_call(
    client: httpx.AsyncClient, method: str, payload: dict[str, Any] | None = None
) -> dict[str, Any]:
    resp = await client.post(f"{TG_API}/{method}", json=payload or {}, timeout=35.0)
    resp.raise_for_status()
    return resp.json()


async def send_msg(
    client: httpx.AsyncClient,
    chat_id: int | str,
    text: str,
    reply_markup: dict[str, Any] | None = None,
) -> None:
    body: dict[str, Any] = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
    if reply_markup:
        body["reply_markup"] = reply_markup
    await tg_call(client, "sendMessage", body)


async def send_photo_bytes(
    client: httpx.AsyncClient,
    chat_id: int | str,
    image_bytes: bytes,
    filename: str,
    caption: str,
    reply_markup: dict[str, Any] | None = None,
) -> None:
    data: dict[str, Any] = {"chat_id": str(chat_id), "caption": caption[:1000], "parse_mode": "HTML"}
    if reply_markup:
        import json

        data["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
    files = {"photo": (filename, image_bytes, "image/png" if filename.endswith(".png") else "image/jpeg")}
    resp = await client.post(f"{TG_API}/sendPhoto", data=data, files=files, timeout=45.0)
    resp.raise_for_status()


def _location_keyboard() -> dict[str, Any]:
    return {
        "keyboard": [[{"text": "Отправить геопозицию", "request_location": True}]],
        "resize_keyboard": True,
        "one_time_keyboard": False,
    }


def _display_user(user: dict[str, Any]) -> tuple[str, str]:
    uid = f"tg:{user.get('id', 'unknown')}"
    username = user.get("username")
    if username:
        return uid, f"@{username}"
    first = (user.get("first_name") or "Участник").strip()
    return uid, first[:32]


async def handle_start(client: httpx.AsyncClient, chat_id: int) -> None:
    text = (
        "<b>OpenGISKZ · Открытая карта Казахстана</b>\n\n"
        "Помоги сделать точную открытую карту дворов, проездов, шлагбаумов, подъездов и 3D-домов "
        "(код MIT, база ODbL / OpenStreetMap).\n\n"
        "<b>Как добавить точку за 15 секунд:</b>\n"
        "1. Нажми <b>«Отправить геопозицию»</b> там, где ты стоишь.\n"
        "2. Выбери режим: <b>Дорога / шлагбаум / подъезд</b> или <b>3D-фасад дома</b>.\n"
        "3. Пришли <b>фото или короткое видео (5–15 сек)</b> с текстовой подписью "
        "(например: <i>«Заезд со стороны Достык закрыт шлагбаумом, справа открытая калитка»</i>).\n\n"
        "Лица и госномера авто размываются автоматически. Коды домофонов не принимаем."
    )
    await send_msg(client, chat_id, text, reply_markup=_location_keyboard())


async def handle_location(client: httpx.AsyncClient, chat_id: int, lat: float, lon: float) -> None:
    USER_STATE[chat_id] = {
        "lat": lat,
        "lon": lon,
        "capture_kind": "last_mile",
        "osm_id": None,
        "label": "Точка последней мили",
        "pending_note": None,
    }

    buttons: list[list[dict[str, str]]] = [
        [{"text": "Дорога / заезд / шлагбаум / подъезд (здесь)", "callback_data": "mode:last_mile"}]
    ]
    try:
        resp = await client.get(
            f"{API_BASE}/api/buildings/nearest",
            params={"lat": lat, "lon": lon, "limit": 3},
            timeout=10.0,
        )
        if resp.status_code == 200:
            for c in resp.json().get("candidates", [])[:3]:
                if c["distance_m"] <= 200:
                    buttons.append(
                        [
                            {
                                "text": f"3D-фасад: {c['label'][:28]} ({c['distance_m']} м)",
                                "callback_data": f"mode:building:{c['osm_id']}",
                            }
                        ]
                    )
    except Exception:
        pass

    await send_msg(
        client,
        chat_id,
        f"Локация принята (<code>{lat:.5f}, {lon:.5f}</code>).\n\n"
        "По умолчанию выбран режим <b>Последняя миля</b> (дорога, заезд, шлагбаум, подъезд, вход). "
        "Можешь сразу прислать <b>фото/видео с подписью</b> или переключиться на 3D-фасад дома ниже:",
        reply_markup={"inline_keyboard": buttons},
    )


async def handle_callback(client: httpx.AsyncClient, cb: dict[str, Any]) -> None:
    cb_id = cb["id"]
    data = str(cb.get("data") or "")
    msg = cb.get("message") or {}
    chat_id = msg.get("chat", {}).get("id")
    user = cb.get("from") or {}
    _, actor = _display_user(user)

    if data == "mode:last_mile" and chat_id in USER_STATE:
        USER_STATE[chat_id]["capture_kind"] = "last_mile"
        USER_STATE[chat_id]["osm_id"] = None
        USER_STATE[chat_id]["label"] = "Точка последней мили"
        await tg_call(client, "answerCallbackQuery", {"callback_query_id": cb_id, "text": "Режим: последняя миля"})
        await send_msg(
            client,
            chat_id,
            "Выбран режим <b>Последняя миля</b>. Пришли фото или видео (5–15 сек) проезда, шлагбаума, калитки или подъезда + короткую заметку в подписи.",
        )
        return

    if data.startswith("mode:building:") and chat_id in USER_STATE:
        osm_id = data.split("mode:building:", 1)[1]
        USER_STATE[chat_id]["capture_kind"] = "building"
        USER_STATE[chat_id]["osm_id"] = osm_id
        USER_STATE[chat_id]["label"] = osm_id
        await tg_call(client, "answerCallbackQuery", {"callback_query_id": cb_id, "text": f"Дом {osm_id}"})
        await send_msg(
            client,
            chat_id,
            f"Выбран дом <code>{osm_id}</code> для 3D-оцифровки. Пришли 5–15 сек видео или фото фасада!",
        )
        return

    if data.startswith("mod:approve:") or data.startswith("mod:reject:"):
        approve = data.startswith("mod:approve:")
        sub_id = data.split(":", 2)[2]
        action = "approve" if approve else "reject"
        try:
            r = await client.post(
                f"{API_BASE}/api/moderation/{sub_id}/{action}",
                headers=_admin_headers(),
                timeout=15.0,
            )
            if r.status_code == 200:
                verdict = "ОДОБРЕНО и опубликовано на карте" if approve else "ОТКЛОНЕНО"
                await tg_call(client, "answerCallbackQuery", {"callback_query_id": cb_id, "text": verdict})
                if chat_id and msg.get("message_id"):
                    old_caption = msg.get("caption") or msg.get("text") or ""
                    new_text = f"{old_caption}\n\n<b>Решение ({actor}):</b> {verdict}"
                    method = "editMessageCaption" if msg.get("caption") else "editMessageText"
                    key = "caption" if msg.get("caption") else "text"
                    await tg_call(
                        client,
                        method,
                        {
                            "chat_id": chat_id,
                            "message_id": msg["message_id"],
                            key: new_text[:1000],
                            "parse_mode": "HTML",
                            "reply_markup": {"inline_keyboard": []},
                        },
                    )
            else:
                await tg_call(
                    client,
                    "answerCallbackQuery",
                    {"callback_query_id": cb_id, "text": f"Ошибка API: {r.status_code}", "show_alert": True},
                )
        except Exception as exc:
            await tg_call(
                client,
                "answerCallbackQuery",
                {"callback_query_id": cb_id, "text": str(exc)[:120], "show_alert": True},
            )


async def _download_tg_file(client: httpx.AsyncClient, file_id: str) -> tuple[bytes, str]:
    meta = await tg_call(client, "getFile", {"file_id": file_id})
    file_path = meta["result"]["file_path"]
    resp = await client.get(f"{TG_FILE_BASE}/{file_path}", timeout=60.0)
    resp.raise_for_status()
    return resp.content, Path(file_path).name


async def _poll_and_notify(
    client: httpx.AsyncClient,
    chat_id: int,
    job_id: str,
    lat: float,
    lon: float,
    contributor: str,
) -> None:
    for _ in range(180):
        await asyncio.sleep(1.5)
        try:
            r = await client.get(f"{API_BASE}/api/jobs/{job_id}", timeout=10.0)
            if r.status_code != 200:
                continue
            job = r.json()
        except Exception:
            continue

        status = job.get("status")
        if status not in {"done", "pending_review", "rejected", "failed"}:
            continue

        if status == "done":
            if job.get("card_url"):
                card = await client.get(f"{API_BASE}{job['card_url']}", timeout=20.0)
                if card.status_code == 200:
                    p = job.get("passport") or {}
                    await send_photo_bytes(
                        client,
                        chat_id,
                        card.content,
                        f"opengiskz_{job_id}.png",
                        f"<b>Готово! Дом обновлён в 3D.</b>\n"
                        f"{p.get('name') or job.get('osm_id')} · {p.get('levels', '?')} эт.\n"
                        f"Данные уже в открытой базе и экспорте OSM.",
                    )
                    return
            lm = job.get("last_mile_point") or {}
            await send_msg(
                client,
                chat_id,
                f"<b>Готово! Точка последней мили добавлена на карту.</b>\n"
                f"Тип: <code>{lm.get('kind')}</code> · {lm.get('ref') or ''}\n"
                f"Доступ: <code>{lm.get('access')}</code>\n"
                f"Заметка: {lm.get('note') or '—'}\n"
                f"Появится в поиске, маршрутах и экспорте OpenStreetMap (.osc).",
            )
            return

        if status == "pending_review":
            reasons = "; ".join((job.get("validation") or {}).get("reasons") or [])
            await send_msg(
                client,
                chat_id,
                "<b>Заявка принята и отправлена на быструю проверку модераторам.</b>\n"
                f"Причина: {reasons or 'проверка первого вклада'}.\n"
                "После 3 одобренных вкладов твои точки начнут публиковаться автоматически!",
            )
            await _notify_moderation_chat(client, job, lat, lon, contributor)
            return

        if status == "rejected":
            await send_msg(
                client,
                chat_id,
                f"<b>Отклонено открытым анти-фейк валидатором:</b>\n{job.get('error') or job.get('stage_label')}",
            )
            return

        await send_msg(client, chat_id, f"Ошибка обработки: {job.get('error') or 'неизвестная ошибка'}")
        return


async def _notify_moderation_chat(
    client: httpx.AsyncClient,
    job: dict[str, Any],
    lat: float,
    lon: float,
    contributor: str,
) -> None:
    if not MODERATION_CHAT_ID or not job.get("submission_id"):
        return
    sub_id = job["submission_id"]
    val = job.get("validation") or {}
    reasons = "\n".join(f"• {r}" for r in (val.get("reasons") or []))
    kind = job.get("capture_kind", "building")

    if kind == "last_mile" and job.get("last_mile_point"):
        lm = job["last_mile_point"]
        detail = f"<b>Последняя миля ({lm.get('kind')}):</b> {lm.get('ref')} [{lm.get('access')}]\nЗаметка: {lm.get('note') or '—'}"
    else:
        p = job.get("passport") or {}
        detail = f"<b>3D-паспорт:</b> {p.get('name') or job.get('osm_id')} ({p.get('levels', '?')} эт.)"

    caption = (
        f"<b>Новая заявка на проверку</b> (<code>{sub_id}</code>)\n"
        f"Автор: {contributor}\n"
        f"Координаты: <code>{lat:.5f}, {lon:.5f}</code>\n"
        f"{detail}\n"
        f"<b>Валидатор ({val.get('validator_version', 'v1.1')}):</b>\n{reasons}"
    )
    markup = {
        "inline_keyboard": [
            [
                {"text": "Принять", "callback_data": f"mod:approve:{sub_id}"},
                {"text": "Отклонить", "callback_data": f"mod:reject:{sub_id}"},
            ]
        ]
    }
    try:
        if job.get("preview_url"):
            prev = await client.get(f"{API_BASE}{job['preview_url']}", timeout=15.0)
            if prev.status_code == 200:
                await send_photo_bytes(client, MODERATION_CHAT_ID, prev.content, f"{sub_id}.jpg", caption, markup)
                return
        await send_msg(client, MODERATION_CHAT_ID, caption, reply_markup=markup)
    except Exception as exc:
        print(f"[warn] failed to notify moderation chat: {exc}", file=sys.stderr)


async def handle_media_message(client: httpx.AsyncClient, msg: dict[str, Any]) -> None:
    chat_id = msg["chat"]["id"]
    state = USER_STATE.get(chat_id)
    if not state:
        await send_msg(
            client,
            chat_id,
            "Сначала отправь свою <b>геопозицию</b> кнопкой внизу, чтобы я знал, к какой точке привязать фото/видео.",
            reply_markup=_location_keyboard(),
        )
        return

    file_id: str | None = None
    fallback_name = "capture.jpg"
    if msg.get("photo"):
        file_id = msg["photo"][-1]["file_id"]
        fallback_name = "capture.jpg"
    elif msg.get("video"):
        file_id = msg["video"]["file_id"]
        fallback_name = msg["video"].get("file_name") or "capture.mp4"
    elif msg.get("video_note"):
        file_id = msg["video_note"]["file_id"]
        fallback_name = "circle.mp4"
    elif msg.get("document"):
        doc = msg["document"]
        mime = str(doc.get("mime_type") or "")
        if mime.startswith("image/") or mime.startswith("video/"):
            file_id = doc["file_id"]
            fallback_name = doc.get("file_name") or "capture.jpg"

    if not file_id:
        return

    uid, display_name = _display_user(msg.get("from") or {})
    caption = (msg.get("caption") or "").strip() or state.get("pending_note") or ""
    state["pending_note"] = None

    try:
        raw_bytes, dl_name = await _download_tg_file(client, file_id)
        filename = dl_name if "." in dl_name else fallback_name
        data = {
            "capture_kind": state["capture_kind"],
            "lat": str(state["lat"]),
            "lon": str(state["lon"]),
            "contributor": display_name,
            "contributor_id": uid,
            "note": caption,
        }
        if state.get("osm_id"):
            data["osm_id"] = state["osm_id"]

        r = await client.post(
            f"{API_BASE}/api/capture",
            data=data,
            files={"file": (filename, raw_bytes, "application/octet-stream")},
            timeout=45.0,
        )
        if r.status_code != 200:
            err = r.json().get("detail", r.text) if r.headers.get("content-type", "").startswith("application/json") else r.text
            await send_msg(client, chat_id, f"Не удалось поставить в очередь: {err}")
            return

        job = r.json()
        qpos = job.get("queue_position") or 1
        await send_msg(
            client,
            chat_id,
            f"Принято в очередь (<b>#{qpos}</b>). Запускаем авто-блюр и открытый ИИ-валидатор — пришлю результат сюда!",
        )
        asyncio.create_task(
            _poll_and_notify(client, chat_id, job["job_id"], state["lat"], state["lon"], display_name)
        )
    except Exception as exc:
        await send_msg(client, chat_id, f"Ошибка загрузки файла: {exc}")


async def handle_text_message(client: httpx.AsyncClient, msg: dict[str, Any]) -> None:
    chat_id = msg["chat"]["id"]
    text = (msg.get("text") or "").strip()
    if text.startswith("/start") or text.startswith("/help"):
        await handle_start(client, chat_id)
        return

    state = USER_STATE.get(chat_id)
    if not state:
        await send_msg(
            client,
            chat_id,
            "Сначала нажми <b>«Отправить геопозицию»</b>, затем пришли фото/видео (или текстовую заметку).",
            reply_markup=_location_keyboard(),
        )
        return

    state["pending_note"] = text
    await send_msg(
        client,
        chat_id,
        f"Заметка сохранена: <i>«{text[:140]}»</i>.\nТеперь пришли <b>фото или короткое видео (5–15 сек)</b> этого места (для подтверждения подлинности).",
    )


async def main() -> None:
    offset = 0
    print(f"OpenGISKZ Telegram Bot started -> API {API_BASE}")
    async with httpx.AsyncClient() as client:
        while True:
            try:
                resp = await client.get(
                    f"{TG_API}/getUpdates",
                    params={"offset": offset, "timeout": 25},
                    timeout=35.0,
                )
                if resp.status_code != 200:
                    await asyncio.sleep(3)
                    continue
                updates = resp.json().get("result", [])
                for upd in updates:
                    offset = upd["update_id"] + 1
                    if "callback_query" in upd:
                        await handle_callback(client, upd["callback_query"])
                    elif "message" in upd:
                        m = upd["message"]
                        if m.get("location"):
                            loc = m["location"]
                            await handle_location(client, m["chat"]["id"], float(loc["latitude"]), float(loc["longitude"]))
                        elif any(m.get(k) for k in ("photo", "video", "video_note", "document")):
                            await handle_media_message(client, m)
                        elif m.get("text"):
                            await handle_text_message(client, m)
            except Exception as exc:
                print(f"[warn] polling error: {exc}", file=sys.stderr)
                await asyncio.sleep(3)


if __name__ == "__main__":
    asyncio.run(main())
