import csv
import io
import math
from datetime import datetime, timedelta, timezone


def local(s):
    return datetime.now(timezone(timedelta(hours=s.get("tz", 3))))


def quiet(hour, a, b):
    return a <= hour < b if a <= b else hour >= a or hour < b


def readings(info):
    for d in info.get("devices", []):
        for p in d.get("properties") or []:
            v = p.get("state") or {}
            if "value" in v:
                yield (
                    d["id"],
                    v["instance"],
                    v["value"],
                    (p.get("parameters") or {}).get("unit", "").split(".")[-1],
                )


def controls(d, *, en=False):
    for cap in d.get("capabilities") or []:
        t = cap["type"]
        kind = t.split(".")[-1]
        p = cap.get("parameters") or {}
        st = cap.get("state") or {}
        i = p.get("instance") or st.get("instance", "on")
        values = []
        if kind in ("on_off", "toggle"):
            on, off = ("Turn on", "Turn off") if en else ("Включить", "Выключить")
            suffix = "" if kind == "on_off" else f" · {i}"
            values = [
                (label + suffix, i, v)
                for label, v in [(f"🟢 {on}", True), (f"⚫ {off}", False)]
                if v or not p.get("split", False)
            ]
        elif kind == "mode":
            values = [(i + " " + m["value"], i, m["value"]) for m in p.get("modes", [])]
        elif kind == "range":
            r = p.get("range") or {}
            if "min" in r and "max" in r:
                a, b = r["min"], r["max"]
                step = r.get("precision") or 1
                x = st.get("value") if isinstance(st.get("value"), (int, float)) else a
                for v in sorted(
                    set(
                        [
                            a,
                            b,
                            max(a, x - step),
                            min(b, x + step),
                            a + round((b - a) / 2 / step) * step,
                        ]
                    )
                ):
                    values.append((f"{i} {v:g}", i, round(v, 5)))
        elif kind == "color_setting":
            model = p.get("color_model")
            for icon, rgb, h in [
                ("🔴", 16711680, 0),
                ("🟢", 65280, 120),
                ("🔵", 255, 240),
                ("🟡", 16776960, 60),
                ("🟣", 16711935, 300),
            ]:
                if model in ("rgb", "hsv"):
                    values.append(
                        (
                            icon,
                            model,
                            rgb if model == "rgb" else dict(h=h, s=100, v=100),
                        )
                    )
            k = p.get("temperature_k") or {}
            if "min" in k and "max" in k:
                values.extend(
                    (str(v) + "K", "temperature_k", v) for v in [k["min"], k["max"]]
                )
            values.extend(
                (m["id"], "scene", m["id"])
                for m in (p.get("color_scene") or {}).get("scenes", [])
            )
        for label, inst, val in values:
            yield label, dict(type=t, state=dict(instance=inst, value=val))


def snapshot(info):
    result = []
    for d in info.get("devices", []):
        actions = [
            dict(
                type=c["type"], state={k: c["state"][k] for k in ("instance", "value")}
            )
            for c in d.get("capabilities") or []
            if c["type"].split(".")[-1]
            in ("on_off", "range", "toggle", "mode", "color_setting")
            and (c.get("state") or {}).get("value") is not None
        ]
        if actions:
            result.append(dict(id=d["id"], actions=actions))
    return result


def chart(vals):
    vals = [v for v in vals if isinstance(v, (int, float)) and math.isfinite(v)]
    if not vals:
        return "—"
    lo, hi = min(vals), max(vals)
    return (
        "".join("▁▂▃▄▅▆▇█"[round((v - lo) * 7 / (hi - lo or 1))] for v in vals)
        + f" [{lo:g} … {hi:g}]"
    )


def export(rows):
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["UTC", "Device", "Sensor", "Value", "Unit"])
    for row in rows:
        w.writerow(
            [
                "'" + v
                if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@"))
                else v
                for v in row
            ]
        )
    return out.getvalue().encode("utf-8-sig")


def triggered(rule, key, old, new):
    if rule["key"] != key or old is None or old == new:
        return False
    if rule["op"] == "Δ":
        return True
    if not all(isinstance(v, (float, int)) for v in (old, new)):
        return False
    n = rule["n"]
    return old <= n < new if rule["op"] == ">" else old >= n > new
