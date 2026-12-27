"""Optional Telegram profile setup for the hosted instance."""

import asyncio
import json
import bot


async def main():
    async with bot.httpx.AsyncClient(timeout=30) as bot.client:
        for lang, name, short, desc in [
            (
                "",
                "Home Remote · Yandex Smart Home",
                "Control your Yandex smart home from Telegram. Rooms, scenes and sensor alerts. Independent project.",
                "🏠 Your home in Telegram\n\nDim the lights, run a scene or check the temperature. Set daily schedules and get notified when sensors change.\n\nTap Start, then Connect Yandex. Enter your code on the Yandex website. Use /help for instructions.",
            ),
            (
                "ru",
                "Пульт · Умный дом Яндекса",
                "Управляйте домом из Telegram. Комнаты, сценарии и уведомления от датчиков. Независимый проект.",
                "🏠 Ваш дом в Telegram\n\nПриглушите свет, запустите сценарий или проверьте температуру. Настройте расписание и получайте уведомления об изменениях показаний датчиков.\n\nНажмите «Старт» → «Подключить Яндекс» и введите код на сайте Яндекса. Инструкция — /help.",
            ),
        ]:
            for method, key, value in [
                ("Name", "name", name),
                ("Description", "description", desc),
                ("ShortDescription", "short_description", short),
            ]:
                try:
                    await bot.tg("setMy" + method, language_code=lang, **{key: value})
                    print(
                        lang,
                        method,
                        (await bot.tg("getMy" + method, language_code=lang))[key]
                        == value,
                    )
                except bot.httpx.HTTPStatusError as e:
                    print(e.response.json()["description"])
        try:
            with open("avatar.jpg", "rb") as f:
                print(
                    "avatar",
                    await bot.tg(
                        "setMyProfilePhoto",
                        photo=json.dumps(dict(type="static", photo="attach://avatar")),
                        files={"avatar": ("avatar.jpg", f, "image/jpeg")},
                    ),
                )
        except bot.httpx.HTTPStatusError as e:
            print(e.response.json()["description"])


if __name__ == "__main__":
    asyncio.run(main())
