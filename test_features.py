import unittest
from unittest.mock import AsyncMock, patch
from datetime import datetime, timezone
from features import summary, due, stats, alarms, digest, scoped
from test_bot import lamp, info
import bot


def tr(a, b):
    return b


class Features(unittest.IsolatedAsyncioTestCase):
    def test_summary(self):
        view = dict(
            info,
            devices=[
                dict(lamp, household_id="x"),
                dict(lamp, id="2", household_id="y"),
            ],
        )
        self.assertEqual(len(scoped(view, "x")["devices"]), 1)
        self.assertIn("1/1", summary(view, dict(house="x"), tr))

    def test_price(self):
        text = stats([(1.5, 1), (0.9, 10), (0.1, 13)], 1, 5, tr)
        self.assertIn("15.00", text)
        self.assertIn("previous", text)

    def test_alarms(self):
        alarm = dict(op="event", wait=600, name="Door")
        s = dict(limits={"d": alarm}, last={"d": "opened"})
        self.assertFalse(alarms(s, info, 1000, tr))
        self.assertTrue(alarms(s, info, 1600, tr))
        self.assertFalse(alarms(s, info, 1800, tr))

    def test_rules(self):
        dt = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
        r = dict(on=True, key="temp", op=">", n=21, extra=[dict(key="h", op="<", n=50)])
        args = (dt, [("temp", 20, 22)], dict(temp=22, h=60), {})
        self.assertFalse(due(r, *args))
        self.assertTrue(due(dict(r, any=True), *args))
        self.assertTrue(
            due(dict(on=True, at="10:00", repeat=60, window=[10, 20]), *args)
        )
        self.assertFalse(due(dict(on=True, at="12:00", days=[4]), *args))
        self.assertFalse(due(dict(on=True, sun=0), *args[:-1], dict(geo=[55, 37])))
        r = dict(on=True, at="12:00", delay=5)
        self.assertFalse(due(r, *args))
        self.assertTrue(due(r, dt.replace(minute=5), [], {}, {}))

    async def test_tick(self):
        u = bot.User(
            1,
            dict(
                access="test",
                last={"123|temperature": 19},
                rules={
                    "a": dict(
                        on=True,
                        key="123|temperature",
                        op=">",
                        n=20,
                        target="night",
                        name="A",
                    )
                },
            ),
        )
        u.api = AsyncMock(return_value=info)
        u.run = AsyncMock()
        u.save = AsyncMock()
        with (
            patch.object(bot, "db", AsyncMock(), create=True),
            patch.object(bot, "pack", return_value=b""),
        ):
            await u.tick()
            await u.tick()
            u.run.assert_awaited_once_with("night")

    async def test_pin(self):
        salt = "ab" * 16
        u = bot.User(1, dict(access="test", pin=[salt, digest("123456", salt)]))
        u.run = AsyncMock()
        u.show = AsyncMock()
        await u.handle(["run", "night", "Night"])
        u.run.assert_not_called()
        await u.handle(["pin", "000000", ["run", "night", "Night"]])
        u.run.assert_not_called()
        await u.handle(["pin", "123456", ["run", "night", "Night"]])
        u.run.assert_awaited_once_with("night")
