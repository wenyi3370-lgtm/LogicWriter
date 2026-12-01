"""密码散列与会话令牌：仅标准库（pbkdf2_hmac + secrets），不引入第三方依赖。

约定：散列格式 "pbkdf2_sha256$<iterations>$<salt_hex>$<hash_hex>"，iterations
随算法演进可变，校验按存储值执行；会话令牌明文只出现在 Cookie 中，库里存
sha256 指纹——备份文件泄露不等于会话可直接冒用。
"""

import hashlib
import hmac
import secrets

PBKDF2_ITERATIONS = 240_000

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, iterations, salt_hex, hash_hex = stored.split("$")
    except (ValueError, AttributeError):
        return False
    if scheme != "pbkdf2_sha256" or not hash_hex:
        return False
    try:
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations)
        )
    except ValueError:
        return False
    return hmac.compare_digest(digest.hex(), hash_hex)


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_user_id() -> str:
    return "u_" + secrets.token_hex(12)


def new_password(length: int = 14) -> str:
    """随机初始密码（管理员引导用）。去掉易混淆字符。"""
    alphabet = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(length))
