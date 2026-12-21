import os
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from PlayerokAPI.types import Deal, Chat
from bot import Shop
from PlayerokAPI.exceptions import ForbiddenError


class Tests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.api = AsyncMock()
        self.s = Shop(":memory:", self.api, None, 123)
        self.addCleanup(self.s.db.close)
        self.s.notify = AsyncMock()
        self.s.me = "seller"
        await self.s.command("/set a SECRET")
        await self.s.command("/set b OTHER")
        await self.s.command("/delivery on")
        self.s.put("since","1")
        self.d = Deal.from_dict(dict(id="order",direction="OUT",status="PAID",
            item=dict(id="a",price=120.55),chat=dict(id="chat"),
            createdAt=datetime.now(timezone.utc).isoformat()))
        self.api.deals.get.return_value = self.d
        self.api.send_message.return_value = SimpleNamespace(id="sent")

    async def test_sales_scoped_to_owner(self):
        self.api.deals.search.return_value = SimpleNamespace(items=[self.d])
        await self.s.sync_once()
        self.api.deals.search.assert_awaited_once_with(
            filter={"userId":"seller", "direction":"OUT"}, first=30)
        self.api.send_message.assert_awaited_once_with("chat","SECRET")
        self.assertTrue(self.s.health.startswith("Проверено"))

    async def test_chat_survives_sales_error(self):
        self.s.put("ai","preview")
        self.api.deals.search.side_effect = ForbiddenError(403,"test")
        self.api.chats.search.return_value = SimpleNamespace(items=[])
        await self.s.sync_once()
        self.api.chats.search.assert_awaited_once()
        self.assertIn("Продажи", self.s.health)
        self.assertIn("403", self.s.health)

    async def test_delivery(self):
        await self.s.sale(self.d)
        await self.s.sale(self.d)
        self.api.send_message.assert_awaited_once_with("chat","SECRET")
        self.assertIn("120.55", self.s.stats())
        self.d.status = "ROLLED_BACK"
        await self.s.sale(self.d)
        self.assertNotIn("120.55", self.s.stats())

    async def test_skip(self):
        for attr, value in [("direction","IN"),("status","PENDING"),("has_problem",True),
                            ("is_automated",True),("chat_id",None)]:
            with patch.object(self.d, attr, value):
                await self.s.sale(self.d)
        self.api.send_message.assert_not_awaited()

    async def test_changed(self):
        self.api.deals.get.return_value = SimpleNamespace(id="order",direction="OUT",status="SENT")
        await self.s.sale(self.d)
        self.api.send_message.assert_not_awaited()

    async def test_timeout(self):
        self.api.send_message.side_effect = TimeoutError
        await self.s.sale(self.d)
        await self.s.sale(self.d)
        self.api.send_message.assert_awaited_once()
        self.assertIn("d:order", self.s.stats())

    async def test_old(self):
        self.s.put("since","9999999999")
        await self.s.sale(self.d)
        self.api.send_message.assert_not_awaited()

    async def test_ai(self):
        self.s.answer = AsyncMock(return_value="Hello")
        self.s.put("ai","preview")
        self.s.put("ai_since","1")
        chat = Chat.from_dict(dict(id="chat", type="PM",isTextingAllowed=True,
            lastMessage=dict(id="1",text="Hi",user=dict(id="buyer"),
            createdAt=datetime.now(timezone.utc).isoformat())))
        self.api.chats.messages.return_value = SimpleNamespace(items=[chat.last_message])
        await self.s.chat(chat)
        self.s.answer.assert_awaited_once_with("Hi")
        self.api.send_message.assert_not_awaited()
        self.s.put("ai","on")
        chat.last_message.id = "2"
        await self.s.chat(chat)
        await self.s.chat(chat)
        self.api.send_message.assert_awaited_once_with("chat","Hello")
        chat.last_message.id = "3"
        chat.last_message.user.id = "seller"
        await self.s.chat(chat)
        self.api.send_message.assert_awaited_once()

    async def test_stock_once(self):
        self.s.put("kind:a","spotify")
        st = self.s.store
        st.add("a","TOKEN-A\nTOKEN-B\ntoken-a")
        self.assertEqual(st.count("a"),2)
        self.assertNotIn(b"TOKEN-A",self.s.db.execute("SELECT secret FROM stock WHERE id=1").fetchone()[0])
        await self.s.sale(self.d)
        await self.s.sale(self.d)
        self.api.send_message.assert_awaited_once_with("chat","SECRET\n\nКод активации: TOKEN-A")
        self.assertEqual(st.count("a"),1)
        self.d.id="order2"
        await self.s.sale(self.d)
        self.assertIn("TOKEN-B",self.api.send_message.await_args.args[1])
        self.assertEqual(st.count("a"),0)
        self.assertNotIn("TOKEN-A",str(self.s.notify.await_args_list))
        self.assertIsNone(self.s.db.execute("SELECT secret FROM stock WHERE id=1").fetchone()[0])

    async def test_empty_and_timeout(self):
        self.s.put("kind:a","gemini")
        await self.s.sale(self.d)
        self.api.send_message.assert_not_awaited()
        self.s.store.add("a","test@example.org:pass:word\ntest@example.org:duplicate")
        self.api.send_message.side_effect=TimeoutError
        await self.s.sale(self.d)
        await self.s.sale(self.d)
        self.api.send_message.assert_awaited_once_with("chat","SECRET\n\nПочта: test@example.org\nПароль: pass:word")
        self.assertEqual(self.s.store.count("a"),0)
        self.assertEqual(self.s.store.orders(0)[0][5],"check")
        self.assertNotIn("pass:word",str(self.s.notify.await_args_list))

    async def test_reports(self):
        self.d.status="CONFIRMED"
        await self.s.sale(self.d)
        self.assertIn("недостаточно",self.s.store.report(0))
        self.s.put("cost:a","5000")
        self.s.put("rate:a","1000")
        await self.s.sale(self.d)
        self.s.put("cost:a","9000")
        await self.s.sale(self.d)
        self.assertIn("58.49",self.s.store.report(0))
        self.assertIn("58.49",self.s.store.report(0,True))
        self.d.status="ROLLED_BACK"
        await self.s.sale(self.d)
        self.assertNotIn("58.49",self.s.store.report(0))

    async def test_knowledge(self):
        self.s.put("kind:a","gemini")
        self.s.put("kb:a","public")
        self.s.put("kb:b","unrelated")
        self.assertEqual(self.s.store.knowledge("Гемини",[]),"public")
        self.assertEqual(self.s.store.knowledge("Привет",[]),"")
        await self.s.sale(self.d)
        self.assertEqual(self.s.store.knowledge("Привет",[self.d]),"public")

    async def test_disable_alert(self):
        self.s.put("alert_since","1")
        self.s.put("alert:new","off")
        self.s.put("delivery","off")
        await self.s.sale(self.d)
        self.s.notify.assert_not_awaited()
        self.d.has_problem=True
        await self.s.sale(self.d)
        await self.s.sale(self.d)
        self.s.notify.assert_awaited_once()

    async def test_apple_auto_only_and_restock(self):
        self.s.store.bind_apple("apple","Apple India")
        self.s.put("delivery","off")
        self.s.put("apple_since:apple","1")
        await self.s.sale(self.d)
        self.d.item.id="apple"
        await self.s.sale(self.d)
        self.api.send_message.assert_not_awaited()
        self.assertFalse(self.s.done("d:order"))
        self.s.store.add("apple","X123-4567-89ab-cdef\nX123456789ABCDEF")
        self.assertEqual(self.s.store.count("apple"),1)
        await self.s.sale(self.d)
        await self.s.sale(self.d)
        self.api.send_message.assert_awaited_once()
        body=self.api.send_message.await_args.args[1]
        self.assertEqual(body.count("X123456789ABCDEF"),1)
        self.assertIn("150 ₹",body)
        self.assertIn("Индия",body)
        self.assertEqual(self.s.store.count("apple"),0)
        self.assertNotIn("X123456789ABCDEF",str(self.s.notify.await_args_list))

    async def test_apple_controls(self):
        self.s.store.bind_apple("apple","Apple India")
        self.d.item.id="apple"
        with self.assertRaises(ValueError):
            self.s.store.add("apple","X123456789ABCDEF\nwrong")
        self.assertEqual(self.s.store.count("apple"),0)
        self.s.store.add("apple","X123456789ABCDEF")
        await self.s.sale(self.d)
        self.s.put("apple_since:apple","9999999999")
        await self.s.sale(self.d)
        self.s.put("apple_since:apple","1")
        await self.s.command("/pause")
        await self.s.sale(self.d)
        self.api.send_message.assert_not_awaited()
        self.assertEqual(self.s.store.count("apple"),1)

    async def test_icloud_250(self):
        from store import ICLOUD
        st=self.s.store
        st.bind_apple("music","Music")
        st.bind_apple("cloud","Cloud",ICLOUD)
        st.add("music","X123456789ABCDEF")
        st.add("cloud","X123-4567-89ab-cdef\nX987654321ABCDEF")
        self.assertEqual(st.count("cloud"),1)
        self.d.item.id="cloud"
        await self.s.sale(self.d)
        self.api.send_message.assert_not_awaited()
        self.s.put("apple_since:cloud","1")
        await self.s.sale(self.d)
        await self.s.sale(self.d)
        self.api.send_message.assert_awaited_once()
        body=self.api.send_message.await_args.args[1]
        for word in ("250 ₹","iCloud+ 200 ГБ","X987654321ABCDEF"):
            self.assertIn(word,body)
        self.assertNotIn("150 ₹",body)
        self.assertEqual(st.count("music"),1)
        self.assertEqual(st.count("cloud"),0)
        self.assertIn("250 INR",st.knowledge("iCloud+",[]))
