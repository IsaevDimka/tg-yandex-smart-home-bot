from datetime import timedelta
import hashlib, time
from statistics import mean
from home import readings, chart, triggered

RU = dict(
    brightness="Яркость",
    temperature="Температура",
    humidity="Влажность",
    volume="Громкость",
    battery_level="Заряд",
    power="Мощность",
    electricity_meter="Счётчик",
    amperage="Ток",
    voltage="Напряжение",
    open="Открытие",
    motion="Движение",
    water_leak="Протечка",
    illumination="Освещённость",
    co2_level="Уровень CO₂",
    pressure="Давление",
    thermostat="Термостат",
    fan_speed="Скорость",
    heat="Нагрев",
    cool="Охлаждение",
    auto="Авто",
    mute="Без звука",
    pause="Пауза",
    channel="Канал",
    online="В сети",
    offline="Не в сети",
    color="Цвет",
    temperature_k="Цветовая температура",
    work_speed="Скорость",
    mode="Режим",
    opened="Открыто",
    closed="Закрыто",
    leak="Протечка",
    dry="Сухо",
    low="Низкий",
    medium="Средний",
    high="Высокий",
    scene="Сцена",
    water_level="Уровень воды",
    pm2_5_density="Частицы PM2.5",
    energy="Энергия",
    input_source="Вход",
    oscillation="Поворот",
    backlight="Подсветка",
    locked="Заблокировано",
    unlocked="Разблокировано",
)
UNITS = dict(
    celsius="°C",
    percent="%",
    watt="W",
    kilowatt_hour="kWh",
    volt="V",
    ampere="A",
    lux="lx",
    kelvin="K",
)


def label(x, en=False):
    return (
        " ".join(
            (w if en else RU.get(w, w)).replace("_", " ") for w in str(x).split()
        ).capitalize()
        if str(x).isascii()
        else " ".join(RU.get(w, w) if not en else w for w in str(x).split())
    )


def power(d):
    for c in d.get("capabilities") or []:
        if c["type"].endswith(".on_off"):
            return (c.get("state") or {}).get("value")


def homes(info):
    result = {h["id"]: h["name"] for h in info.get("households") or []}
    for d in (info.get("rooms") or []) + (info.get("devices") or []):
        if d.get("household_id"):
            result.setdefault(d["household_id"], "🏠 " + str(len(result) + 1))
    return result


def scoped(info, h):
    if not h or h not in homes(info):
        return info
    rooms = [r for r in info.get("rooms", []) if r.get("household_id") == h]
    ids = {r["id"] for r in rooms}
    return dict(
        info,
        rooms=rooms,
        devices=[
            d
            for d in info.get("devices", [])
            if d.get("household_id") == h
            or (not d.get("household_id") and d.get("room") in ids)
        ],
    )


def summary(info, s, tr):
    view = scoped(info, s.get("house"))
    ds = view["devices"]
    name = homes(info).get(s.get("house"), tr("Мой дом", "My home"))
    lines = ["🏠 " + name]
    values = list(readings(view))
    for key, icon, unit in [
        ("temperature", "🌡", "°C"),
        ("humidity", "💧", "%"),
        ("power", "⚡", "W"),
    ]:
        vs = [
            v
            for _, k, v, u in values
            if k == key
            and type(v) in (float, int)
            and (not u or UNITS.get(u, u) == unit)
        ]
        if vs:
            lines.append(
                f"{icon} {label(key, s.get('en'))} · {(sum(vs) if key == 'power' else mean(vs)):.1f} {unit}"
            )
    for kind, title in [
        ("light", "💡 " + tr("Свет", "Lights")),
        ("socket", "🔌 " + tr("Розетки", "Sockets")),
    ]:
        group = [d for d in ds if kind in d["type"]]
        if group:
            lines.append(
                f"{title} · {sum(power(d) is True for d in group)}/{len(group)}"
            )
    low = sum(
        "battery" in k and isinstance(v, (int, float)) and v <= 20
        for _, k, v, _ in values
    )
    offline = sum(d.get("state") == "offline" for d in ds)
    lines.append(f"🔋 ≤20% · {low}    🔴 {tr('Не в сети', 'Offline')} · {offline}")
    return "\n".join(lines)


def digest(pin, salt):
    return hashlib.scrypt(
        pin.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1
    ).hex()


def matches(c, last):
    v = last.get(c["key"])
    if c["op"] == "Δ":
        return False
    return isinstance(v, (float, int)) and (
        v > c["n"] if c["op"] == ">" else v < c["n"]
    )


def due(rule, dt, changes, last, s):
    if not rule["on"]:
        return False
    if rule.get("pending") and dt.timestamp() >= rule["pending"]:
        rule.pop("pending")
        return True
    if dt.weekday() not in rule.get("days", range(7)):
        return False
    clock = dt.strftime("%H:%M")
    start, end = rule.get("window", [0, 0])
    if start != end and not (
        start <= dt.hour < end if start < end else dt.hour >= start or dt.hour < end
    ):
        return False
    if "sun" in rule:
        from astral import Observer
        from astral.sun import sunrise, sunset

        if not s.get("geo"):
            return False
        try:
            hit = clock == (sunrise if rule["sun"] == 0 else sunset)(
                Observer(*s["geo"]), date=dt.date(), tzinfo=dt.tzinfo
            ).strftime("%H:%M")
        except ValueError:
            return False
    elif "at" in rule:
        h, m = map(int, rule["at"].split(":"))
        delta = dt.hour * 60 + dt.minute - h * 60 - m
        hit = delta == 0 or bool(
            rule.get("repeat") and delta > 0 and delta % rule["repeat"] == 0
        )
    else:
        tests = [rule] + rule.get("extra", [])
        edges = [any(triggered(c, *v) for v in changes) for c in tests]
        hit = any(edges) and (
            rule.get("any")
            or all(edge or matches(c, last) for c, edge in zip(tests, edges))
        )
        if (
            not hit
            and rule.get("otherwise")
            and any(k in {c["key"] for c in tests} for k, _, _ in changes)
            and all(c["op"] != "Δ" for c in tests)
        ):
            combine = any if rule.get("any") else all
            old = dict(last)
            old.update({k: v for k, v, _ in changes})
            if combine(matches(c, old) for c in tests) and not combine(
                matches(c, last) for c in tests
            ):
                return "else"
    if hit and rule.get("delay"):
        rule.setdefault("pending", (dt + timedelta(minutes=rule["delay"])).timestamp())
        return False
    return bool(hit)


def stats(points, days, price, tr):
    vals = [(age, x) for age, x in points if type(x) in (float, int)]
    curr = [x for age, x in vals if age < days]
    prev = [x for age, x in vals if days <= age < 2 * days]
    if not curr:
        return tr("Нет числовых данных", "No numeric samples")
    stride = max(1, (len(curr) + 35) // 36)
    lines = [
        chart([mean(curr[i : i + stride]) for i in range(0, len(curr), stride)]),
        f"min {min(curr):g} · Ø {mean(curr):.2f} · max {max(curr):g}",
    ]
    if prev:
        lines.append(
            tr("К прошлому периоду", "vs previous")
            + f" · {mean(curr) - mean(prev):+.2f}"
        )
    if price and len(curr) > 1:
        used = sum(max(0, b - a) for a, b in zip(curr, curr[1:]))
        lines.append(f"Δ {used:.2f} kWh × {price:g} ≈ {used * price:.2f}")
    return "\n".join(lines)


def journal(s, text):
    s["log"] = (
        [time.strftime("%d.%m %H:%M ", time.gmtime()) + text] + s.get("log", [])
    )[:50]


def alarms(s, info, now, tr):
    notes = []
    state = s.setdefault("watch", {})
    for d in info["devices"]:
        k = d["id"] + "|offline"
        offline = d.get("state") == "offline"
        if offline != state.get(k, False) and s.get("offline"):
            notes.append(
                d["name"] + " · " + tr("Не в сети", "Offline")
                if offline
                else d["name"] + " · " + tr("В сети", "Online")
            )
        state[k] = offline
    for key, alarm in s.get("limits", {}).items():
        val = s.get("last", {}).get(key)
        active = (
            matches(alarm, s["last"])
            if alarm["op"] != "event"
            else val in ("opened", "open", "leak", "detected", True)
        )
        if not active:
            alarm.pop("since", None)
            alarm.pop("sent", None)
        elif (
            now - alarm.setdefault("since", now) >= alarm.get("wait", 0)
            and not alarm.get("sent")
            and now - alarm.get("previous", 0) >= 300
        ):
            notes.append("⚠️ " + alarm["name"] + " · " + str(val))
            alarm.update(previous=now, sent=True)
    return notes
