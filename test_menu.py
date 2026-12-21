import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from bot import Shop


class MenuTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.api = AsyncMock()
        self.s = Shop(":memory:", self.api, AsyncMock(), 17)
        self.addCleanup(self.s.db.close)
        self.env = patch.dict(os.environ, POLZA_AI_API_KEY="test-key")
        self.env.start()
        self.addCleanup(self.env.stop)
        self.s.telegram = AsyncMock(return_value={"message_id":55})
        self.menu = self.s.menu
        await self.say("Привет")

    async def say(self, text):
        await self.menu.handle({"message":{"chat":{"id":17},"from":{"id":17},"text":text}})

    async def tap(self, action):
        self.assertIn(action, self.menu.buttons.values())
        data = next(k for k,v in self.menu.buttons.items() if v==action)
        await self.menu.handle({"callback_query":{"id":"q","from":{"id":17},"data":data,
                                "message":{"chat":{"id":17},"message_id":55}}})

    async def test_goods(self):
        await self.tap("goods")
        await self.tap("id")
        await self.say("abc")
        await self.tap("write:abc")
        await self.say("текст <&>\nвторая строка")
        self.assertIn("&lt;&amp;&gt;",self.s.telegram.call_args.kwargs["text"])
        await self.tap("home")
        await self.tap("delivery")
        await self.tap("d:on")
        self.assertEqual(self.s.get("delivery"),"on")
        await self.tap("goods")
        await self.tap("saved:0")
        await self.tap("item:abc")
        await self.tap("remove:abc")
        self.assertIn("abc",await self.s.command("/list"))
        await self.tap("delete:abc")
        self.assertNotIn("abc",await self.s.command("/list"))

    async def test_ai_modes(self):
        for action in ["ai","guide","prompt"]:
            await self.tap(action)
        await self.say("Будь вежлив")
        await self.tap("model")
        await self.say("openai/gpt-4o-mini")
        await self.tap("mode:preview")
        self.assertEqual(self.s.get("ai"),"preview")
        await self.tap("confirm")
        await self.tap("mode:on")
        self.assertEqual(self.s.get("ai"),"on")
        await self.tap("test")
        self.s.http.post.return_value = httpx.Response(200,request=httpx.Request("POST","https://polza.ai"),
            json={"choices":[{"finish_reason":"stop","message":{"content":"Привет!"}}]})
        await self.say("Здравствуйте")
        self.assertEqual(self.s.http.post.call_args.args[0],"https://polza.ai/api/v1/chat/completions")
        self.assertIn("Привет!",self.s.telegram.call_args.kwargs["text"])
        self.api.send_message.assert_not_awaited()
        await self.tap("home")
        await self.tap("pause")
        self.assertEqual(self.s.get("ai"),"off")

    async def test_owner(self):
        self.s.telegram.reset_mock()
        for chat,sender in [(17,18),(18,18),(-1,17)]:
            await self.menu.handle({"message":{"chat":{"id":chat},"from":{"id":sender},"text":"/prompt hack"}})
            await self.menu.handle({"callback_query":{"message":{"chat":{"id":chat},"message_id":55},
                                   "from":{"id":sender},"data":next(iter(self.menu.buttons))}})
        self.s.telegram.assert_not_awaited()
        self.assertEqual(self.s.get("prompt"),"off")

    async def test_pages(self):
        self.api.items.search.return_value = SimpleNamespace(items=[
            SimpleNamespace(name="Товар",price=20,id=str(i)) for i in range(10)])
        for action in ["goods","load","catalog:6","item:8","home","stats","home","status","home"]:
            await self.tap(action)

    async def test_offline(self):
        self.s.api = None
        os.environ["POLZA_AI_API_KEY"] = ""
        for action in ["goods","load","home","delivery","d:on","home","ai","test","mode:preview"]:
            await self.tap(action)
        self.assertEqual(self.s.get("delivery"),"off")
        self.assertEqual(self.s.get("ai"),"off")

    async def test_cancel(self):
        for action in ["ai","guide","prompt","ai"]:
            await self.tap(action)
        await self.say("не инструкция")
        self.assertEqual(self.s.get("prompt"),"off")

    async def test_store_buttons(self):
        for action in ["warehouse","id"]:
            await self.tap(action)
        await self.say("x")
        for action in ["unit:x","spotify:x","cost:x"]:
            await self.tap(action)
        await self.say("12,50")
        self.assertEqual(self.s.get("cost:x"),"1250")
        await self.tap("rate:x")
        await self.say("8")
        self.assertEqual(self.s.get("rate:x"),"800")
        await self.tap("supply:x")
        await self.menu.handle({"message":{"message_id":88,"chat":{"id":17},"from":{"id":17},"text":"FAKE-CODE"}})
        self.assertEqual(self.s.store.count("x"),1)
        self.assertNotIn("FAKE-CODE",str(self.s.telegram.await_args_list))
        for action in ["units:x","discard:1","discardok:1","home","library","knowledge:x","kb:x"]:
            await self.tap(action)
        self.assertEqual(self.s.store.count("x"),0)
        await self.say("Инструкция")
        self.assertEqual(self.s.get("kb:x"),"Инструкция")
        for action in ["home","orders","home","finance","finance:7","home","ranking","ranking:30","home","alerts","toggle:low"]:
            await self.tap(action)
        self.assertEqual(self.s.get("alert:low"),"off")

    async def test_empty_listings(self):
        self.s.me="seller"
        self.api.items.search.return_value=SimpleNamespace(items=[])
        await self.tap("goods")
        await self.tap("load")
        self.api.items.search.assert_awaited_once_with(user_id="seller",filter={"status":["APPROVED"]},first=20)
        self.assertIn("не вернул", self.s.telegram.call_args.kwargs["text"])
        self.assertIn("id",self.menu.buttons.values())

    async def test_listing_error_and_link(self):
        from PlayerokAPI.exceptions import ForbiddenError
        self.s.me="seller"
        self.api.items.search.side_effect=ForbiddenError(403,"test")
        await self.tap("warehouse")
        await self.tap("load")
        self.assertIn("403",self.s.telegram.call_args.kwargs["text"])
        await self.tap("id")
        item=SimpleNamespace(user=SimpleNamespace(id="other"),id="xyz",price=90,name="Demo")
        self.api.items.get.return_value=item
        await self.say("https://playerok.com/products/demo?ref=test")
        self.assertNotIn("xyz",self.menu.catalog)
        item.user.id="seller"
        await self.say("https://playerok.com/products/demo?ref=test")
        self.api.items.get.assert_awaited_with(slug="demo")
        self.assertIn("unit:xyz",self.menu.buttons.values())

    async def test_apple_switch(self):
        await self.tap("warehouse")
        await self.tap("id")
        await self.say("apple")
        for action in ["unit:apple","applebind:apple","appleon:apple","home","delivery","unit:apple"]:
            await self.tap(action)
        self.assertTrue(self.s.get("apple_since:apple",""))
        self.assertEqual(self.s.get("delivery"),"off")
        await self.tap("appleoff:apple")
        self.assertFalse(self.s.get("apple_since:apple",""))

    async def test_icloud_menu(self):
        await self.tap("warehouse")
        await self.tap("id")
        await self.say("cloud")
        for action in ["unit:cloud","icloudbind:cloud","supply:cloud"]:
            await self.tap(action)
        self.assertIn("250 ₹",self.s.telegram.call_args.kwargs["text"])
        self.assertFalse(self.s.get("apple_since:cloud",""))
        await self.tap("home")
        self.assertIn("250 ₹",self.s.telegram.call_args.kwargs["text"])
