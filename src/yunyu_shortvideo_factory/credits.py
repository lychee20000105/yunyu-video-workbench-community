from __future__ import annotations

import json
import hashlib
import hmac
import math
import os
import secrets
import threading
import contextlib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from .paths import CREDIT_LEDGER_PATH


DEFAULT_ACCOUNT_ID = "local_user"
DEFAULT_ACCOUNT_NAME = "本机默认账户"
DEFAULT_INITIAL_BALANCE = 1000
LEDGER_VERSION = 1

_LOCK = threading.RLock()


@contextlib.contextmanager
def _ledger_guard(path: Path):
    """Serialize ledger access across both threads and worker processes."""
    lock_path = path.with_name(path.name + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        with lock_path.open("a+b") as lock_file:
            if os.name == "nt":
                import msvcrt

                lock_file.seek(0)
                if lock_file.read(1) == b"":
                    lock_file.write(b"0")
                    lock_file.flush()
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
                try:
                    yield
                finally:
                    lock_file.seek(0)
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


class CreditError(RuntimeError):
    pass


class InsufficientCreditsError(CreditError):
    def __init__(self, account_id: str, required: int, balance: int) -> None:
        self.account_id = account_id
        self.required = required
        self.balance = balance
        super().__init__(f"积分不足：本次需要 {required}，当前余额 {balance}。")

    def to_detail(self) -> dict[str, Any]:
        return {
            "message": str(self),
            "account_id": self.account_id,
            "required": self.required,
            "balance": self.balance,
        }


@dataclass(frozen=True)
class CreditQuote:
    operation: str
    label: str
    amount: int
    details: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "operation": self.operation,
            "label": self.label,
            "amount": self.amount,
            "details": self.details,
        }


def credit_ledger_path() -> Path:
    override = os.getenv("YUNYU_CREDITS_PATH", "").strip()
    return Path(override) if override else CREDIT_LEDGER_PATH


def quote_credits(
    operation: str,
    script: str = "",
    *,
    count: int = 1,
    voice_engine: str = "",
    voice_clone_mode: str = "",
    audio_cached: bool = False,
    duration_seconds: float | None = None,
) -> CreditQuote:
    op = operation.strip().lower()
    script_chars = len((script or "").strip())
    count = max(1, min(int(count or 1), 100))
    duration = max(0.0, float(duration_seconds or 0.0))

    if op == "script":
        units = _ceil_units(script_chars, 200)
        amount = 6 + units * 2
        return CreditQuote(op, "AI 文案生成", amount, {"script_chars": script_chars, "text_units_200": units})

    if op == "copy_agent":
        units = _ceil_units(script_chars, 200)
        amount = 8 + units * 2
        return CreditQuote(op, "文案 Agent", amount, {"script_chars": script_chars, "text_units_200": units})

    if op == "audio":
        units = _ceil_units(script_chars, 100)
        engine = (voice_engine or "windows").strip().lower()
        base = {"windows": 8, "voxcpm": 18, "doubao": 20}.get(engine, 18)
        unit_cost = {"windows": 2, "voxcpm": 3, "doubao": 4}.get(engine, 3)
        clone_extra = 6 if engine == "voxcpm" and voice_clone_mode == "dialect" else 0
        amount = base + units * unit_cost + clone_extra
        return CreditQuote(
            op,
            "AI 配音生成",
            amount,
            {
                "script_chars": script_chars,
                "text_units_100": units,
                "voice_engine": engine or "windows",
                "voice_clone_mode": voice_clone_mode or "voice",
            },
        )

    if op == "mix_preview":
        return CreditQuote(op, "混音试听", 2, {"duration_seconds": round(duration, 2)})

    if op == "video":
        duration_units = _ceil_units(duration, 15) if duration else _ceil_units(max(script_chars, 1), 180)
        render_cost = 28 + duration_units * 4
        audio_quote = quote_credits("audio", script, voice_engine=voice_engine, voice_clone_mode=voice_clone_mode)
        amount = render_cost if audio_cached else render_cost + audio_quote.amount
        return CreditQuote(
            op,
            "AI 混剪成片",
            amount,
            {
                "script_chars": script_chars,
                "duration_seconds": round(duration, 2) if duration else None,
                "duration_units_15s": duration_units,
                "audio_cached": bool(audio_cached),
                "included_audio_credits": 0 if audio_cached else audio_quote.amount,
                "render_credits": render_cost,
            },
        )

    if op == "batch_script":
        single = quote_credits("script", script)
        amount = single.amount * count
        return CreditQuote(op, "批量 AI 文案生成", amount, {"count": count, "single_credits": single.amount})

    if op == "batch_video":
        single = quote_credits(
            "video",
            script,
            voice_engine=voice_engine,
            voice_clone_mode=voice_clone_mode,
            audio_cached=audio_cached,
            duration_seconds=duration,
        )
        amount = single.amount * count
        return CreditQuote(op, "批量 AI 混剪成片", amount, {"count": count, "single_credits": single.amount})

    raise CreditError(f"未知积分操作：{operation}")


class CreditLedger:
    def __init__(self, path: Path | None = None, default_initial_balance: int = DEFAULT_INITIAL_BALANCE) -> None:
        self.path = Path(path) if path else credit_ledger_path()
        self.default_initial_balance = max(0, int(default_initial_balance))
        self._legacy_keys_migrated = False

    def summary(self, account_id: str = DEFAULT_ACCOUNT_ID, limit: int = 30) -> dict[str, Any]:
        with _ledger_guard(self.path):
            ledger = self._load()
            account = self._ensure_account(ledger, account_id)
            self._save(ledger)
            return {
                "enabled": True,
                "account": self._public_account(account),
                "pricing": pricing_summary(),
                "transactions": self.transactions(account_id, limit=limit, _ledger=ledger),
            }

    def create_account(self, account_id: str, name: str = "", initial_balance: int = 0) -> dict[str, Any]:
        account_id = normalize_account_id(account_id)
        if not account_id:
            raise CreditError("账户 ID 不能为空。")
        with _ledger_guard(self.path):
            ledger = self._load()
            accounts = ledger.setdefault("accounts", {})
            if account_id in accounts:
                raise CreditError(f"账户已存在：{account_id}")
            account = {
                "id": account_id,
                "name": str(name or account_id).strip()[:60],
                "balance": max(0, int(initial_balance or 0)),
                "status": "active",
                "api_key_hash": _api_key_hash(api_key := _new_api_key()),
                "created_at": _now(),
                "updated_at": _now(),
            }
            accounts[account_id] = account
            self._append_transaction(
                ledger,
                account,
                "account_create",
                "create",
                0,
                "创建积分账户",
                {"initial_balance": account["balance"]},
            )
            if account["balance"] > 0:
                self._append_transaction(
                    ledger,
                    account,
                    "top_up",
                    "credit",
                    account["balance"],
                    "初始赠送积分",
                    {},
                )
            self._save(ledger)
            public = self._public_account(account)
            public["api_key"] = api_key
            return public

    def top_up(
        self,
        amount: int,
        reason: str = "",
        *,
        account_id: str = DEFAULT_ACCOUNT_ID,
        operator: str = "local_admin",
    ) -> dict[str, Any]:
        if int(amount or 0) <= 0:
            raise CreditError("充值积分必须大于 0。")
        with _ledger_guard(self.path):
            ledger = self._load()
            account = self._ensure_account(ledger, account_id)
            account["balance"] = int(account.get("balance", 0)) + int(amount)
            account["updated_at"] = _now()
            tx = self._append_transaction(
                ledger,
                account,
                "top_up",
                "credit",
                int(amount),
                str(reason or "本地管理员充值").strip()[:160],
                {"operator": str(operator or "local_admin")[:60]},
            )
            self._save(ledger)
            return {"transaction": tx, "account": self._public_account(account)}

    def spend(
        self,
        amount: int,
        operation: str,
        reason: str = "",
        *,
        account_id: str = DEFAULT_ACCOUNT_ID,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        amount = int(amount or 0)
        if amount <= 0:
            raise CreditError("扣减积分必须大于 0。")
        with _ledger_guard(self.path):
            ledger = self._load()
            account = self._ensure_account(ledger, account_id)
            balance = int(account.get("balance", 0))
            if balance < amount:
                raise InsufficientCreditsError(account_id, amount, balance)
            account["balance"] = balance - amount
            account["updated_at"] = _now()
            tx = self._append_transaction(
                ledger,
                account,
                operation,
                "debit",
                -amount,
                str(reason or "AI 算力消费").strip()[:160],
                metadata or {},
            )
            self._save(ledger)
            return {"transaction": tx, "account": self._public_account(account)}

    def refund(
        self,
        amount: int,
        operation: str,
        reason: str = "",
        *,
        account_id: str = DEFAULT_ACCOUNT_ID,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        amount = int(amount or 0)
        if amount <= 0:
            raise CreditError("退回积分必须大于 0。")
        with _ledger_guard(self.path):
            ledger = self._load()
            account = self._ensure_account(ledger, account_id)
            account["balance"] = int(account.get("balance", 0)) + amount
            account["updated_at"] = _now()
            tx = self._append_transaction(
                ledger,
                account,
                operation,
                "refund",
                amount,
                str(reason or "任务失败自动退回").strip()[:160],
                metadata or {},
            )
            self._save(ledger)
            return {"transaction": tx, "account": self._public_account(account)}

    def transactions(
        self,
        account_id: str = DEFAULT_ACCOUNT_ID,
        *,
        limit: int = 50,
        _ledger: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        ledger = _ledger if _ledger is not None else self._load()
        account_id = normalize_account_id(account_id) or DEFAULT_ACCOUNT_ID
        limit = max(1, min(int(limit or 50), 500))
        rows = [
            tx for tx in ledger.get("transactions", [])
            if str(tx.get("account_id", "")) == account_id
        ]
        return list(reversed(rows[-limit:]))

    def validate_api_key(self, account_id: str, api_key: str) -> bool:
        if not api_key:
            return False
        with _ledger_guard(self.path):
            ledger = self._load()
            account = self._ensure_account(ledger, account_id)
            expected = str(account.get("api_key_hash") or "")
            valid = bool(expected) and hmac.compare_digest(expected, _api_key_hash(str(api_key).strip()))
            if self._legacy_keys_migrated:
                self._save(ledger)
            return valid

    def _load(self) -> dict[str, Any]:
        self._legacy_keys_migrated = False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            return {"version": LEDGER_VERSION, "accounts": {}, "transactions": []}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise CreditError(f"积分账本无法读取，已停止写入以保护现有数据：{self.path}") from exc
        if not isinstance(data, dict):
            raise CreditError(f"积分账本格式无效，已停止写入以保护现有数据：{self.path}")
        data.setdefault("version", LEDGER_VERSION)
        data.setdefault("accounts", {})
        data.setdefault("transactions", [])
        accounts = data.get("accounts")
        if isinstance(accounts, dict):
            for account in accounts.values():
                if not isinstance(account, dict):
                    continue
                legacy_key = account.pop("api_key", None)
                if legacy_key:
                    account.setdefault("api_key_hash", _api_key_hash(str(legacy_key)))
                    self._legacy_keys_migrated = True
        return data

    def _save(self, ledger: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f"{self.path.name}.{uuid4().hex}.tmp")
        try:
            with tmp.open("x", encoding="utf-8") as handle:
                handle.write(json.dumps(ledger, ensure_ascii=False, indent=2))
                handle.flush()
                os.fsync(handle.fileno())
            if os.name != "nt":
                os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        finally:
            tmp.unlink(missing_ok=True)

    def _ensure_account(self, ledger: dict[str, Any], account_id: str) -> dict[str, Any]:
        account_id = normalize_account_id(account_id) or DEFAULT_ACCOUNT_ID
        accounts = ledger.setdefault("accounts", {})
        if account_id not in accounts:
            accounts[account_id] = {
                "id": account_id,
                "name": DEFAULT_ACCOUNT_NAME if account_id == DEFAULT_ACCOUNT_ID else account_id,
                "balance": self.default_initial_balance if account_id == DEFAULT_ACCOUNT_ID else 0,
                "status": "active",
                "api_key_hash": _api_key_hash(_new_api_key()),
                "created_at": _now(),
                "updated_at": _now(),
            }
            self._append_transaction(
                ledger,
                accounts[account_id],
                "account_create",
                "create",
                0,
                "自动创建积分账户",
                {"initial_balance": accounts[account_id]["balance"]},
            )
            if accounts[account_id]["balance"] > 0:
                self._append_transaction(
                    ledger,
                    accounts[account_id],
                    "top_up",
                    "credit",
                    accounts[account_id]["balance"],
                    "本机默认启动积分",
                    {},
                )
        return accounts[account_id]

    def _append_transaction(
        self,
        ledger: dict[str, Any],
        account: dict[str, Any],
        operation: str,
        tx_type: str,
        amount: int,
        reason: str,
        metadata: dict[str, Any],
    ) -> dict[str, Any]:
        tx = {
            "id": uuid4().hex[:16],
            "account_id": account["id"],
            "operation": operation,
            "type": tx_type,
            "amount": int(amount),
            "balance_after": int(account.get("balance", 0)),
            "reason": reason,
            "metadata": _safe_metadata(metadata),
            "created_at": _now(),
        }
        ledger.setdefault("transactions", []).append(tx)
        ledger["transactions"] = ledger["transactions"][-5000:]
        return tx

    @staticmethod
    def _public_account(account: dict[str, Any], include_api_key: bool = False) -> dict[str, Any]:
        public = {
            "id": account.get("id", DEFAULT_ACCOUNT_ID),
            "name": account.get("name", DEFAULT_ACCOUNT_NAME),
            "balance": int(account.get("balance", 0)),
            "status": account.get("status", "active"),
            "created_at": account.get("created_at", ""),
            "updated_at": account.get("updated_at", ""),
        }
        return public


def pricing_summary() -> dict[str, Any]:
    return {
        "script": "6 + 每 200 字 2 积分",
        "audio_windows": "8 + 每 100 字 2 积分",
        "audio_voxcpm": "18 + 每 100 字 3 积分，方言模式额外 6 积分",
        "audio_doubao": "20 + 每 100 字 4 积分；另按火山引擎账号实际用量计费",
        "video": "28 + 每 15 秒 4 积分；未复用试听音频时包含配音积分",
        "mix_preview": "2 积分/次",
        "copy_agent": "8 + 每 200 字 2 积分；违禁词本地检查不扣积分",
        "default_initial_balance": DEFAULT_INITIAL_BALANCE,
    }


def normalize_account_id(value: str) -> str:
    raw = str(value or "").strip()
    safe = "".join(ch for ch in raw if ch.isalnum() or ch in {"_", "-", "."})
    return safe[:64]


def credit_receipt(charge: dict[str, Any] | None, quote: CreditQuote | None = None) -> dict[str, Any]:
    if not charge:
        return {"charged": 0, "enabled": False}
    account = charge.get("account", {})
    tx = charge.get("transaction", {})
    return {
        "enabled": True,
        "charged": abs(int(tx.get("amount", 0))),
        "balance": int(account.get("balance", 0)),
        "account_id": account.get("id", DEFAULT_ACCOUNT_ID),
        "transaction_id": tx.get("id", ""),
        "operation": tx.get("operation", quote.operation if quote else ""),
        "label": quote.label if quote else tx.get("reason", ""),
        "quote": quote.to_dict() if quote else None,
    }


def _ceil_units(value: float | int, size: int) -> int:
    value = max(1, float(value or 1))
    return max(1, math.ceil(value / size))


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _safe_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    safe: dict[str, Any] = {}
    for key, value in (metadata or {}).items():
        key_text = str(key)[:60]
        if key_text.lower() in {"api_key", "token", "secret", "password"}:
            continue
        if isinstance(value, (int, float, bool)) or value is None:
            safe[key_text] = value
        else:
            safe[key_text] = str(value)[:240]
    return safe


def _new_api_key() -> str:
    return "yu_" + secrets.token_urlsafe(32)


def _api_key_hash(api_key: str) -> str:
    # Keys contain 256 bits of randomness, so a fast one-way digest is safe and
    # allows constant-time comparisons without storing recoverable credentials.
    return hashlib.sha256(b"yunyu-credit-api-key:v1:" + api_key.encode("utf-8")).hexdigest()
