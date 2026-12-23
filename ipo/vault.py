"""株価を使った部分の暗号化。ページ側はブラウザのWeb Cryptoで復号する。"""
from __future__ import annotations

import base64
import json
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

ITER = 600_000
_b = lambda x: base64.b64encode(x).decode()  # noqa: E731


def _key(pw: str, salt: bytes, it: int) -> bytes:
    return PBKDF2HMAC(hashes.SHA256(), 32, salt, it).derive(pw.encode())


def seal(obj, pw: str) -> dict:
    salt, iv = os.urandom(16), os.urandom(12)
    ct = AESGCM(_key(pw, salt, ITER)).encrypt(iv, json.dumps(obj, ensure_ascii=False).encode(), None)
    return {"v": 1, "iter": ITER, "salt": _b(salt), "iv": _b(iv), "data": _b(ct)}


def unseal(box: dict, pw: str):
    d = base64.b64decode
    try:
        return json.loads(AESGCM(_key(pw, d(box["salt"]), box["iter"])).decrypt(d(box["iv"]), d(box["data"]), None))
    except InvalidTag:
        return None  # 合言葉を変えたときは作り直す
