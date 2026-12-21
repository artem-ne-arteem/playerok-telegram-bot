import os
import re
import secrets
from html import escape

import httpx
from PlayerokAPI.exceptions import ForbiddenError, NetworkError, NotFoundError
from screens import ShopScreens
from store import APPLE_AMOUNTS

HOME = [("⌂  Главное меню", "home")]
MODES = {"on": "🟢 Включено", "off": "⚪ Выключено", "preview": "🟡 Черновики"}


class Menu(ShopScreens):
    """One private control panel. Buttons contain opaque, single-screen IDs."""
    def __init__(self, shop):
        self.s = shop
        self.buttons = {}
        self.waiting = None
        self.catalog = {}
        self.mid = None

    @property
    def model(self):
        return self.s.get("model", os.getenv("POLZA_MODEL") or "openai/gpt-4o-mini")

    async def show(self, title, body, rows, waiting=None):
        keys = {}
        keyboard = []
        for row in rows:
            line = []
            for label, action in row:
                key = secrets.token_hex(6)
                keys[key] = action
                line.append({"text": label, "callback_data": key})
            keyboard.append(line)
        if len(body) > 3900:
            body = body[:3880] + "… (предпросмотр)"
        args = dict(chat_id=self.s.owner, parse_mode="HTML",
                    text=f"<b>{escape(title)}</b>\n\n{escape(body)}",
                    reply_markup={"inline_keyboard":keyboard},
                    link_preview_options={"is_disabled":True})
        if self.mid:
            try:
                await self.s.telegram("editMessageText", message_id=self.mid, **args)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code != 400:
                    raise
                self.mid = None
        if not self.mid:
            msg = await self.s.telegram("sendMessage", **args)
            self.mid = msg["message_id"]
        self.buttons, self.waiting = keys, waiting

    async def handle(self, update):
        cb = update.get("callback_query")
        msg = cb.get("message", {}) if cb else update.get("message", {})
        sender = (cb or msg).get("from", {}).get("id")
        if not sender or msg.get("chat", {}).get("id") != sender:
            return
        if not self.s.owner and not cb:
            await self.s.telegram("sendMessage", chat_id=sender, text=f"Твой OWNER_ID={sender}")
            return
        if sender != self.s.owner:
            return
        action = "home"
        if cb:
            action = self.buttons.get(cb.get("data")) if msg.get("message_id") == self.mid else None
            try:
                await self.s.telegram("answerCallbackQuery", callback_query_id=cb["id"],
                                      text="" if action else "Открываю актуальное меню")
            except httpx.HTTPError:
                pass
            if not action:
                self.mid, action = None, "home"
        else:
            self.mid = None
        text = msg.get("text", "").strip()
        try:
            if not cb and text not in ("/start","/menu","Меню","/cancel"):
                if self.waiting and text and text != "/pause":
                    if self.waiting.startswith("supply:"):
                        try:
                            await self.s.telegram("deleteMessage",chat_id=sender,message_id=msg["message_id"])
                        except Exception:
                            await self.s.notify("Не удалось удалить сообщение с товаром. Удали его вручную.")
                    return await self.accept(self.waiting, text)
                if text.startswith("/"):
                    return await self.show("🎛 Управление", await self.s.command(text), [HOME])
            await self.open(action)
        except (ForbiddenError, NetworkError, NotFoundError) as exc:
            if isinstance(exc, ForbiddenError):
                hint = "Playerok отказал в доступе (403). Проверь, что объявление опубликовано в подключённом профиле."
            elif isinstance(exc, NotFoundError):
                hint = "Объявление не найдено. Проверь ссылку."
            else:
                hint = "Не удалось связаться с Playerok. Попробуй обновить список позже."
            await self.show("🛍 Объявления",hint,[[("↻ Обновить","load")],
                            [("＋ По ссылке или ID","id"),("📦 Склад","warehouse")],HOME])
        except Exception as exc:
            code = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            hint = {401:"Проверь ключ доступа.", 402:"Проверь баланс Polza AI.",
                    429:"Слишком много запросов. Попробуй позже."}.get(code, "Проверь подключение и настройки.")
            await self.show("⚠️ Запрос не выполнен", f"{hint}\n{code or type(exc).__name__}", [HOME])

    async def accept(self, task, text):
        if task.partition(":")[0] in ("supply","cost","rate","kb","rename"):
            return await self.shop_input(task,text)
        if task == "id":
            link = re.fullmatch(r"https?://(?:www\.)?playerok\.com/products/([a-zA-Z0-9_-]{1,500})/?(?:[?#].*)?",text)
            if link and self.s.api:
                item = await self.s.api.items.get(slug=link.group(1))
                seller = self.s.me or await self.s.api.user_id()
                if not item.id or not item.user or not seller or item.user.id != seller or self.s.get("seller",seller)!=seller:
                    return await self.show("🛍 Объявления","Не удалось подтвердить, что это твой товар. Проверь ссылку.",[HOME],task)
                self.catalog[item.id] = f"{item.name} · {item.price:g} ₽"
                return await self.open("item:"+item.id)
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}",text):
                return await self.show("📦 Товар", "Пришли ID или ссылку https://playerok.com/products/… Для ссылок нужен вход через login.bat.", [HOME], task)
            return await self.open("item:"+text)
        if task.startswith("write:"):
            item = task.split(":",1)[1]
            await self.s.command(f"/set {item} {text}")
            return await self.open("item:"+item, "✅ Общий текст сохранён\n\n")
        if task == "model":
            if not re.fullmatch(r"[\w.-]+/[\w.:-]+",text):
                return await self.show("🧠 Модель", "Нужен ID вида openai/gpt-4o-mini", [HOME], task)
            self.s.put("model", text)
            return await self.open("ai","✅ Модель сохранена\n\n")
        if task == "prompt":
            await self.s.command("/prompt "+text)
            return await self.open("ai","✅ Инструкция сохранена\n\n")
        if task == "test":
            reply = await self.s.answer(text)
            return await self.show("💬 Пробный ответ", "Нужен ответ продавца" if reply == "HUMAN" else reply,
                                   [[("↻ Ещё вопрос","test")],[("‹ Polza AI","ai")],HOME])

    async def open(self, action, note=""):
        s = self.s
        kind, _, key = action.partition(":")
        saved = dict(s.db.execute("SELECT id,body FROM goods ORDER BY id"))
        ai, delivery = MODES[s.get("ai")], MODES[s.get("delivery")]
        apple = [i for i in saved if s.store.kind(i) in APPLE_AMOUNTS]
        apple_status = ""
        if apple:
            active = [i for i in apple if s.get("apple_since:"+i,"")]
            apple_status = f"\n🍎  Apple India · выдача {len(active)}/{len(apple)}"
            for product,amount in APPLE_AMOUNTS.items():
                ids = [i for i in apple if s.store.kind(i)==product]
                if ids:
                    apple_status += f"\n   {amount} ₹ · запас {sum(s.store.count(i) for i in ids)} шт."
        if kind == "home":
            left = s.db.execute("SELECT count(*) FROM stock WHERE deal IS NULL").fetchone()[0]
            return await self.show("🎛  Playerok  ·  Мой магазин",
                note + f"🛍  Товаров   {len(saved)}   ·   На складе   {left} шт.\n⚡  Общая выдача   {delivery}{apple_status}\n🤖  Polza AI   {ai}\n\n{s.health}",
                [[("🛍 Товары","goods"),("📦 Склад","warehouse")],
                 [("🛒 Заказы","orders"),("⚡ Автовыдача","delivery")],
                 [("💰 Финансы","finance"),("📈 Аналитика","ranking")],
                 [("🧠 База знаний","library"),("🔔 Уведомления","alerts")],
                 [("🤖 Polza AI","ai"),("📊 Статистика","stats")],
                 [("⚙️ Подключения","status"),("⏸ Пауза","pause")]])
        if kind == "pause":
            return await self.open("home", "⏸ "+await s.command("/pause")+"\n\n")
        if kind == "stats":
            return await self.show("📊  Статистика", s.stats(), [[("↻ Обновить","stats")],HOME])
        if kind == "status":
            return await self.show("⚙️  Подключения",
                f"Telegram  ·  🟢 На связи\nPlayerok  ·  {s.health}\nPolza AI  ·  " +
                ("Ключ добавлен" if os.getenv("POLZA_AI_API_KEY") else "Нет POLZA_AI_API_KEY") +
                "\n\nКлючи добавляй только в .env на компьютере. После изменения перезапусти бота.",
                [[("↻ Обновить","status")],HOME])
        if kind == "goods":
            return await self.show("📦  Товары",f"Настроено текстов выдачи · {len(saved)}\nВыбери объявление или добавь его по ID.",
                [[("🛍 Мои объявления","load")],[("📝 Мои тексты","saved:0"),("＋ По ID","id")],HOME])
        if kind == "load":
            if not s.api:
                return await self.show("📦  Объявления","Войди через login.bat и перезапусти бота. Можно настроить выдачу по ID вручную.",
                                       [[("＋ По ID","id")],[("‹ Товары","goods")],HOME])
            items = await s.listings()
            self.catalog = {i.id:f"{i.name} · {i.price:g} ₽" for i in items}
            if not self.catalog:
                return await self.show("🛍 Мои объявления",
                    "Playerok не вернул опубликованных товаров. Если объявление на модерации, дождись публикации и обнови список. Уже есть товар? Пришли его ссылку или ID.",
                    [[("↻ Обновить","load")],[("＋ По ссылке или ID","id")],[("📦 Склад","warehouse")],HOME])
            return await self.open("catalog:0")
        if kind in ("catalog","saved"):
            ids = list(self.catalog if kind=="catalog" else saved)
            start = int(key)
            rows = [[(("✅ " if x in saved else "")+self.catalog.get(x,x)[:50],"item:"+x)]
                    for x in ids[start:start+6]]
            nav = [(label,f"{kind}:{i}") for label,i in (("‹ Назад", start-6),("Далее ›",start+6)) if 0<=i<len(ids)]
            if nav:
                rows.append(nav)
            return await self.show("📦  Объявления" if kind=="catalog" else "📝  Мои тексты",
                f"Показано {start+1}–{min(start+6,len(ids))} из {len(ids)}" if ids else "Здесь пока пусто.",
                rows+[[("＋ По ID","id"),("‹ Товары","goods")],HOME])
        if kind == "item":
            if key in self.catalog and not s.get("name:"+key,""):
                s.put("name:"+key,self.catalog[key])
            rows = [[("✏️ Изменить" if key in saved else "＋ Добавить текст","write:"+key)]]
            rows.insert(0,[("📦 Склад","unit:"+key),("🧠 Знания","knowledge:"+key)])
            if key in saved:
                rows.append([("🗑 Удалить текст","remove:"+key)])
            return await self.show("📦  "+s.store.name(key)[:90],
                note+f"ID · {key}\n\n"+(saved.get(key) or "Общий текст не задан."),
                rows+[[("‹ Товары","goods")],HOME])
        if kind == "remove":
            return await self.show("Удалить текст выдачи?",f"ID · {key}\nОбъявление останется на Playerok.",
                                   [[("Удалить","delete:"+key),("Отмена","item:"+key)]])
        if kind == "delete":
            if s.store.kind(key)!="text":
                s.db.execute("UPDATE goods SET body='' WHERE id=?",(key,))
                return await self.open("item:"+key,"Общий текст убран. Выдача со склада сохранена.\n")
            await s.command("/remove "+key)
            return await self.open("item:"+key,"Текст удалён.\n")
        if kind == "delivery":
            return await self.show("⚡  Автовыдача",note+"Общая выдача · "+delivery+apple_status+
                "\n\nВыдача Apple управляется отдельно на складе. Только новые заказы. Передачу отметь вручную.",
                [[(f"🍎 Apple {APPLE_AMOUNTS[s.store.kind(i)]} ₹ · "+s.store.name(i)[:28],"unit:"+i)] for i in apple]+
                [[("⏹ Выключить общую","d:off")] if s.get("delivery")=="on" else [("▶ Включить общую","d:on")],
                 [("📦 Настроить товары","goods")],HOME])
        if kind == "d":
            if key=="on" and (not saved or not s.api):
                return await self.open("delivery","Сначала подключи Playerok и добавь текст товара.\n\n")
            await s.command("/delivery "+key)
            return await self.open("delivery")
        if kind == "ai":
            return await self.show("🤖  Polza AI",note+f"{ai}\nМодель · {self.model}\n\n"
                "Черновики видишь только ты. В авторежиме ответ сразу получит покупатель. Оба режима отправляют вопрос и инструкцию в Polza AI.",
                [[("📝 Инструкция","guide"),("🧠 Модель","model")],[("💬 Проверить ответ","test")],
                 [("🟡 Черновики","mode:preview"),("🟢 Авторежим","confirm")],
                 [("⏹ Выключить ИИ","mode:off")],HOME])
        if kind == "confirm":
            return await self.show("Включить автоответы?", "ИИ будет отвечать в личных чатах без твоего подтверждения.",
                                   [[("Да, включить","mode:on"),("Отмена","ai")]])
        if kind == "mode":
            result = await s.command("/ai "+key)
            return await self.open("ai","" if result.startswith("ИИ ") else result+"\n\n")
        if kind == "guide":
            return await self.show("📝  Инструкция",s.get("prompt","Пока нет инструкции."),
                                   [[("✏️ Изменить","prompt")],[("‹ Polza AI","ai")],HOME])
        if kind == "test" and (not os.getenv("POLZA_AI_API_KEY") or not s.get("prompt","")):
            return await self.open("ai","Добавь POLZA_AI_API_KEY в .env, перезапусти бота и задай инструкцию.\n\n")
        if kind not in ("id","write","model","prompt","test"):
            return await self.shop_screen(kind,key,note,saved)
        title, hint, back = {
            "id":("📦 Товар","Пришли ссылку на своё объявление Playerok или его полный ID.","goods"),
            "write":("✏️ Общий текст","Пришли инструкцию для всех покупателей товара "+key+". Коды и пароли добавляй только через «Склад».","item:"+key),
            "model":("🧠 Модель","Пришли ID модели из каталога Polza AI, например openai/gpt-4o-mini.","ai"),
            "prompt":("📝 Инструкция","Опиши стиль общения, условия и когда звать продавца. Не добавляй ключи и тексты выдачи.","ai"),
            "test":("💬 Проверка","Пришли вопрос от лица покупателя. Ответ увидишь только ты.","ai")
        }[kind]
        await self.show(title,hint,[[("Отмена",back)],HOME],action)
