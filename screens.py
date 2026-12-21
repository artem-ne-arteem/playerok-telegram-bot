import re
import time
from decimal import Decimal
from store import TYPES, STATUS, RESULT, rub, APPLE, ICLOUD, APPLE_AMOUNTS

HOME = [("⌂  Главное меню","home")]
ALERTS = {"new":"Новая оплата","sent":"Успешная выдача","low":"Остаток ≤ 2","problem":"Споры и возвраты"}


class ShopScreens:
    async def shop_input(self,task,text):
        kind,_,item = task.partition(":")
        s = self.s
        st = s.store
        if kind=="supply":
            try:
                note = st.add(item,text)
            except ValueError as exc:
                return await self.show("📥 Пополнение",str(exc),[[("Отмена","unit:"+item)]],task)
        elif kind in ("cost","rate"):
            value = text.replace(",",".")
            if not re.fullmatch(r"[0-9]{1,8}(?:\.[0-9]{1,2})?",value) or (kind=="rate" and Decimal(value)>100):
                return await self.show("Проверь число","Введи неотрицательное число с точностью до сотых. Комиссия до 100%.",
                                       [[("Отмена","unit:"+item)]],task)
            s.put(task,str(int(Decimal(value)*100)))
            note = "Расходы сохранены"
        elif kind=="kb":
            s.put(task,text)
            return await self.open("knowledge:"+item,"✅ Сохранено\n\n")
        else:
            s.put("name:"+item,text[:80])
            note = "Название сохранено"
        return await self.open("unit:"+item,note+"\n\n")

    async def shop_screen(self,kind,key,note,saved):
        s,st = self.s,self.s.store
        if kind in ("warehouse","library"):
            start = int(key or 0)
            ids = list(saved)
            title = "📦 Склад" if kind=="warehouse" else "🧠 База знаний"
            rows = []
            for item in ids[start:start+6]:
                if kind=="warehouse":
                    label = str(st.count(item))+" шт." if st.kind(item)!="text" else "Текст"
                    target = "unit:"
                else:
                    label = "✅" if s.get("kb:"+item,"") else "＋"
                    target = "knowledge:"
                rows.append([(f"{label} · {st.name(item)[:42]}",target+item)])
            nav = [(label,f"{kind}:{i}") for label,i in (("‹ Назад",start-6),("Далее ›",start+6)) if 0<=i<len(ids)]
            if nav:
                rows.append(nav)
            return await self.show(title,"Выбери товар." if ids else "Добавь товар по ID или выбери объявление и открой «Склад».",
                rows+[[("🛍 Объявления","load"),("＋ По ID","id")],HOME])
        if kind in ("appleon","appleoff","applebind","icloudbind"):
            if kind in ("applebind","icloudbind") and key not in saved and st.kind(key)=="text":
                product = ICLOUD if kind=="icloudbind" else APPLE
                st.bind_apple(key,st.name(key) if st.name(key)!=key else TYPES[product],product)
            if st.kind(key) not in APPLE_AMOUNTS:
                return await self.open("warehouse")
            if kind=="appleon":
                if not s.api:
                    return await self.open("unit:"+key,"Подключи Playerok.\n\n")
                if not s.get("apple_since:"+key,""):
                    s.put("apple_since:"+key,str(time.time()))
            if kind=="appleoff":
                s.put("apple_since:"+key,"")
            return await self.open("unit:"+key)
        if kind=="unit":
            typ = st.kind(key)
            cost,rate = s.get("cost:"+key,""),s.get("rate:"+key,"")
            rows = []
            if typ=="text":
                rows.append([("🎧 Spotify · код","spotify:"+key),("✨ Gemini · аккаунт","gemini:"+key)])
                if key not in saved:
                    rows.append([("🍎 Apple Music · Индия · 150 ₹","applebind:"+key)])
                    rows.append([("☁️ iCloud+ 200 ГБ · Индия · 250 ₹","icloudbind:"+key)])
            else:
                rows.append([("📥 Пополнить","supply:"+key),("📋 Остатки","units:"+key)])
                if typ in APPLE_AMOUNTS:
                    enabled = bool(s.get("apple_since:"+key,""))
                    note += ("🟢 Выдача включена" if enabled else "⚪ Выдача выключена")+" · только для этого объявления\n"
                    if enabled and not st.count(key):
                        note += "Пусто. Оплаченные заказы ждут пополнения.\n"
                    rows.append([("⏹ Выключить выдачу Apple","appleoff:"+key) if enabled else
                                 ("▶ Включить выдачу Apple","appleon:"+key)])
                if not st.count(key) and (typ not in APPLE_AMOUNTS or not enabled):
                    rows.append([("Сменить тип","askchange:"+key)])
            rows += [[("💵 Себестоимость","cost:"+key),("％ Комиссия","rate:"+key)],
                     [("✏️ Название","rename:"+key),("🧠 Знания","knowledge:"+key)],
                     [("‹ Карточка","item:"+key),("📦 Склад","warehouse")],HOME]
            return await self.show("📦 "+st.name(key)[:70],note+f"ID · {key}\nТип · {TYPES[typ]}\n"+
                (f"Доступно · {st.count(key)} шт.\n" if typ!="text" else "Выбери тип для уникальной выдачи.\n")+
                f"Себестоимость · {rub(int(cost) if cost else None)}\nКомиссия · " +
                (f"{int(rate)/100:g}%" if rate else "не указана"),rows)
        if kind in ("spotify","gemini"):
            if st.kind(key)=="text":
                s.put("kind:"+key,kind)
                if st.name(key)==key:
                    s.put("name:"+key,TYPES[kind]+" · "+key[:8])
                s.db.execute("INSERT OR IGNORE INTO goods VALUES(?,?)",(key,""))
            return await self.open("unit:"+key,"Выдача по одной позиции. Общий текст будет добавлен перед ней.\n\n")
        if kind=="askchange":
            return await self.show("Сменить тип?", "Текущий общий текст будет удалён. Выдача отключится до выбора нового типа.",
                                   [[("Продолжить","change:"+key),("Отмена","unit:"+key)]])
        if kind=="change":
            if not st.count(key):
                s.put("kind:"+key,"text")
                s.db.execute("DELETE FROM goods WHERE id=?",(key,))
            return await self.open("unit:"+key,"Выдача отключена. Выбери тип заново.\n\n")
        if kind=="units":
            units = s.db.execute("SELECT id FROM stock WHERE item=? AND deal IS NULL ORDER BY id LIMIT 8",(key,)).fetchall()
            return await self.show("📋 Остатки","Первые доступные позиции по порядку выдачи. Нажми номер для исключения из выдачи.",
                [[(f"№ {i} · убрать","discard:"+str(i))] for i, in units]+[[("‹ Назад","unit:"+key)],HOME])
        if kind in ("discard","discardok"):
            row = s.db.execute("SELECT item FROM stock WHERE id=? AND deal IS NULL",(key,)).fetchone()
            if not row:
                return await self.open("warehouse")
            if kind=="discard":
                return await self.show("Исключить № "+key+"?","Данные будут удалены без возможности повторной загрузки.",
                    [[("Исключить","discardok:"+key),("Отмена","unit:"+row[0])]])
            s.db.execute("UPDATE stock SET secret=NULL,deal=? WHERE id=? AND deal IS NULL",("discard:"+key,key))
            return await self.open("unit:"+row[0],"Позиция исключена.\n\n")
        if kind=="knowledge":
            return await self.show("🧠 "+st.name(key)[:70],note+s.get("kb:"+key,"Добавь условия, сроки и ответы на вопросы. Не указывай пароли и коды."),
                [[("✏️ Изменить","kb:"+key),("Очистить","clearKB:"+key)],[("‹ База знаний","library")],HOME])
        if kind=="clearKB":
            s.put("kb:"+key,"")
            return await self.open("knowledge:"+key)
        if kind in ("cost","rate","supply","kb","rename"):
            hint = {"cost":"Себестоимость одной позиции в рублях, например 250,50.",
                    "rate":"Процент комиссии, например 10. Используется, если сделка не содержит комиссии.",
                    "rename":"Пришли удобное название. На Playerok оно не изменится.",
                    "kb":"Пришли публичную инструкцию для ИИ. Не добавляй коды и пароли.",
                    "supply":(TYPES[st.kind(key)]+". Проверь регион и номинал у поставщика. Проверяется лишь формат из 16 символов. " if st.kind(key) in APPLE_AMOUNTS else "")+
                    "Можно загрузить локально через stock.bat. Для загрузки здесь отправь список. "+("Каждая строка — почта:пароль." if st.kind(key)=="gemini" else "Один код в каждой строке.")+
                    " Сообщение пройдёт через Telegram. Бот попробует удалить его. При активной выдаче ожидающие заказы получат товар автоматически."}[kind]
            return await self.show("✏️ "+st.name(key)[:70],hint,[[("Отмена","unit:"+key)],HOME],kind+":"+key)
        if kind=="orders":
            offset = int(key or 0)
            data = st.orders(offset)
            lines = []
            for oid,name,status,amount,ts,result,cost,fee,problem in data[:5]:
                date = time.strftime("%d.%m.%Y %H:%M",time.localtime(ts))
                lines.append(f"{date} · {name[:60]}\n{oid}\n{rub(amount)} · {STATUS.get(status,status)}"+
                             (" · Спор" if problem else "")+"\n"+RESULT.get(result,result))
            nav = []
            if offset:
                nav.append(("‹ Новее",f"orders:{offset-5}"))
            if len(data)>5:
                nav.append(("Старее ›",f"orders:{offset+5}"))
            return await self.show("🛒 Заказы","\n\n".join(lines) or "Заказов пока нет.",
                ([nav] if nav else [])+[[("↻ Обновить","orders")],HOME])
        if kind in ("finance","ranking"):
            days = int(key or 0)
            period = {1:"24 часа",7:"7 дней",30:"30 дней",0:"Всё время"}[days]
            title = "💰 Финансы" if kind=="finance" else "📈 Аналитика"
            return await self.show(title+" · "+period,st.report(days,kind=="ranking"),
                [[("24 ч",kind+":1"),("7 д",kind+":7"),("30 д",kind+":30"),("Всё",kind+":0")],
                 [("⚙️ Расходы по товарам","warehouse")],HOME])
        if kind in ("alerts","toggle"):
            if key in ALERTS:
                name = "alert:"+key
                s.put(name,"off" if s.get(name,"on")=="on" else "on")
            rows = [[(("🟢 " if s.get("alert:"+k,"on")=="on" else "⚪ ")+v,"toggle:"+k)] for k,v in ALERTS.items()]
            return await self.show("🔔 Уведомления","Нажми для переключения. Неопределённые отправки и ручная выдача всегда требуют проверки.",rows+[HOME])
