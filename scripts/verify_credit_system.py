import os
import shutil

from fastapi.testclient import TestClient

from yunyu_shortvideo_factory.credits import CreditLedger, InsufficientCreditsError, quote_credits
from yunyu_shortvideo_factory.paths import TMP_DIR


def main() -> None:
    work_dir = TMP_DIR / "verify_credit_system"
    shutil.rmtree(work_dir, ignore_errors=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    ledger_path = work_dir / "credits.json"
    os.environ["YUNYU_CREDITS_PATH"] = str(ledger_path)
    try:
        verify_ledger_logic(ledger_path)
        verify_fastapi_credit_api(ledger_path)
        verify_batch_script_generation_refund(ledger_path)
        print("OK")
        print(f"ledger={ledger_path}")
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def verify_ledger_logic(ledger_path) -> None:
    ledger = CreditLedger(ledger_path, default_initial_balance=50)
    summary = ledger.summary()
    assert summary["account"]["balance"] == 50

    audio_quote = quote_credits("audio", "Yunyu test script.", voice_engine="voxcpm", voice_clone_mode="voice")
    assert audio_quote.amount > 0
    charge = ledger.spend(audio_quote.amount, audio_quote.operation, audio_quote.label, metadata=audio_quote.details)
    assert charge["account"]["balance"] == 50 - audio_quote.amount

    refund = ledger.refund(audio_quote.amount, audio_quote.operation, "verify refund")
    assert refund["account"]["balance"] == 50

    video_with_audio = quote_credits("video", "Yunyu video script.", voice_engine="voxcpm", audio_cached=False)
    video_cached = quote_credits("video", "Yunyu video script.", voice_engine="voxcpm", audio_cached=True)
    assert video_with_audio.amount > video_cached.amount

    try:
        ledger.spend(99999, "verify", "must fail")
        raise AssertionError("spend should fail when balance is insufficient")
    except InsufficientCreditsError as exc:
        assert exc.required == 99999
        assert exc.balance == 50

    account = ledger.create_account("customer_a", "Customer A", 12)
    assert account["id"] == "customer_a"
    assert account["balance"] == 12
    assert account["api_key"]
    assert ledger.validate_api_key("customer_a", account["api_key"])
    assert not ledger.validate_api_key("customer_a", "wrong")
    ledger.top_up(8, "verify top up", account_id="customer_a")
    assert ledger.summary("customer_a")["account"]["balance"] == 20
    txs = ledger.transactions("customer_a")
    assert any(tx["type"] == "credit" for tx in txs)


def verify_fastapi_credit_api(ledger_path) -> None:
    from yunyu_shortvideo_factory.app import app

    client = TestClient(app)
    summary = client.get("/api/credits").json()
    assert summary["enabled"] is True
    assert summary["account"]["balance"] == 50
    assert "video" in summary["pricing"]

    quote = client.post(
        "/api/credits/quote",
        json={"operation": "video", "script": "test", "voice_engine": "voxcpm", "audio_cached": False},
    ).json()["quote"]
    assert quote["amount"] > 0

    top_up = client.post("/api/credits/top-up", json={"amount": 25, "reason": "verify api top up"}).json()
    assert top_up["account"]["balance"] == 75
    assert top_up["transaction"]["amount"] == 25

    os.environ["YUNYU_CREDITS_ADMIN_TOKEN"] = "verify-admin-token"
    blocked_admin = client.post(
        "/api/credits/accounts",
        json={"account_id": "blocked_customer", "name": "Blocked", "initial_balance": 5},
    )
    assert blocked_admin.status_code == 403
    created = client.post(
        "/api/credits/accounts",
        headers={"X-Yunyu-Admin-Token": "verify-admin-token"},
        json={"account_id": "api_customer", "name": "API Customer", "initial_balance": 5},
    ).json()["account"]
    assert created["id"] == "api_customer"
    assert created["balance"] == 5
    assert created["api_key"]

    os.environ["YUNYU_REQUIRE_ACCOUNT_API_KEY"] = "1"
    customer_summary = client.get("/api/credits", params={"account_id": "api_customer"}).json()
    assert customer_summary.get("detail")
    customer_summary = client.get(
        "/api/credits",
        headers={"X-Yunyu-Api-Key": created["api_key"]},
        params={"account_id": "api_customer"},
    ).json()
    assert customer_summary["account"]["balance"] == 5
    os.environ.pop("YUNYU_REQUIRE_ACCOUNT_API_KEY", None)
    os.environ.pop("YUNYU_CREDITS_ADMIN_TOKEN", None)


def verify_batch_script_generation_refund(ledger_path) -> None:
    import yunyu_shortvideo_factory.app as app_module

    ledger = CreditLedger(ledger_path, default_initial_balance=50)
    ledger.create_account("batch_verify", "Batch Verify", 100)
    before = ledger.summary("batch_verify")["account"]["balance"]

    original = app_module.generate_script_with_api
    try:
        app_module.generate_script_with_api = lambda topic, prompt, agent: f"{topic}-{prompt[:6]}"
        scripts, receipts = app_module._generate_batch_scripts("batch topic", "", 2, "", "batch_verify")
        assert len(scripts) == 2
        assert len(receipts) == 2
        after_success = ledger.summary("batch_verify")["account"]["balance"]
        assert after_success < before
        assert sum(item["charged"] for item in receipts) == before - after_success

        calls = {"count": 0}

        def fail_on_second(topic, prompt, agent):
            calls["count"] += 1
            if calls["count"] == 2:
                raise RuntimeError("verify batch failure")
            return "first script"

        app_module.generate_script_with_api = fail_on_second
        before_failure = ledger.summary("batch_verify")["account"]["balance"]
        try:
            app_module._generate_batch_scripts("batch topic", "", 2, "", "batch_verify")
            raise AssertionError("batch script generation should fail")
        except RuntimeError:
            pass
        after_failure = ledger.summary("batch_verify")["account"]["balance"]
        assert after_failure == before_failure
    finally:
        app_module.generate_script_with_api = original


if __name__ == "__main__":
    main()
