"""AIによる分類。プロンプトは prompts/classify.md を読み込む。"""
from __future__ import annotations

import json
import os
import re

from .config import prompt as load_prompt


def build_prompt(fields: dict) -> str:
    text = load_prompt("classify.md")
    for k, v in fields.items():
        text = text.replace("{" + k + "}", str(v))
    return text


def estimate_tokens(text: str) -> int:
    # 日本語はおおむね1文字≒1トークン、英数字は4文字≒1トークン。多めに見積もる
    ascii_chars = len(re.findall(r"[\x00-\x7f]", text))
    return int((len(text) - ascii_chars) * 1.0 + ascii_chars / 3.5) + 50


def estimate_cost_jpy(n_in: int, n_out: int, ai: dict) -> float:
    usd = n_in / 1e6 * ai["price_input_per_mtok"] + n_out / 1e6 * ai["price_output_per_mtok"]
    return usd * ai["usd_jpy"]


class Classifier:
    def __init__(self, ai: dict):
        import anthropic
        key = os.environ.get("ANTHROPIC_API_KEY", "")
        if not key:
            raise RuntimeError("ANTHROPIC_API_KEY が設定されていません")
        self.client = anthropic.Anthropic(api_key=key)
        self.ai = ai
        self.in_tokens = 0
        self.out_tokens = 0

    def classify(self, prompt_text: str) -> dict:
        msg = self.client.messages.create(
            model=self.ai["model"],
            max_tokens=self.ai["max_tokens"],
            messages=[{"role": "user", "content": prompt_text}],
        )
        self.in_tokens += msg.usage.input_tokens
        self.out_tokens += msg.usage.output_tokens
        text = "".join(getattr(b, "text", "") for b in msg.content)
        return parse_json(text)

    def cost_jpy(self) -> float:
        return estimate_cost_jpy(self.in_tokens, self.out_tokens, self.ai)


def parse_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, flags=re.S)
    if not m:
        return {"type": "解析失敗", "raw": text[:500]}
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return {"type": "解析失敗", "raw": text[:500]}


class BatchClassifier(Classifier):
    """同じ業種の複数社を1回で判定する。決まった指示文はプロンプトキャッシュで使い回す。"""

    def classify_group(self, system_text: str, user_text: str) -> list[dict]:
        msg = self.client.messages.create(
            model=self.ai["model"],
            max_tokens=self.ai["max_tokens"] * 3,
            system=[{"type": "text", "text": system_text, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": user_text}],
        )
        u = msg.usage
        cache_read = getattr(u, "cache_read_input_tokens", 0) or 0
        cache_write = getattr(u, "cache_creation_input_tokens", 0) or 0
        # キャッシュ読み出しは入力の1割、書き込みは1.25倍として費用に入れる
        self.in_tokens += u.input_tokens + int(cache_read * 0.1) + int(cache_write * 1.25)
        self.out_tokens += u.output_tokens
        text = "".join(getattr(b, "text", "") for b in msg.content)
        return parse_json_array(text)


def parse_json_array(text: str) -> list[dict]:
    m = re.search(r"\[.*\]", text, flags=re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
        return [d for d in data if isinstance(d, dict)]
    except json.JSONDecodeError:
        return []
