"""Local estimated USD ledger. Reservations survive failures and restarts.

This is a planning guard, not a provider billing meter. Share one persistent
database between every model backend; image generation is separate.
"""
from datetime import datetime, timezone
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import sqlite3
import uuid

from .model_budget import BasicModeError


def setting(name, default):
    value = float(os.getenv(name) or default)
    if not math.isfinite(value) or value <= 0:
        raise ValueError(name + ' must be finite and positive')
    return value


class SpendGuard:
    def __init__(self, path):
        self.path = Path(path)
        self.daily = setting('KLEE_AI_DAILY_USD', 1.5)
        self.total = setting('KLEE_AI_TOTAL_USD', 60)
        # Conservative blended rates; cached input is charged at full input rate.
        self.input_rate = setting('KLEE_AI_INPUT_USD_PER_MILLION', 2)
        self.output_rate = setting('KLEE_AI_OUTPUT_USD_PER_MILLION', 10)
        self.search_rate = setting('KLEE_AI_SEARCH_USD', .01)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS spend_reservations (id TEXT PRIMARY KEY, day TEXT NOT NULL, usd REAL NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS daily_reset_requests (request_id TEXT PRIMARY KEY)')
            db.execute('CREATE TABLE IF NOT EXISTS daily_reset_reservations (id TEXT PRIMARY KEY)')

    @classmethod
    def from_env(cls):
        root = os.getenv('KLEE_DATA_DIR') or str(Path(__file__).resolve().parent.parent / 'data')
        return cls(Path(root) / 'ai_spend.sqlite3')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def cost(self, incoming, outgoing, searches):
        return (incoming * self.input_rate + outgoing * self.output_rate) / 1_000_000 + searches * self.search_rate

    @staticmethod
    def _usage(db, day):
        return db.execute("""
            SELECT COALESCE(SUM(r.usd), 0),
                   COALESCE(SUM(CASE WHEN r.day = ? THEN r.usd END), 0),
                   COALESCE(SUM(CASE WHEN r.day = ? AND reset.id IS NULL THEN r.usd END), 0)
              FROM spend_reservations AS r
              LEFT JOIN daily_reset_reservations AS reset ON reset.id = r.id
        """, (day, day)).fetchone()

    def reset_daily(self, request_id):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            inserted = db.execute('INSERT OR IGNORE INTO daily_reset_requests VALUES (?)', (str(request_id),))
            if not inserted.rowcount:
                return False
            day = datetime.now(timezone.utc).date().isoformat()
            # A late settlement will still update this reservation's lifetime
            # and UTC-day cost, without changing the new allowance window.
            db.execute("""
                INSERT OR IGNORE INTO daily_reset_reservations (id)
                SELECT id FROM spend_reservations WHERE day = ?
            """, (day,))
            return True

    def reserve(self, payload=None, *, search=False):
        payload = payload or {}
        encoded = json.dumps(payload, ensure_ascii=False,
            default=lambda item: item.model_dump(exclude_none=True)).encode('utf-8')
        maximum = payload.get('max_output_tokens', payload.get('max_tokens', 0))
        if len(encoded) > 96000 or not isinstance(maximum, int) or not 0 <= maximum <= 8192:
            raise BasicModeError('这次请求超过本地输入或输出预算，请缩小范围。')
        # UTF-8 bytes overestimate ordinary text tokens. Reserve extra input for
        # remote images and search results; never log the serialized payload.
        images = encoded.count(b'"input_image"') + encoded.count(b'"image_url"')
        searches = 1 if search else (payload.get('max_tool_calls', 0) if any(
            tool.get('type') == 'web_search' for tool in payload.get('tools', [])) else 0)
        incoming = len(encoded) + 1024 + images * 20000 + searches * 32000
        amount = self.cost(incoming, maximum, searches)
        identifier = uuid.uuid4().hex
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            day = datetime.now(timezone.utc).date().isoformat()
            total, _, window = self._usage(db, day)
            if total + amount > self.total:
                raise BasicModeError('Klee 的累计 AI 预算不足以预留本次请求。所有者可查看 /额度状态。')
            if amount > self.daily:
                raise BasicModeError('本次请求的预留金额超过整日预算，请缩小请求范围。')
            if window + amount > self.daily:
                raise BasicModeError('Klee 的今日 AI 预算不足。可等待 UTC 零点，或由所有者执行 /重置额度。')
            db.execute('INSERT INTO spend_reservations VALUES(?,?,?)', (identifier, day, amount))
        return identifier

    def settle(self, identifier, response):
        usage = getattr(response, 'usage', None)
        incoming = getattr(usage, 'input_tokens', getattr(usage, 'prompt_tokens', None))
        outgoing = getattr(usage, 'output_tokens', getattr(usage, 'completion_tokens', None))
        # Missing usage, cancellation and exceptions keep the reservation. This
        # prevents free retries when the provider may already have billed a call.
        if incoming is None or outgoing is None:
            return
        searches = sum(getattr(item, 'type', '') == 'web_search_call' for item in getattr(response, 'output', []) or [])
        amount = self.cost(max(0, incoming), max(0, outgoing), searches)
        with self.connect() as db:
            db.execute('UPDATE spend_reservations SET usd=? WHERE id=?', (amount, identifier))

    def summary(self):
        day = datetime.now(timezone.utc).date().isoformat()
        with self.connect() as db:
            total, today, window = self._usage(db, day)
        daily = (f'今日 UTC ${today:.3f}/${self.daily:.2f}' if today == window else
                 f'今日 UTC 合计 ${today:.3f}；重置后已用 ${window:.3f}/${self.daily:.2f}')
        return f'本地估算（含未结算预留）：{daily}；累计 ${total:.3f}/${self.total:.2f}。不是实际账单；图片生成及其他应用另计。'
