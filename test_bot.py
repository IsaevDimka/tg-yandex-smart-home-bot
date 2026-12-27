import unittest
from unittest.mock import AsyncMock, patch
import bot
from home import quiet, controls, chart, export, triggered, snapshot, readings

lamp = {
    "name": "Lamp",
    "id": "123",
    "room": "r",
    "type": "light",
    "capabilities": [
        {
            "type": "devices.capabilities.on_off",
            "state": {"instance": "on", "value": True},
        },
        {
            "type": "devices.capabilities.range",
            "parameters": {"instance": "brightness", "range": {"min": 1, "max": 100}},
            "state": {"instance": "brightness", "value": 100},
        },
    ],
    "properties": [{"state": {"instance": "temperature", "value": 21}}],
}
info = {
    "devices": [lamp],
    "rooms": [{"id": "r", "name": "Room"}],
    "scenarios": [{"id": "a", "name": "Night"}],
}


class Tests(unittest.IsolatedAsyncioTestCase):
    def test_private(self):
        for typ, uid, want in [
            ("private", 1, True),
            ("group", 1, False),
            ("private", 2, False),
        ]:
            self.assertEqual(
                bot.private({"chat": {"type": typ, "id": uid}}, {"id": 1}), want
            )

    def test_power_labels(self):
        for en, labels in [
            (False, ["🟢 Включить", "⚫ Выключить"]),
            (True, ["🟢 Turn on", "⚫ Turn off"]),
        ]:
            buttons = list(controls(lamp, en=en))[:2]
            self.assertEqual([label for label, _ in buttons], labels)
            self.assertEqual(
                [a["state"] for _, a in buttons],
                [dict(instance="on", value=True), dict(instance="on", value=False)],
            )

    def test_control(self):
        actions = list(controls(lamp))
        self.assertFalse(actions[1][1]["state"]["value"])
        self.assertEqual(actions[-1][1]["state"]["value"], 100)
        self.assertEqual(len(snapshot(info)[0]["actions"]), 2)

    def test_history(self):
        self.assertEqual(list(readings(info))[0][2], 21)
        self.assertIn("█", chart([1, 3]))
        self.assertIn(b"'=bad", export([["=bad"]]))

    def test_trigger(self):
        rule = dict(key="x", op=">", n=20)
        self.assertTrue(triggered(rule, "x", 20, 21))
        self.assertFalse(triggered(rule, "x", None, 21))
        self.assertFalse(triggered(rule, "x", 21, 22))
        self.assertTrue(quiet(0, 23, 8))
        self.assertFalse(quiet(8, 23, 8))

    async def test_menus(self):
        for lang in [True, False]:
            u = bot.User(1, dict(en=lang, access="x"))
            u.info = info
            u.save = AsyncMock()
            with (
                patch.object(bot, "tg", AsyncMock()),
                patch.object(bot, "cache", AsyncMock(), create=True),
                patch.object(
                    bot, "cipher", bot.Fernet(bot.Fernet.generate_key()), create=True
                ),
            ):
                for args in [
                    ["home"],
                    ["rooms"],
                    ["room", "r"],
                    ["device", "123", ["room", "r"]],
                    ["snapshot"],
                    ["scenes"],
                    ["settings"],
                    ["rules"],
                    ["sensors"],
                    ["trigger", "123|temperature", "Lamp", 21],
                    ["minute", 12],
                ]:
                    u.menu = []
                    await u.handle(args)
                    self.assertTrue(u.menu)
                    self.assertNotIn(b'"access"', bot.pack(u.s))

    async def test_isolation(self):
        with (
            patch.object(bot, "tg", AsyncMock()),
            patch.object(bot, "db", AsyncMock(), create=True),
            patch.object(bot, "cache", AsyncMock(), create=True),
            patch.object(
                bot, "cipher", bot.Fernet(bot.Fernet.generate_key()), create=True
            ),
            patch.object(bot.User, "handle", AsyncMock()) as handle,
        ):
            bot.db.fetchval.return_value = bot.pack({"session": "one"})
            bot.cache.get.return_value = bot.pack(["old", [["erase"]]])
            await bot.process(42, {"message_id": 17}, {"data": "abc.0"})
            bot.cache.get.assert_awaited_once_with("42:abc")
            handle.assert_not_awaited()
