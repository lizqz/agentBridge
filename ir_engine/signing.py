"""Ed25519 验证报告签名与验签。

使用 PyNaCl 实现 Ed25519 密码学签名，确保验证报告不可篡改。
只签 passed/status/summary/checks 等不含环境路径的字段，保证平台无关性。
"""

from __future__ import annotations

import json
from typing import Any

from ir_engine.common import canonical_json


def generate_signing_keypair() -> tuple[bytes, bytes]:
    """生成 Ed25519 签名密钥对。

    返回 (signing_key_bytes, verify_key_bytes)。
    """
    from nacl.signing import SigningKey

    signing_key = SigningKey.generate()
    verify_key = signing_key.verify_key
    return signing_key.encode(), verify_key.encode()


def _build_signing_payload(report: dict[str, Any]) -> bytes:
    """构建待签名 payload：只取确定性字段，排除路径/时间戳。"""
    payload = {
        "passed": report.get("passed"),
        "status": report.get("status"),
        "summary": report.get("summary"),
        "checks": report.get("checks"),
    }
    return canonical_json(payload).encode("utf-8")


def sign_report(report: dict[str, Any], signing_key: bytes) -> dict[str, Any]:
    """对验证报告进行 Ed25519 签名。

    返回 {payload: report, signature: {alg, sig, publicKey}}。
    """
    from nacl.signing import SigningKey

    key = SigningKey(signing_key)
    payload_bytes = _build_signing_payload(report)
    signature = key.sign(payload_bytes).signature.hex()
    return {
        "payload": report,
        "signature": {
            "alg": "ed25519",
            "sig": signature,
            "publicKey": key.verify_key.encode().hex(),
        },
    }


def verify_signed_report(bundle: dict[str, Any]) -> bool:
    """验签 Ed25519 签名报告。

    返回 True 表示签名有效，False 表示被篡改。
    """
    from nacl.signing import VerifyKey
    from nacl.exceptions import BadSignatureError

    report = bundle.get("payload")
    sig_block = bundle.get("signature")
    if not isinstance(report, dict) or not isinstance(sig_block, dict):
        return False
    public_key_hex = sig_block.get("publicKey")
    sig_hex = sig_block.get("sig")
    if not public_key_hex or not sig_hex:
        return False
    try:
        verify_key = VerifyKey(bytes.fromhex(public_key_hex))
        payload_bytes = _build_signing_payload(report)
        verify_key.verify(payload_bytes, bytes.fromhex(sig_hex))
        return True
    except (BadSignatureError, ValueError, KeyError):
        return False
