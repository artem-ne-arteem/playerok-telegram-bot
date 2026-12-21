"""Enter inventory directly on the seller's PC, without Telegram uploads."""
from getpass import getpass
from bot import ROOT, Shop
from login import prepare_storage
from store import TYPES, APPLE_AMOUNTS


def main():
    prepare_storage()
    shop = Shop(ROOT/"shop.sqlite",None,None,0)
    store = shop.store
    items = [i for i, in shop.db.execute("SELECT id FROM goods ORDER BY id") if store.kind(i)!="text"]
    if not items:
        print("Сначала выбери объявление и тип товара в разделе «Склад» Telegram.")
        return
    for num,item in enumerate(items,1):
        print(num,store.name(item),TYPES[store.kind(item)],item)
    number = input("Номер товара > ").strip()
    if not number.isdigit() or not 1<=int(number)<=len(items):
        print("Товар не выбран.")
        return
    item = items[int(number)-1]
    kind = store.kind(item)
    print("Товар ·",store.name(item))
    if kind in APPLE_AMOUNTS:
        print(f"Только Apple India {APPLE_AMOUNTS[kind]} ₹. Проверь номинал и регион у поставщика. Проверяется только формат кода.")
    print("Каждая запись сразу доступна для выдачи. Пустая строка завершает ввод.")
    label = "Почта:пароль" if kind=="gemini" else "Код"
    while True:
        entry = getpass(label+" (ввод скрыт) > ").strip()
        if not entry:
            return
        if store.kind(item)!=kind:
            print("Изменился тип товара. Повтори выбор.")
            return
        try:
            print(store.add(item,entry),"· Остаток",store.count(item))
        except ValueError as exc:
            print(exc)


if __name__=="__main__":
    try:
        main()
    except (KeyboardInterrupt,EOFError):
        print("Ввод завершён.")
