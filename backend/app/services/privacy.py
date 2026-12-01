"""Inspectable PII suggestions; redaction is explicit and runs before sending."""

import re

_PATTERNS = {
    "邮箱": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    "手机号": re.compile(r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)"),
    "身份证号": re.compile(r"(?<!\d)\d{17}[0-9Xx](?![A-Za-z0-9])"),
    "疑似银行卡号": re.compile(r"(?<!\d)\d{16,19}(?!\d)"),
}


def inspect(text: str) -> dict:
    found = []
    occupied = set()
    for label, pattern in _PATTERNS.items():
        for match in pattern.finditer(text):
            if any(index in occupied for index in range(match.start(), match.end())):
                continue
            occupied.update(range(match.start(), match.end()))
            found.append({"kind": label, "start": match.start(), "end": match.end(),
                          "masked": match.group(0)[:2] + "***" + match.group(0)[-2:]})
    redacted = text
    for item in sorted(found, key=lambda item: item["start"], reverse=True):
        redacted = redacted[:item["start"]] + f"[已脱敏{item['kind']}]" + redacted[item["end"]:]
    return {"items": found, "redacted": redacted, "notice": "规则无法识别全部姓名、地址或机构信息，请人工复核。"}


def redact_messages(messages: list[dict]) -> list[dict]:
    return [{**message, "content": inspect(message["content"])["redacted"]} for message in messages]
