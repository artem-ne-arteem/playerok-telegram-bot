"""Playerok login, local DPAPI or hosted Fernet storage."""
import asyncio
import ctypes as ct
import json
import os
import re
import tempfile
import subprocess
import sys
from getpass import getpass
from pathlib import Path

import httpx
from dotenv import load_dotenv
from PlayerokAPI import Account
from PlayerokAPI.exceptions import (BadRequestError, ForbiddenError, NetworkError,
                                    RateLimitError, UnauthorizedError)

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
DATA_DIR = Path(os.getenv("BOT_DATA_DIR") or os.getenv("DATA_DIR") or
                ("/app/data" if os.name!="nt" and Path("/app/data").is_dir() else ROOT)).resolve()
SESSION = DATA_DIR / "playerok.session"
PREFIX = b"playerok-fernet-v1:"


def prepare_storage():
    if os.name != "nt" or os.getenv("BOT_STORAGE_KEY"):
        from cryptography.fernet import Fernet
        try:
            Fernet(os.getenv("BOT_STORAGE_KEY","").encode())
        except ValueError:
            raise SystemExit("Задай постоянный BOT_STORAGE_KEY по инструкции в README.md") from None
    DATA_DIR.mkdir(mode=0o700,parents=True,exist_ok=True)


class Blob(ct.Structure):
    _fields_ = [("length", ct.c_uint32), ("data", ct.c_void_p)]


def protect(data, decrypt=False):
    key = os.getenv("BOT_STORAGE_KEY")
    if (decrypt and data.startswith(PREFIX)) or (not decrypt and key):
        from cryptography.fernet import Fernet
        if not key:
            raise ValueError("Не задан BOT_STORAGE_KEY")
        cipher = Fernet(key.encode())
        if decrypt:
            return cipher.decrypt(data[len(PREFIX):])
        return PREFIX + cipher.encrypt(data)
    if os.name != "nt":
        raise ValueError("Требуется ключ хранилища или перенос данных из Windows")
    buf = ct.create_string_buffer(data)
    source = Blob(len(data), ct.addressof(buf))
    result = Blob()
    crypt = ct.WinDLL("crypt32", use_last_error=True)
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    if not fn(ct.byref(source), None, None, None, None, 1, ct.byref(result)):
        raise ct.WinError(ct.get_last_error())
    try:
        return ct.string_at(result.data, result.length)
    finally:
        ct.windll.kernel32.LocalFree(ct.c_void_p(result.data))


def save_session(account, path=SESSION):
    cookies = [dict(name=c.name, value=c.value, domain=c.domain, path=c.path,
                    secure=c.secure, expires=c.expires)
               for c in account.http.client.cookies.jar
               if c.name in ("access","refresh","token") and
               (c.domain.lstrip(".") == "playerok.com" or c.domain.endswith(".playerok.com"))]
    if not any(c["name"] in ("access","token") and c["value"] for c in cookies):
        raise ValueError("Нет сессии")
    write_encrypted(path, protect(json.dumps(cookies).encode()))


def write_encrypted(path, encrypted):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name, delete=False) as tmp:
        tmp.write(encrypted)
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def import_host_session(value, path=SESSION):
    """Only import a newly supplied encrypted login, never replay after refresh."""
    from cryptography.fernet import Fernet
    import hashlib
    value = value.strip().encode("ascii")
    marker = path.with_suffix(".session.imported")
    digest = hashlib.sha256(value).digest()
    if path.exists() and marker.exists() and marker.read_bytes()==digest:
        return
    raw = Fernet(os.environ["BOT_STORAGE_KEY"].encode()).decrypt(value,ttl=1800)
    if not any(c["name"] in ("token","access") and c["value"] for c in json.loads(raw)):
        raise ValueError("Нет сессии")
    write_encrypted(path,PREFIX+value)
    write_encrypted(marker,digest)


def restore(account, path=SESSION):
    jar = httpx.Cookies()
    for c in json.loads(protect(path.read_bytes(), decrypt=True)):
        jar.set(c["name"], c["value"], domain=c["domain"], path=c["path"])
        cookie = next(x for x in jar.jar if (x.name,x.domain,x.path)==(c["name"],c["domain"],c["path"]))
        cookie.secure, cookie.expires = c["secure"], c["expires"]
    account.http.client.cookies.update(jar)
    # PlayerokAPI 0.4.1 keeps a separate bearer value alongside its cookie jar.
    account.http._accept_session(jar, refresh=False)


def read_code(label):
    while True:
        code = getpass(label).strip()
        if re.fullmatch("[0-9]{6}",code):
            return code
        print("Нужно ввести шесть цифр. Для отмены нажми Ctrl+C.")


async def sign_in(account, email, path=SESSION):
    auth = account.auth_service
    await auth.send_otp(email)
    result = await auth.confirm_otp(email, read_code("Код из письма (ввод скрыт) > "))
    if result.requires_two_factor:
        await auth.confirm_second_factor(result, read_code("Код из приложения 2FA > "))
    me = await account.get_me()
    if not me.id:
        raise ValueError("Нет профиля")
    save_session(account,path)
    return me


async def main():
    hosted = "--bothost" in sys.argv
    if hosted:
        from cryptography.fernet import Fernet
        key = getpass("Вставь BOT_STORAGE_KEY из Bothost (ввод скрыт) > ").strip()
        try:
            Fernet(key.encode())
        except ValueError:
            print("Проверь BOT_STORAGE_KEY. Вставь только значение, без имени переменной.")
            return
        os.environ["BOT_STORAGE_KEY"] = key
    else:
        prepare_storage()
    print("Playerok  |  Вход по электронной почте\n")
    if not hosted and SESSION.exists() and input("Заменить сохранённую сессию после входа? [y/N] > ").strip().lower() not in ("y","да"):
        return
    email = input("Почта аккаунта Playerok > ").strip()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+",email):
        print("Проверь адрес почты и запусти login.bat ещё раз.")
        return
    async with Account(retries=0) as account:
        if hosted:
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder)/"playerok.session"
                await sign_in(account,email,path)
                value = path.read_bytes().removeprefix(PREFIX).decode("ascii")
                subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-Command",
                                "Set-Clipboard -Value ([Console]::In.ReadToEnd())"],
                               input=value, text=True, check=True)
            print("Вход выполнен. Зашифрованное значение скопировано в буфер обмена.")
            print("Вставь его в PLAYEROK_SESSION в Bothost и перезапусти бота в течение 30 минут.")
            return
        me = await sign_in(account,email)
        print("Вход выполнен ·", me.username or me.id)
        print("Сессия сохранена. Перезапусти бота.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, EOFError):
        print("Вход отменён.")
    except RateLimitError:
        print("Слишком много попыток. Подожди и повтори вход позже.")
    except (BadRequestError, UnauthorizedError):
        print("Playerok отклонил вход. Проверь почту и используй свежий код.")
    except ForbiddenError:
        print("Playerok отклонил запрос. Проверь доступ к аккаунту на сайте.")
    except NetworkError:
        print("Нет связи с Playerok. Проверь интернет.")
    except Exception as exc:
        print("Не удалось завершить вход.", type(exc).__name__)
