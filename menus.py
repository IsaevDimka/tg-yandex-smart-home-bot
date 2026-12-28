import asyncio, secrets, time
from features import digest, homes, label, journal


class Menus:
    async def extra(self, a, p, page):
        s = self.s
        tr, add, show = self.tr, self.add, self.show
        home = ("home",)
        settings = ("settings",)

        async def go(*args):
            return await self.handle(args, self.mid)

        if a == "feedback":
            return await show(
                tr(
                    "Оставить отзыв или сообщить об ошибке",
                    "Send feedback or report a bug",
                )
                + "\nhttps://github.com/IsaevDimka/tg-yandex-smart-home-bot/issues/new\n"
                + tr(
                    "Обсуждения публичные. Не публикуйте коды и данные дома.",
                    "Issues are public. Keep codes and home details private.",
                ),
                home,
            )
        if a == "log":
            return await show("UTC\n" + "\n".join(s.get("log", [])), settings)
        if a == "houses":
            add(tr("Все дома", "All homes"), "house", None)
            for i, n in homes(await self.api()).items():
                add(n, "house", i)
            return await show(
                tr("Фильтр комнат и избранного", "Rooms and favorites filter"),
                home,
                page,
            )
        if a == "house":
            s["house"] = p[0]
            return await go("home")
        if a == "pref":
            s[p[0]] = not s.get(p[0])
            return await go("settings")
        if a == "input":
            s["input"] = p[0]
            add(tr("Отмена", "Cancel"), "settings")
            return await show(
                tr("Отправьте цену за кВт·ч", "Send price per kWh")
                if p[0] == "price"
                else tr(
                    "Отправьте широту и долготу города через пробел. Например 55.75 37.62",
                    "Send city latitude and longitude separated by a space. Example 55.75 37.62",
                ),
                settings,
            )
        if a == "answer":
            field = s.pop("input")
            vals = [float(v.replace(",", ".")) for v in p[0].split()]
            if (
                field == "geo"
                and len(vals) == 2
                and abs(vals[0]) <= 90
                and abs(vals[1]) <= 180
            ):
                s[field] = vals
            elif field == "price" and len(vals) == 1 and 0 <= vals[0] <= 100000:
                s[field] = vals[0]
            else:
                raise ValueError()
            return await go("settings")
        if a == "guard":
            target, title = p
            add(tr("Подтвердить", "Confirm"), "pin", "", target)
            return await show("⚠️ " + title, home)
        if a == "pin":
            digits, target = p
            setup = target == ["setpin"]
            if s.get("pin") and setup:
                return await go("settings")
            if setup or s.get("pin"):
                if time.time() < s.get("locked", 0):
                    return await show(
                        tr("Повторите через 10 минут", "Try again in 10 minutes"), home
                    )
                if len(digits) < 6:
                    for n in "1234567890":
                        add(n, "pin", digits + n, target)
                    add("⌫", "pin", digits[:-1], target)
                    return await show(
                        (tr("Создайте PIN", "Set PIN") if setup else "PIN")
                        + " · "
                        + "●" * len(digits)
                        + "○" * (6 - len(digits)),
                        home,
                    )
                salt = secrets.token_hex(16) if setup else s["pin"][0]
                hashed = await asyncio.to_thread(digest, digits, salt)
                if setup:
                    s["pin"] = [salt, hashed]
                    s["session"] = secrets.token_hex(12)
                    return await go("settings")
                if not secrets.compare_digest(hashed, s["pin"][1]):
                    s["fails"] = s.get("fails", 0) + 1
                    if s["fails"] >= 5:
                        s.update(locked=time.time() + 600, fails=0)
                    return await show(tr("Неверный PIN", "Incorrect PIN"), home)
                s["fails"] = 0
            if target[0] == "unset":
                s.pop("pin", None)
                s["session"] = secrets.token_hex(12)
                return await go("settings")
            return await self.handle(target, self.mid, verified=True)
        if a == "bulk":
            await self.api("devices/actions", {"devices": p[0]})
            journal(s, p[1])
            return await go("home")
        if a == "clear_limit":
            s.get("limits", {}).pop(p[0], None)
            return await go("sensor", *p)
        if a == "limit":
            key, name, val, op, n = p
            if op != "event":
                for delta in [-10, -1, -0.1, 0.1, 1, 10]:
                    add(f"{delta:+}", "limit", key, name, val, op, round(n + delta, 2))
            for delay in [0, 600]:
                add(
                    "✅ " + (tr("Сразу", "Now") if not delay else "10 min"),
                    "save_limit",
                    key,
                    name,
                    val,
                    op,
                    n,
                    delay,
                )
            return await show(f"{name} {op} {n}", ("sensor", *p[:3]))
        if a == "save_limit":
            key, name, val, op, n, delay = p
            s.setdefault("limits", {})[key] = dict(
                key=key, name=name, op=op, n=n, wait=delay
            )
            return await go("sensor", *p[:3])
        if a == "sun":
            if not s.get("geo"):
                return await go("input", "geo")
            for n, t in enumerate([tr("Восход", "Sunrise"), tr("Закат", "Sunset")]):
                add(t, "target", dict(sun=n, name=t))
            return await show(tr("Местное время", "Local time"), ("rules",))
        if a == "edit":
            k, field, *v = p
            r = s["rules"][k]
            back = ("rule", k)
            if field == "days":
                days = r.setdefault(field, list(range(7)))
                if v:
                    (days.remove if v[0] in days else days.append)(v[0])
                for n, t in enumerate(
                    (
                        (
                            "Mo Tu We Th Fr Sa Su"
                            if s.get("en")
                            else "Пн Вт Ср Чт Пт Сб Вс"
                        ).split()
                    )
                ):
                    add(("✅ " if n in days else "◻ ") + t, "edit", k, field, n)
            elif field == "window":
                if len(v) == 2:
                    r[field] = v
                    return await go(*back)
                for h in range(24):
                    add(str(h), "edit", k, field, *v, h)
                return await show(
                    tr("До", "Until") if v else tr("С", "From"), back, page
                )
            elif field in ("delay", "repeat"):
                if v:
                    r[field] = v[0]
                    r.pop("pending", None)
                    return await go(*back)
                for n in (0, 1, 5, 10, 15, 30, 60, 120, 240):
                    add(f"{n} min", "edit", k, field, n)
            elif field in ("otherwise", "then"):
                if v:
                    if v[0]:
                        r[field] = v[0]
                    else:
                        r.pop(field, None)
                    return await go(*back)
                add("✖", "edit", k, field, None)
                for scene in (await self.api()).get("scenarios") or []:
                    add(scene["name"], "edit", k, field, scene["id"])
            elif field == "condition":
                if v:
                    if v[0] == "reset":
                        r.pop("extra", None)
                    else:
                        r["any"] = not r.get("any")
                    return await go(*back)
                add("AND ↔ OR", "edit", k, field, "switch")
                add("✖", "edit", k, field, "reset")
                add("➕", "pick", k)
            else:
                r[field] = not r.get(field)
                return await go(*back)
            return await show(label(field, s.get("en")), back, page)
        if a == "attach":
            k, condition = p
            s["rules"][k].setdefault("extra", []).append(condition)
            return await go("rule", k)
        raise ValueError()
