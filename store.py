"""Inventory and order accounting. All amounts are integer kopecks."""
import hashlib
import re
import time
from login import protect

APPLE = "apple_in_150"
ICLOUD = "apple_in_250"
APPLE_AMOUNTS = {APPLE:150, ICLOUD:250}
ICLOUD_BODY = ("❄️ iCloud+ 200 ГБ · Пополнение Apple Account на 250 ₹\n"
               "Код только для региона Индия. Откройте App Store → профиль → "
               "«Погасить подарочную карту или код». Проверьте зачисление 250 ₹. "
               "В настройках iCloud выберите тариф 200 ГБ и проверьте цену и дату продления. "
               "Подписку вы оформляете самостоятельно. Не сообщайте никому код и пароль.")
ICLOUD_KB = ("Товар — код пополнения Apple Account India на 250 INR. Покупатель "
             "сам оформляет iCloud+ 200 ГБ. До покупки уточни регион аккаунта и попроси "
             "проверить цену тарифа. Не обещай смену региона или автоматическую активацию. "
             "Не запрашивай пароль или код. При проблемах передай вопрос продавцу.")
APPLE_BODY = ("🎁 Apple Music · Пополнение Apple Account на 150 ₹\n"
              "Только для аккаунта с регионом Индия. Откройте App Store → профиль → "
              "«Погасить подарочную карту или код». После зачисления баланса выберите "
              "индивидуальный тариф в Apple Music и проверьте цену и дату продления. "
              "Подписку вы оформляете самостоятельно. Не сообщайте никому код и пароль.")
APPLE_KB = ("Код пополнения Apple Account на 150 INR только для региона Индия. "
            "Покупатель сам подключает Apple Music. Не обещай смену региона или продление. "
            "Не запрашивай пароль или код. При проблемах передай вопрос продавцу.")
TYPES = {"spotify":"Spotify · код", "gemini":"Gemini · аккаунт", "text":"Общий текст",
         APPLE:"Apple Music · Индия · 150 ₹", ICLOUD:"iCloud+ 200 ГБ · Индия · 250 ₹"}
STATUS = {"PAID":"Оплачен","SENT":"Передан","CONFIRMED":"Завершён","ROLLED_BACK":"Возврат",
          "FAILED":"Ошибка","PENDING":"Ожидает оплаты"}
RESULT = {"delivery":"Отправлено","check":"Проверить отправку","manual":"Вручную",
          "empty":"Нет остатка","waiting":"Ожидает выдачи"}


def rub(value):
    return "не указано" if value is None else f"{value/100:.2f} ₽"


class Store:
    def __init__(self, shop):
        self.s = shop
        self.db = shop.db
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS stock(
            id INTEGER PRIMARY KEY, item TEXT NOT NULL, kind TEXT NOT NULL,
            fingerprint BLOB UNIQUE NOT NULL, secret BLOB, deal TEXT UNIQUE);
        CREATE INDEX IF NOT EXISTS available ON stock(item,kind,deal,id);
        CREATE TABLE IF NOT EXISTS details(
            deal TEXT PRIMARY KEY, name TEXT, cost INTEGER, fee INTEGER, problem INTEGER);
        CREATE TABLE IF NOT EXISTS notices(event TEXT PRIMARY KEY);
        """)
        if not shop.get("alert_since",""):
            shop.put("alert_since",str(time.time()))

    def kind(self,item):
        return self.s.get("kind:"+item,"text")

    def name(self,item):
        return self.s.get("name:"+item,item)

    def bind_apple(self,item,name,kind=APPLE):
        body,kb = {APPLE:(APPLE_BODY,APPLE_KB), ICLOUD:(ICLOUD_BODY,ICLOUD_KB)}[kind]
        if not item or self.kind(item)!="text":
            raise ValueError("Товар уже настроен")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.execute("INSERT INTO goods VALUES(?,?)",(item,body))
            self.s.put("name:"+item,name)
            self.s.put("kb:"+item,kb)
            self.s.put("apple_since:"+item,"")
            self.s.put("kind:"+item,kind)
            self.db.commit()
        finally:
            if self.db.in_transaction:
                self.db.rollback()

    def count(self,item):
        return self.db.execute("SELECT count(*) FROM stock WHERE item=? AND kind=? AND deal IS NULL",
                               (item,self.kind(item))).fetchone()[0]

    def add(self,item,text):
        kind = self.kind(item)
        if kind == "text":
            raise ValueError("Сначала выбери тип товара.")
        entries = []
        for number,line in enumerate(text.splitlines(),1):
            line = line.strip()
            if not line:
                continue
            if kind in APPLE_AMOUNTS:
                line = re.sub(r"[ -]","",line)
                if not re.fullmatch(r"[a-zA-Z0-9]{16}",line):
                    raise ValueError(f"Строка {number} · нужен код из 16 латинских букв и цифр. Партия не добавлена.")
                line = line.upper()
            identity, sep, password = line.partition(":")
            if len(line)>500 or (kind=="spotify" and (sep or any(x.isspace() for x in line))):
                raise ValueError("Нужен один код в строке, без пробелов.")
            if kind=="gemini" and (not sep or not password.strip() or "@" not in identity or " " in identity):
                raise ValueError("Нужна одна пара почта:пароль в строке.")
            # Share the original Apple fingerprint namespace across denominations.
            namespace = APPLE if kind in APPLE_AMOUNTS else kind
            digest = hashlib.sha256((namespace+":"+identity.strip().casefold()).encode()).digest()
            entries.append((item,kind,digest,protect(line.encode())))
        before = self.db.total_changes
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.executemany("INSERT OR IGNORE INTO stock(item,kind,fingerprint,secret) VALUES(?,?,?,?)",entries)
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        n = self.db.total_changes-before
        return f"Добавлено · {n}   Дубликатов · {len(entries)-n}"

    def reserve(self,item,deal,chat,kind):
        # The order lock and the unit assignment must survive a crash together.
        self.db.execute("BEGIN IMMEDIATE")
        try:
            if self.kind(item)!=kind:
                return None
            row = self.db.execute("""SELECT id,secret FROM stock WHERE item=? AND kind=?
                         AND deal IS NULL ORDER BY id LIMIT 1""",(item,kind)).fetchone()
            if not row:
                return None
            if not self.db.execute("INSERT OR IGNORE INTO actions VALUES(?,?,?,?)",
                                   ("d:"+deal,"check",time.time(),chat)).rowcount:
                return None
            value = protect(row[1],decrypt=True).decode()
            self.db.execute("UPDATE stock SET deal=? WHERE id=?",(deal,row[0]))
            self.db.commit()
            if kind in APPLE_AMOUNTS:
                return f"Код Apple · Индия · {APPLE_AMOUNTS[kind]} ₹\n"+value
            if kind=="gemini":
                email, _, password = value.partition(":")
                return f"Почта: {email}\nПароль: {password}"
            return "Код активации: "+value
        finally:
            if self.db.in_transaction:
                self.db.rollback()

    def record(self,d):
        item = d.item.id
        cents = round(d.item.price*100)
        self.db.execute("REPLACE INTO sales VALUES(?,?,?,?,?)",
                        (d.id,item,cents,d.status,d.created_at.timestamp()))
        cost = self.s.get("cost:"+item,"")
        rate = self.s.get("rate:"+item,"")
        fee = (cents*int(rate)+5000)//10000 if rate else None
        if d.transaction and d.transaction.raw.get("fee") is not None:
            fee = abs(round(d.transaction.fee*100))
        self.db.execute("""INSERT INTO details VALUES(?,?,?,?,?) ON CONFLICT(deal) DO UPDATE SET
            problem=excluded.problem, name=excluded.name, cost=coalesce(details.cost,excluded.cost),
            fee=coalesce(details.fee,excluded.fee)""",
            (d.id,d.item.name or self.name(item),int(cost) if cost else None,fee,int(d.has_problem)))
        if d.transaction and d.transaction.raw.get("fee") is not None:
            self.db.execute("UPDATE details SET fee=? WHERE deal=?",(fee,d.id))

    def orders(self,offset):
        return self.db.execute("""SELECT s.id,coalesce(d.name,s.item),s.status,s.cents,s.created,
            coalesce(a.result,CASE WHEN s.status='PAID' THEN 'waiting' ELSE 'Нет отправки ботом' END),d.cost,d.fee,d.problem FROM sales s
            LEFT JOIN details d ON d.deal=s.id LEFT JOIN actions a ON a.k='d:'||s.id
            ORDER BY s.created DESC LIMIT 6 OFFSET ?""",(offset,)).fetchall()

    def report(self,days,rank=False):
        since = time.time()-days*86400 if days else 0
        rows = self.db.execute("""SELECT s.item,max(coalesce(d.name,s.item)),count(*),sum(s.cents),
            sum(d.cost),sum(d.fee),count(d.cost+d.fee),sum(s.cents-d.cost-d.fee)
            FROM sales s LEFT JOIN details d ON s.id=d.deal
            WHERE s.status='CONFIRMED' AND s.created>=? GROUP BY s.item
            ORDER BY count(d.cost+d.fee)=count(*) DESC, sum(s.cents-d.cost-d.fee) DESC""",(since,)).fetchall()
        if not rows:
            return "Нет завершённых продаж за этот период."
        if rank:
            return "По прибыли · завершённые продажи\n\n"+"\n\n".join(
                f"{i}. {r[1]}\n{r[2]} шт. · оборот {rub(r[3])}\nПрибыль {rub(r[7]) if r[6]==r[2] else 'не рассчитана'}"
                for i,r in enumerate(rows[:10],1))
        count,total,cost,fee,known,profit = [sum(r[i] or 0 for r in rows) for i in range(2,8)]
        return (f"Завершено · {count}\nВыручка · {rub(total)}\nСебестоимость · {rub(cost)}\n"
                f"Комиссии · {rub(fee)}\n\nПрибыль · {rub(profit) if known==count else 'недостаточно данных'}\n"
                + (f"Неполные расходы у {count-known} заказов. Показаны известные суммы.\n" if known<count else "")
                + "До налогов и прочих расходов. Период по дате создания.")

    def knowledge(self,question,deals):
        ids = {row[0] for row in self.db.execute("SELECT id FROM goods")}
        linked = {x[0] for d in deals for x in self.db.execute(
            "SELECT item FROM sales WHERE id=?", (d.id,))}
        if not linked:
            q = question.casefold()
            linked = {i for i in ids if (self.kind(i)=="spotify" and ("spotify" in q or "спотиф" in q))
                      or (self.kind(i)==APPLE and any(t in q for t in ("apple music","эпл мьюзик","эпл музыка")))
                      or (self.kind(i)==ICLOUD and any(t in q for t in ("icloud","айклауд","айклоуд")))
                      or (self.kind(i)=="gemini" and ("gemini" in q or "гемини" in q))}
        if len(linked)!=1:
            return ""
        return self.s.get("kb:"+next(iter(linked)),"")
