import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from PlayerokAPI import Account
from PlayerokAPI.exceptions import BadRequestError
from login import sign_in, restore


class LoginTests(unittest.IsolatedAsyncioTestCase):
    async def test_host_import(self):
        import os
        from login import import_host_session, PREFIX
        from cryptography.fernet import Fernet, InvalidToken
        key = Fernet.generate_key()
        data = b'[{"name":"access","value":"demo"}]'
        value = Fernet(key).encrypt(data).decode()
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ,BOT_STORAGE_KEY=key.decode()):
            path = Path(folder)/"playerok.session"
            import_host_session(value,path)
            self.assertEqual(path.read_bytes(),PREFIX+value.encode())
            path.write_bytes(b"refreshed")
            import_host_session(value,path)
            with self.assertRaises(InvalidToken):
                import_host_session(Fernet(key).encrypt_at_time(data,1).decode(),path)
            self.assertEqual(path.read_bytes(),b"refreshed")

    async def flow(self, two_factor=False, reject=False):
        calls = []
        def service(request):
            endpoint = request.url.path.split("/")[-1]
            calls.append(endpoint)
            if endpoint == "send-otp":
                return httpx.Response(200,json={})
            if endpoint == "confirm-otp" and reject:
                return httpx.Response(400,json={"message":"bad code"})
            if endpoint == "confirm-otp" and two_factor:
                return httpx.Response(200,json={"requiresTwoFactor":True,"secondFactorSession":"challenge"})
            if endpoint in ("confirm-otp","confirm-second-factor"):
                cookies = ["access=test-access","refresh=test-refresh"] if two_factor else ["token=test-token"]
                return httpx.Response(200,json={},headers=[
                    ("set-cookie",c+"; Domain=.playerok.com; Path=/; Secure") for c in cookies])
            if endpoint == "viewer":
                self.assertIn("test-",request.headers.get("cookie",""))
                return httpx.Response(200,json={"id":"seller","username":"demo","balance":{"value":1}})
            raise AssertionError(endpoint)

        with tempfile.TemporaryDirectory() as folder, patch("login.getpass",side_effect=["123456","654321"]):
            path = Path(folder)/"session"
            async with httpx.AsyncClient(transport=httpx.MockTransport(service)) as client, Account(client=client) as api:
                if reject:
                    path.write_bytes(b"previous")
                    with self.assertRaises(BadRequestError):
                        await sign_in(api,"test@example.com",path)
                    self.assertEqual(path.read_bytes(),b"previous")
                    return
                await sign_in(api,"test@example.com",path)
            self.assertEqual("confirm-second-factor" in calls,two_factor)
            self.assertNotIn(b"test-",path.read_bytes())
            async with httpx.AsyncClient(transport=httpx.MockTransport(service)) as client, Account(client=client) as api:
                restore(api,path)
                self.assertEqual(api.token,"test-access" if two_factor else "test-token")
                self.assertEqual((await api.get_me()).id,"seller")
                if two_factor:
                    self.assertEqual(client.cookies.get("refresh"),"test-refresh")

    async def test_email(self):
        await self.flow()

    async def test_second_factor(self):
        await self.flow(two_factor=True)

    async def test_previous_session(self):
        await self.flow(reject=True)
