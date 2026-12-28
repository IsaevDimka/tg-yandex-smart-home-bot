import asyncio
import json
import logging
import os
import secrets
import time
import uuid

from collections import defaultdict
from urllib.parse import quote

import asyncpg
import httpx
from cryptography.fernet import Fernet
from redis.asyncio import Redis

from home import controls, export, local, quiet, readings, snapshot

env = os.environ


def pack(obj):
    return cipher.encrypt(json.dumps(obj).encode())


def unpack(data):
    return json.loads(cipher.decrypt(data))


errors = 0


def error(exc):
    global errors
    errors += 1
    logging.getLogger(__name__).warning(
        "%s %s",
        type(exc).__name__,
        getattr(getattr(exc, "response", None), "status_code", ""),
    )


async def tg(method, **data):
    files = data.pop("files", None)
    r = await client.post(
        "https://api.telegram.org/bot" + env["TELEGRAM_BOT_TOKEN"] + "/" + method,
        **(dict(data=data, files=files) if files else dict(json=data)),
    )
    r.raise_for_status()
    return r.json()["result"]


async def oauth(path, **data):
    r = await client.post(
        "https://oauth.yandex.ru/" + path,
        data=dict(data, client_id=env["YANDEX_CLIENT_ID"]),
    )
    if r.status_code == 400 and r.json().get("error") in (
        "authorization_pending",
        "slow_down",
    ):
        return None
    r.raise_for_status()
    return r.json()


from menus import Menus
from features import (
    UNITS,
    summary,
    scoped,
    homes,
    alarms,
    due,
    journal,
    stats,
    power,
    label as pretty,
)


class User(Menus):
    def __init__(self, uid, s):
        self.id = uid
        self.s = s
        self.menu = []
        self.info = None

    def tr(self, ru, en):
        return en if self.s.get("en") else ru

    async def save(self):
        await db.execute(
            "INSERT INTO users VALUES($1,$2) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
            self.id,
            pack(self.s),
        )

    async def erase(self):
        await db.execute("DELETE FROM users WHERE id=$1", self.id)
        self.s.clear()
        async for key in cache.scan_iter(match=f"{self.id}:*"):
            await cache.delete(key)

    async def token(self, t):
        self.s.update(
            access=t["access_token"],
            refresh=t.get("refresh_token", self.s.get("refresh")),
            expires=time.time() + t.get("expires_in", 31536000),
        )
        await self.save()

    async def api(self, path="user/info", body=None):
        s = self.s
        if time.time() + 60 > s["expires"] and s.get("refresh"):
            await self.token(
                await oauth(
                    "token",
                    grant_type="refresh_token",
                    refresh_token=s["refresh"],
                    client_secret=env["YANDEX_CLIENT_SECRET"],
                )
            )
        bucket = f"iot:{self.id}:{int(time.time() // 60)}"
        count = await cache.incr(bucket)
        if count == 1:
            await cache.expire(bucket, 125)
        elif count > 45:
            raise ValueError()
        r = await client.request(
            "GET" if path == "user/info" else "POST",
            "https://api.iot.yandex.net/v1.0/" + path,
            headers={"Authorization": "Bearer " + s["access"]},
            json=body,
        )
        if (
            r.status_code == 401
            and s.get("refresh")
            and not getattr(self, "retried", False)
        ):
            self.retried = True
            s["expires"] = 0
            return await self.api(path, body)
        r.raise_for_status()
        result = r.json()
        for d in result.get("devices", []) if path == "devices/actions" else []:
            for c in [d] + (d.get("capabilities") or []):
                if (c.get("action_result") or {}).get("status", "DONE") != "DONE" or (
                    (c.get("state") or {}).get("action_result") or {}
                ).get("status", "DONE") != "DONE":
                    raise ValueError()
        self.info = None
        return result

    async def run(self, target):
        if isinstance(target, dict):
            await self.api("devices/actions", {"devices": [target]})
        elif target.startswith("@"):
            await self.api(
                "devices/actions", {"devices": self.s["scenes"][target]["devices"]}
            )
        else:
            await self.api("scenarios/" + quote(target, safe="") + "/actions")

    def add(self, label, *args):
        self.menu.append((label, args))

    async def show(self, title, back=None, page=0):
        items = self.menu
        page = max(0, min(page, (len(items) - 1) // 12))
        rows = [[x] for x in items[12 * page : 12 * page + 12]]
        if self.route[0] == "pin":
            rows = [items[n : n + 3] for n in range(0, len(items), 3)]
        elif self.route[0] in ("home", "device", "minute", "hour") and len(items) > 4:
            chunk = items[12 * page : 12 * page + 12]
            rows = [chunk[n : n + 2] for n in range(0, len(chunk), 2)]
        if len(items) > 12:
            rows.append(
                [
                    (icon, ("page", n, *self.route))
                    for icon, n in [("◀", page - 1), ("▶", page + 1)]
                    if 0 <= n * 12 < len(items)
                ]
            )
        if back:
            rows.append([("↩ " + self.tr("Назад", "Back"), back), ("🏠", ("home",))])
        key = secrets.token_hex(10)
        actions = []
        keyboard = []
        for row in rows:
            buttons = []
            for label, args in row:
                buttons.append(
                    dict(text=label[:64], callback_data=f"{key}.{len(actions)}")
                )
                actions.append(args)
            keyboard.append(buttons)
        await cache.setex(f"{self.id}:{key}", 900, pack([self.s["session"], actions]))
        await self.save()
        data = dict(
            chat_id=self.id,
            text=title[:4000],
            reply_markup=dict(inline_keyboard=keyboard),
        )
        if self.mid:
            try:
                return await tg("editMessageText", message_id=self.mid, **data)
            except httpx.HTTPStatusError:
                pass
        await tg("sendMessage", **data)

    async def handle(self, args, mid=None, verified=False):
        self.mid = mid
        s = self.s
        s.setdefault("session", secrets.token_hex(12))
        tr = self.tr
        add = self.add
        show = self.show
        page = 0
        if args[0] == "page":
            page, args = args[1], args[2:]
        self.route = args
        a, *p = args
        home = ("home",)
        settings = ("settings",)
        scenes = ("scenes",)
        en = s.get("en", False)
        if a != "answer":
            s.pop("input", None)
        if a == "admin":
            if str(self.id) != env.get("ADMIN_ID"):
                return await self.handle(home, mid)
            counts = await db.fetchrow(
                "SELECT count(*) AS users,(SELECT count(*) FROM history) AS samples FROM users"
            )
            return await show(
                f"👤 {counts['users']} · 📊 {counts['samples']} · ⚠️ {errors}", home
            )
        if (a == "action" and len(p) < 5) or (a == "run" and len(p) < 2):
            return await self.handle(home, mid)
        if a == "action" and not verified:
            if s.get("pin") or p[-1]:
                return await self.extra("guard", [list(args), p[3]], page)
        if (
            a
            in (
                "run",
                "bulk",
                "newrule",
                "drop",
                "remove",
                "toggle",
                "edit",
                "attach",
                "erase",
                "snapshot",
            )
            and not verified
            and (s.get("pin") or a in ("run", "bulk", "newrule"))
        ):
            return await self.extra(
                "guard",
                [
                    list(args),
                    str(p[1])
                    if a in ("run", "bulk") and len(p) > 1
                    else (
                        p[0]["name"] + " → " + p[2]
                        if a == "newrule"
                        else tr("Подтвердите действие", "Confirm action")
                    ),
                ],
                page,
            )
        if a in (
            "feedback",
            "log",
            "houses",
            "house",
            "pref",
            "input",
            "answer",
            "pin",
            "bulk",
            "limit",
            "save_limit",
            "clear_limit",
            "sun",
            "edit",
            "attach",
        ):
            if a == "pref" and p[0] == "year" and s.get("year"):
                await db.execute("DELETE FROM daily WHERE uid=$1", self.id)
                s.pop("day", None)
            return await self.extra(a, p, page)
        if a == "lang":
            s["en"] = not s.get("en")
            a = "home"
        if a == "delete":
            add(tr("Удалить всё", "Delete everything"), "erase")
            return await show(
                tr(
                    "Удалить подключение, историю и настройки?",
                    "Delete connection, history and preferences?",
                ),
                home,
            )
        if a == "erase":
            en = s.get("en")
            await self.erase()
            return await tg(
                "sendMessage",
                chat_id=self.id,
                text="Data deleted. /start" if en else "Данные удалены. /start",
            )
        if a == "help":
            return await show(
                tr(
                    "1. Добавьте устройства в «Дом с Алисой».\n2. Нажмите «Подключить», откройте ссылку Яндекса и введите код. Разрешите доступ.\n3. Выберите комнату и устройство. 🟢 включает, ⚫ выключает. ⭐ добавляет в избранное.\n4. Создайте сценарий в приложении или сохраните состояние дома в боте. Для фраз Станции используйте сценарий. Расписание работает по времени из настроек.\nДатчики проверяются раз в минуту. История хранится 30 дней. /delete удалит данные бота. Отозвать доступ можно в Яндекс ID.",
                    "1. Add devices in Home with Alice.\n2. Tap Connect, open Yandex and enter the code. Grant access.\n3. Choose a room and device. 🟢 turns on, ⚫ turns off. ⭐ adds a favorite.\n4. Create a scenario in the app or save a home snapshot here. Use scenarios for Station phrases. Schedules use the time zone in settings.\nSensors are polled every minute. History is kept for 30 days. /delete removes bot data. Revoke access in Yandex ID.",
                ),
                home,
            )
        if a == "login" and not s.get("access"):
            d = await oauth(
                "device/code",
                device_id=uuid.uuid4().hex,
                device_name="Telegram Smart Home",
            )
            s["pending"] = [
                d["device_code"],
                time.time() + d.get("expires_in", 600),
                max(5, d.get("interval", 5)),
                time.time() + 5,
            ]
            add(tr("Отмена", "Cancel"), "cancel")
            return await show(
                tr(
                    "Введите код на странице Яндекса и разрешите доступ. Бот подключится автоматически. Никому не передавайте код.",
                    "Enter this code on Yandex and grant access. Connection is automatic. Keep the code private.",
                )
                + "\n\n"
                + d["user_code"]
                + "\n"
                + d.get("verification_url", "https://ya.ru/device")
            )
        if a == "cancel":
            s.pop("pending", None)
        if a == "home" or not s.get("access") or a == "cancel":
            if not s.get("access"):
                add(tr("🔑 Подключить Яндекс", "🔑 Connect Yandex"), "login")
                title = tr(
                    "🏠 Умный дом\nДобавьте устройства в «Дом с Алисой», затем подключите Яндекс. Бот получит доступ к управлению домом и сохранит показания датчиков за 30 дней.",
                    "🏠 Smart Home\nAdd devices in Home with Alice, then connect Yandex. The bot will control your home and store sensor readings for 30 days.",
                )
            else:
                try:
                    info = self.info = self.info or await self.api()
                    title = summary(info, s, tr)
                    if len(homes(info)) > 1:
                        add(tr("🏘 Сменить дом", "🏘 Switch home"), "houses")
                    for d in scoped(info, s.get("house"))["devices"]:
                        if d["id"] in s.get("fav", []):
                            add(
                                {True: "🟢 ", False: "⚫ "}.get(power(d), "⭐ ")
                                + d["name"],
                                "device",
                                d["id"],
                                home,
                            )
                except httpx.HTTPError:
                    title = tr(
                        "Яндекс недоступен. Повторите позже.",
                        "Yandex unavailable. Try again later.",
                    )
                add(tr("🔄 Обновить", "🔄 Refresh"), "home")
                for label, route in [
                    ("🚪 " + tr("Комнаты", "Rooms"), "rooms"),
                    ("⭐ " + tr("Избранное", "Favorites"), "fav"),
                    ("🔊 " + tr("Станции", "Stations"), "stations"),
                    ("🎬 " + tr("Сценарии", "Scenes"), "scenes"),
                    ("⏰ " + tr("Автоматизации", "Automations"), "rules"),
                    ("📊 " + tr("Датчики и история", "Sensors & history"), "sensors"),
                    ("⚙️ " + tr("Настройки", "Settings"), "settings"),
                ]:
                    add(label, route)
            add(tr("💬 Обратная связь", "💬 Feedback"), "feedback")
            add(tr("📖 Инструкция", "📖 Guide"), "help")
            add(tr("🇬🇧 English", "🇷🇺 Русский"), "lang")
            self.route = home
            return await show(title, page=page)
        if a == "settings":
            for key, caption in [
                (
                    "year",
                    tr(
                        "Хранить дневные срезы 365 дней",
                        "Store daily samples for 365 days",
                    ),
                ),
                ("offline", tr("Нет связи", "Offline alerts")),
                ("morning", tr("Сводка 09:00", "09:00 digest")),
                ("evening", tr("Сводка 20:00", "20:00 digest")),
                ("weekly", tr("Понедельник 10:00", "Monday 10:00")),
            ]:
                add(("✅ " if s.get(key) else "◻ ") + caption, "pref", key)
            add(tr("Журнал", "Activity"), "log")
            add(
                tr("Отключить PIN", "Disable PIN")
                if s.get("pin")
                else tr("Создать PIN", "Set PIN"),
                "pin",
                "",
                ["unset" if s.get("pin") else "setpin"],
            )
            add(tr("Тариф", "Rate") + f" · {s.get('price', 0)}", "input", "price")
            add(tr("Координаты города", "City coordinates"), "input", "geo")
            for field, label, default in [
                ("tz", "UTC", 3),
                ("from", tr("Тишина с", "Quiet from"), 23),
                ("to", tr("Тишина до", "Quiet until"), 8),
            ]:
                add(f"{label} {s.get(field, default)}", "hours", field)
            add(
                tr("Отключить и удалить данные", "Disconnect and delete data"), "delete"
            )
            return await show(
                tr(
                    "Настройки • одинаковые часы отключают тишину",
                    "Settings • equal hours disable quiet time",
                ),
                home,
            )
        if a == "hours":
            for h in range(-12, 15) if p[0] == "tz" else range(24):
                add(str(h), "set", p[0], h)
            return await show(
                tr("Выберите час или смещение UTC", "Choose hour or UTC offset"),
                settings,
                page,
            )
        if a == "set":
            s[p[0]] = p[1]
            return await self.handle(settings, mid)
        if a == "export":
            rows = await db.fetch(
                "SELECT stamp,data FROM history WHERE uid=$1 ORDER BY stamp DESC LIMIT 50000",
                self.id,
            )
            await tg(
                "sendDocument",
                chat_id=self.id,
                files={
                    "document": (
                        "history.csv",
                        export([r["stamp"], *unpack(r["data"])] for r in rows),
                    )
                },
            )
            self.info = None
            return await self.handle(("home",), mid)
        if a == "rules":
            for k, v in s.get("rules", {}).items():
                add(("✅ " if v["on"] else "⏸ ") + v["name"], "rule", k)
            add(tr("➕ По датчику", "➕ Sensor trigger"), "pick")
            add(tr("🌅 По солнцу", "🌅 Sunrise / sunset"), "sun")
            add(tr("➕ По времени", "➕ Daily schedule"), "hour")
            return await show(
                tr("Автоматизации • запускают сценарий", "Automations • run a scene"),
                home,
                page,
            )
        if a == "rule":
            rule = s["rules"][p[0]]
            add(tr("Вкл / выкл", "Toggle"), "toggle", p[0])
            add(tr("Удалить", "Delete"), "remove", p[0])
            for field, caption in [
                ("days", tr("Дни", "Days")),
                ("window", tr("Часы", "Hours")),
                ("delay", tr("Задержка", "Delay")),
                ("then", tr("Второй сценарий", "Second scene")),
                ("notify", tr("Уведомить", "Notify")),
            ]:
                add(
                    caption
                    + " · "
                    + str(
                        rule.get(field, "—")
                        if field != "then"
                        else bool(rule.get(field))
                    ),
                    "edit",
                    p[0],
                    field,
                )
            if "at" in rule:
                add(
                    tr("Повтор до полуночи", "Repeat until midnight")
                    + f" · {rule.get('repeat', 0)} min",
                    "edit",
                    p[0],
                    "repeat",
                )
            if "key" in rule:
                add(tr("Условия", "Conditions"), "edit", p[0], "condition")
                if rule["op"] != "Δ":
                    add(
                        tr("Иначе", "Otherwise")
                        + " · "
                        + str(bool(rule.get("otherwise"))),
                        "edit",
                        p[0],
                        "otherwise",
                    )
            return await show(
                rule["name"]
                + "".join(
                    ("\nOR " if rule.get("any") else "\nAND ") + c["name"]
                    for c in rule.get("extra", [])
                ),
                ("rules",),
            )
        if a in ("toggle", "remove"):
            r = s["rules"][p[0]]
            if a == "remove":
                del s["rules"][p[0]]
            else:
                r["on"] = not r["on"]
                r.pop("pending", None)
            return await self.handle(("rules",), mid)
        if a == "hour":
            for h in range(24):
                add(str(h), "minute", h)
            return await show(tr("Час", "Hour"), ("rules",), page)
        if a == "minute":
            for m in range(60):
                at = f"{p[0]:02}:{m:02}"
                add(at, "target", dict(at=at, name=at))
            return await show(tr("Ежедневно", "Daily"), ("hour",), page)
        if a == "newrule":
            rule, target, name = p
            s.setdefault("rules", {})[secrets.token_hex(6)] = dict(
                rule, target=target, on=True, name=rule["name"] + " → " + name
            )
            return await self.handle(("rules",), mid)
        if a == "run":
            await self.run(p[0])
            journal(s, "▶ " + p[1])
            return await show(tr("✅ Запущено", "✅ Started"), scenes)
        if a == "drop":
            del s["scenes"][p[0]]
            s["rules"] = {
                k: v for k, v in s.get("rules", {}).items() if v["target"] != p[0]
            }
            return await self.handle(scenes, mid)
        if a == "action":
            await self.api(
                "devices/actions", dict(devices=[dict(id=p[0], actions=[p[1]])])
            )
            journal(s, p[3])
            await self.save()
            return await self.handle(("device", p[0], p[2]), mid)
        if a == "star":
            fav = s.setdefault("fav", [])
            (fav.remove if p[0] in fav else fav.append)(p[0])
            return await self.handle(("device", *p), mid)
        info = self.info = self.info or await self.api()
        if a in ("rooms", "room", "fav", "stations", "snapshot"):
            info = scoped(info, s.get("house"))
        devices = {d["id"]: d for d in info.get("devices", [])}
        if a == "rooms":
            rooms = {r["id"]: r["name"] for r in info.get("rooms", [])}
            for rid in dict.fromkeys(d.get("room") for d in devices.values()):
                add(rooms.get(rid, tr("Без комнаты", "Unassigned")), "room", rid)
            return await show(tr("Комнаты", "Rooms"), home, page)
        if a in ("room", "fav", "stations"):
            for i, d in devices.items():
                if (
                    (a == "room" and d.get("room") == p[0])
                    or (a == "fav" and i in s.get("fav", []))
                    or (
                        a == "stations"
                        and d["type"].startswith("devices.types.smart_speaker")
                    )
                ):
                    add(
                        {True: "🟢 ", False: "⚫ "}.get(power(d), "") + d["name"],
                        "device",
                        i,
                        args,
                    )
            if a == "room":
                for val in (True, False):
                    batch = [
                        dict(id=i, actions=[act])
                        for i, d in devices.items()
                        if d.get("room") == p[0] and "light" in d["type"]
                        for _, act in controls(d)
                        if act["type"].endswith(".on_off")
                        and act["state"]["value"] is val
                    ]
                    if batch:
                        title = (
                            tr("Включить свет", "Lights on")
                            if val
                            else tr("Выключить свет", "Lights off")
                        ) + f" · {len(batch)}"
                        add(title, "bulk", batch, title)
            return await show(
                tr("Устройства", "Devices")
                if self.menu
                else tr("Пока пусто", "Nothing here yet"),
                ("rooms",) if a == "room" else home,
                page,
            )
        if a == "device":
            i, back = p
            d = devices[i]
            add(
                ("★" if i in s.get("fav", []) else "☆")
                + " "
                + tr("Избранное", "Favorite"),
                "star",
                i,
                back,
            )
            add("🔄 " + tr("Обновить", "Refresh"), *args)
            for label, action in controls(d, en=s.get("en", False)):
                caption = pretty(label, en)
                risky = not any(
                    d["type"].startswith("devices.types." + kind)
                    for kind in ("light", "smart_speaker", "media_device")
                )
                add(
                    caption,
                    "action",
                    i,
                    action,
                    back,
                    d["name"] + " · " + caption,
                    risky,
                )
            lines = [d["name"], pretty(d.get("state", ""), en)]
            for c in (d.get("capabilities") or []) + (d.get("properties") or []):
                v = c.get("state") or {}
                if v.get("instance") == "on" and isinstance(v.get("value"), bool):
                    lines.append(
                        tr("Включено", "On") if v["value"] else tr("Выключено", "Off")
                    )
                elif "value" in v:
                    lines.append(
                        f"{pretty(v['instance'], en)} · {pretty(v['value'], en)}"
                    )
            return await show("\n".join(lines), back, page)
        if a == "snapshot":
            self.route = scenes
            snap = snapshot(info)
            if snap:
                s.setdefault("scenes", {})["@" + secrets.token_hex(6)] = dict(
                    name=local(s).strftime("📷 %d.%m %H:%M:%S"), devices=snap
                )
            return await self.handle(scenes, mid)
        if a == "pickdevice":
            for i, d in devices.items():
                if d.get("capabilities"):
                    add(d["name"], "pickaction", p[0], i)
            return await show(tr("Устройство", "Device"), ("target", p[0]), page)
        if a == "pickaction":
            d = devices[p[1]]
            for caption, action in controls(d, en=en):
                add(
                    pretty(caption, en),
                    "newrule",
                    p[0],
                    dict(id=p[1], actions=[action]),
                    d["name"] + " · " + pretty(caption, en),
                )
            return await show(d["name"], ("pickdevice", p[0]), page)
        if a == "target":
            add(tr("Управлять устройством", "Control a device"), "pickdevice", p[0])
        if a in ("scenes", "target"):
            if a == "scenes":
                add(
                    tr("📷 Сохранить состояние дома", "📷 Save home snapshot"),
                    "snapshot",
                )
            for k, v in [(v["id"], v) for v in info.get("scenarios") or []] + list(
                s.get("scenes", {}).items()
            ):
                if a == "target":
                    add(v["name"], "newrule", p[0], k, v["name"])
                else:
                    add(v["name"], "scene", k, v["name"])
            return await show(tr("Выберите сценарий", "Choose a scene"), home, page)
        if a == "scene":
            add(tr("▶ Запустить", "▶ Run"), "run", p[0], p[1])
            if p[0].startswith("@"):
                add(
                    tr("Удалить со связанными правилами", "Delete with linked rules"),
                    "drop",
                    p[0],
                )
            return await show(p[1], scenes)
        if a in ("sensors", "pick", "energy", "battery"):
            if a == "sensors":
                add("🔋 ≤ 20%", "battery")
                add("⚡ " + tr("Энергия", "Energy"), "energy")
                add("📥 CSV", "export")
            for i, k, v, u in readings(info):
                if a == "battery" and not (
                    "battery" in k and isinstance(v, (float, int)) and v <= 20
                ):
                    continue
                if a == "energy" and not any(
                    x in k
                    for x in ("power", "electricity", "energy", "voltage", "amperage")
                ):
                    continue
                name = devices[i]["name"] + " · " + pretty(k, en)
                add(
                    f"{name} {v} {UNITS.get(u, u)}",
                    "trigger" if a == "pick" else "sensor",
                    i + "|" + k,
                    name,
                    v,
                    *(p if a == "pick" else []),
                )
            return await show(
                tr("Показания", "Readings") if self.menu else "—",
                ("rules",) if a == "pick" else home,
                page,
            )
        key, name, value = p[:3]
        if a == "trigger":
            if len(p) > 3 and not isinstance(value, (int, float)):
                return await show(
                    tr("Выберите числовой датчик", "Select numeric sensor"),
                    ("pick", p[3]),
                )
            if len(p) == 3:
                add(
                    tr("Любое изменение", "Any change"),
                    "target",
                    dict(key=key, name=name + " Δ", op="Δ"),
                )
            if isinstance(value, (int, float)):
                for op in "<>":
                    add(op, "threshold", key, name, value, op, round(value, 2), *p[3:])
            return await show(name, ("pick",))
        if a == "threshold":
            op, n = p[3:5]
            for delta in [-10, -1, -0.1, 0.1, 1, 10]:
                add(
                    f"{delta:+}",
                    "threshold",
                    key,
                    name,
                    value,
                    op,
                    round(n + delta, 2),
                    *p[5:],
                )
            add(
                "✅",
                *(("attach", p[5]) if len(p) > 5 else ("target",)),
                dict(key=key, name=f"{name} {op} {n}", op=op, n=n),
            )
            return await show(f"{name} {op} {n}", ("trigger", *p[:3], *p[5:]))
        if a in ("sensor", "alert"):
            alerts = s.setdefault("alerts", [])
            self.route = ("sensor", *p)
            if a == "alert":
                (alerts.remove if key in alerts else alerts.append)(key)
            add(
                ("🔔" if key in alerts else "🔕")
                + " "
                + tr("Уведомления", "Notifications"),
                "alert",
                *p,
            )
            if key in s.get("limits", {}):
                add(tr("Удалить порог", "Remove threshold"), "clear_limit", *p[:3])
            if type(value) in (float, int):
                for op in "<>":
                    add("🔔 " + op, "limit", *p[:3], op, value)
            else:
                add(
                    "🔔 " + tr("Открытие / протечка", "Opening / leak"),
                    "limit",
                    *p[:3],
                    "event",
                    "",
                )
            days = p[3] if len(p) > 3 else 1
            for n in [1, 7, 30, 365] if s.get("year") else [1, 7, 30]:
                add(str(n) + tr(" дн.", " days"), "sensor", *p[:3], n)
            rows = await db.fetch(
                "SELECT stamp,data,extract(epoch from now()-stamp)::float8/86400 AS age FROM history WHERE uid=$1 AND sensor=$2 AND stamp>now()-$3*interval '1 day' ORDER BY stamp DESC LIMIT 20000",
                self.id,
                key,
                float(days * 2),
            )
            if days == 365 and s.get("year"):
                rows = await db.fetch(
                    "SELECT stamp,data,extract(epoch from now()-stamp)::float8/86400 AS age FROM daily WHERE uid=$1 AND sensor=$2 AND stamp>now()-interval '365 days' ORDER BY stamp DESC",
                    self.id,
                    key,
                )
            points = [(r["age"], unpack(r["data"])) for r in rows]
            price = (
                s.get("price")
                if points and points[0][1][3] in ("kilowatt_hour", "kWh")
                else None
            )
            report = stats(
                [(age, x[2]) for age, x in reversed(points)], days, price, tr
            )
            if len(rows) == 20000:
                report += " · " + tr("последние 20 000", "latest 20,000")
            rows = [r for r in rows if r["age"] < days][:30]
            vals = [unpack(r["data"])[2] for r in rows]
            return await show(
                name
                + "\n"
                + str(days)
                + tr(" дн. ", " days ")
                + report
                + "\nUTC\n"
                + "\n".join(
                    f"{r['stamp']:%d.%m %H:%M} {v}" for r, v in zip(rows, vals)
                ),
                ("sensors",),
            )

    async def tick(self):
        s = self.s
        now = time.time()
        if "pending" in s:
            code, end, interval, next_poll = s["pending"]
            if now < next_poll:
                return
            s["pending"][3] = now + interval
            await self.save()
            if now > end:
                del s["pending"]
                await self.save()
                return await tg(
                    "sendMessage",
                    chat_id=self.id,
                    text=self.tr("Код истёк. /start", "Code expired. /start"),
                )
            t = await oauth(
                "token",
                grant_type="device_code",
                code=code,
                client_secret=env["YANDEX_CLIENT_SECRET"],
            )
            if t:
                del s["pending"]
                s["session"] = secrets.token_hex(12)
                journal(s, "🔑 OAuth")
                await self.token(t)
                await self.handle(["home"])
            return
        if not s.get("access"):
            return
        dt = local(s)
        minute = dt.strftime("%Y%m%d%H%M")
        if s.get("minute") == minute:
            return
        info = await self.api()
        s["minute"] = minute
        await self.save()
        names = {d["id"]: d["name"] for d in info.get("devices", [])}
        changes = []
        rows = []
        notices = []
        last = s.setdefault("last", {})
        for i, k, v, u in readings(info):
            key = i + "|" + k
            old = last.get(key)
            if old == v:
                continue
            last[key] = v
            rows.append((self.id, key, pack([names[i], k, v, u])))
            changes.append((key, old, v))
            if old is not None and key in s.get("alerts", []):
                if now - s.setdefault("sent", {}).get(key, 0) >= 300:
                    notices.append(
                        f"{names[i]} · {pretty(k, s.get('en'))} {old} → {v} {u}"
                    )
                    s["sent"][key] = now
        if s.get("year") and s.get("day") != dt.date().isoformat():
            samples = [
                (self.id, i + "|" + k, pack([names[i], k, v, u]))
                for i, k, v, u in readings(info)
                if type(v) in (float, int)
            ]
            if samples:
                await db.executemany(
                    "INSERT INTO daily(uid,sensor,data) VALUES($1,$2,$3)", samples
                )
                s["day"] = dt.date().isoformat()
        if rows:
            await db.executemany(
                "INSERT INTO history(uid,sensor,data) VALUES($1,$2,$3)", rows
            )
        notices.extend(alarms(s, info, now, self.tr))
        clock = dt.strftime("%H:%M")
        if (
            (clock == "09:00" and s.get("morning"))
            or (clock == "20:00" and s.get("evening"))
            or (clock == "10:00" and dt.weekday() == 0 and s.get("weekly"))
        ):
            notices.append(summary(info, s, self.tr))
            if clock == "10:00":
                count = await db.fetchval(
                    "SELECT count(*) FROM history WHERE uid=$1 AND stamp>now()-interval '7 days'",
                    self.id,
                )
                notices.append(
                    self.tr("Изменений за неделю", "Changes this week") + f" · {count}"
                )
        for rule in s.get("rules", {}).values():
            try:
                hit = due(rule, dt, changes, last, s)
                if hit:
                    await self.run(
                        rule["otherwise"] if hit == "else" else rule["target"]
                    )
                    if hit != "else" and rule.get("then"):
                        await self.run(rule["then"])
                    journal(s, "⏰ " + rule["name"])
                    if rule.get("notify"):
                        notices.append("✅ " + rule["name"])
            except Exception as e:
                error(e)
                notices.append("⚠️ " + rule["name"])
        await self.save()
        if notices and not quiet(dt.hour, s.get("from", 23), s.get("to", 8)):
            await tg("sendMessage", chat_id=self.id, text="\n".join(notices)[:4000])


locks = defaultdict(asyncio.Lock)
limit = asyncio.Semaphore(12)


async def process(uid, msg=None, cb=None):
    async with locks[uid], limit:
        try:
            raw = await db.fetchval("SELECT data FROM users WHERE id=$1", uid)
            if not msg and not raw:
                return
            u = User(
                uid,
                unpack(raw)
                if raw
                else dict(
                    en=not msg["from"].get("language_code", "ru").startswith("ru")
                ),
            )
            if not msg:
                if (
                    u.s.get("access")
                    and not u.s.get("revoked")
                    and await cache.get(f"pause:{uid}")
                ):
                    return
                if not u.s.get("revoked"):
                    return await u.tick()
                return
            if cb:
                key, index = cb["data"].split(".")
                raw = await cache.get(f"{uid}:{key}")
                if not raw:
                    return await u.handle(["home"], msg["message_id"])
                session, actions = unpack(raw)
                if session != u.s.get("session"):
                    raise ValueError()
                args = actions[int(index)]
                if index.startswith("-") or not await cache.delete(f"{uid}:{key}"):
                    return
                await u.handle(args, msg["message_id"])
            elif (
                u.s.get("input") and msg.get("text") and not msg["text"].startswith("/")
            ):
                await u.handle(["answer", msg["text"]])
            else:
                await u.handle(
                    [
                        {
                            "/admin": "admin",
                            "/help": "help",
                            "/delete": "delete",
                            "/language": "lang",
                        }.get(msg.get("text"), "home")
                    ]
                )
        except Exception as e:
            error(e)
            if not msg and isinstance(e, httpx.HTTPError):
                await cache.setex(f"pause:{uid}", 30, "1")
            if (
                isinstance(e, httpx.HTTPStatusError)
                and e.response.status_code == 401
                and e.response.url.host == "api.iot.yandex.net"
            ):
                if not u.s.get("revoked"):
                    u.s["revoked"] = True
                    await u.save()
                    return await tg(
                        "sendMessage",
                        chat_id=uid,
                        text=u.tr(
                            "Доступ отозван. /delete удалит данные. Затем /start для нового подключения.",
                            "Access revoked. Use /delete to erase data, then /start to reconnect.",
                        ),
                    )
            if msg:
                await tg(
                    "sendMessage",
                    chat_id=uid,
                    text="⚠️ Ошибка или меню устарело / Error or expired menu. /start · /help · /delete",
                )


async def background():
    clean = 0
    while True:
        try:
            if time.time() > clean:
                await db.execute(
                    "DELETE FROM history WHERE stamp < now()-interval '30 days'"
                )
                await db.execute(
                    "DELETE FROM daily WHERE stamp < now()-interval '365 days'"
                )
                clean = time.time() + 3600
            await cache.setex("watchdog", 180, "1")
            ids = await db.fetch("SELECT id FROM users")
            await asyncio.gather(*(process(r["id"]) for r in ids))
        except Exception as e:
            error(e)
        await asyncio.sleep(5)


def private(msg, sender):
    chat = msg.get("chat", {})
    return (
        chat.get("type") == "private"
        and chat.get("id") == sender.get("id")
        and not sender.get("is_bot")
    )


async def main():
    global db, client, cache, cipher
    cipher = Fernet(env["DATA_KEY"].encode())
    db = await asyncpg.create_pool(
        host="db",
        user="postgres",
        password=env["POSTGRES_PASSWORD"],
        database="postgres",
        min_size=1,
        max_size=6,
    )
    await db.execute("""CREATE TABLE IF NOT EXISTS users(id bigint PRIMARY KEY,data bytea NOT NULL);
 CREATE TABLE IF NOT EXISTS history(uid bigint REFERENCES users(id) ON DELETE CASCADE,stamp timestamptz DEFAULT now(),sensor text,data bytea);
 CREATE TABLE IF NOT EXISTS daily(uid bigint REFERENCES users(id) ON DELETE CASCADE, stamp timestamptz DEFAULT now(),sensor text,data bytea);
 CREATE INDEX IF NOT EXISTS daily_idx ON daily(uid,sensor,stamp DESC);
 CREATE INDEX IF NOT EXISTS readings_idx ON history(uid,sensor,stamp DESC);""")
    cache = Redis(host="redis")
    client = httpx.AsyncClient(timeout=35)
    me = await tg("getMe")
    print(me["username"])
    for lang, labels in [
        ("", ("Home", "Guide", "Switch language", "Delete data")),
        ("ru", ("Дом", "Инструкция", "Сменить язык", "Удалить данные")),
    ]:
        await tg(
            "setMyCommands",
            language_code=lang,
            commands=[
                dict(command=k, description=v)
                for k, v in zip(("start", "help", "language", "delete"), labels)
            ],
        )
    worker = asyncio.create_task(background())
    offset = 0
    while not worker.done():
        try:
            updates = await tg(
                "getUpdates",
                offset=offset,
                timeout=25,
                allowed_updates=["message", "callback_query"],
            )
            await cache.setex("poll", 180, "1")
            for update in updates:
                offset = update["update_id"] + 1
                cb = update.get("callback_query")
                msg = (cb or update).get("message") or {}
                sender = (cb or msg).get("from", {})
                if private(msg, sender):
                    uid = sender["id"]
                    if cb:
                        await tg("answerCallbackQuery", callback_query_id=cb["id"])
                    bucket = f"rate:{uid}:{int(time.time())}"
                    count = await cache.incr(bucket)
                    if count == 1:
                        await cache.expire(bucket, 3)
                    if count <= 5:
                        await process(uid, msg, cb)
        except Exception as e:
            error(e)
            await asyncio.sleep(2)


if __name__ == "__main__":
    asyncio.run(main())
