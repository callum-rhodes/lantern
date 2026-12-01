"""The full demo scenario and the separate demo database (db/demo.py)."""
from __future__ import annotations

from db import core, demo, payment_recurring, recurring, shared_transactions, users


def sam_id() -> int:
    return next(u["id"] for u in users.list_users() if u["name"] == "Sam")


def test_scenario_covers_every_feature() -> None:
    demo_id = demo.seed_demo_scenario(seed=1, years=1)
    sam = sam_id()
    assert shared_transactions.shared_balances(demo_id) == [
        {"user_id": sam, "name": "Sam", "cents": 2320}]            # unsettled, Sam owes Demo
    assert len(shared_transactions.list_shared_pending(demo_id)) == 1
    assert len(shared_transactions.list_shared_pending(sam)) == 3
    assert any(s["status"] == "rejected" for s in shared_transactions.list_shared(demo_id))
    assert len(recurring.list_pending(demo_id)) == 2
    assert len(payment_recurring.list_payment_recurring(demo_id)) == 1
    kinds = [s["kind"] for s in shared_transactions.list_settlements(demo_id)]
    assert kinds == ["payment"] * 3
    demo.seed_demo_scenario(seed=2, years=1)                        # re-running changes nothing
    assert len(users.list_users()) == 2


def test_rebuild_is_separate_and_starts_fresh(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("LANTERN_DEMO_DB_PATH", str(tmp_path / "demo.db"))
    demo.rebuild_demo_database(seed=1)
    with core.use_path(demo.demo_db_path()):
        assert {u["name"] for u in users.list_users()} == {"Demo", "Sam"}
        users.add_user("Extra", "pass1234")
    demo.rebuild_demo_database(seed=1)
    with core.use_path(demo.demo_db_path()):
        assert {u["name"] for u in users.list_users()} == {"Demo", "Sam"}
    assert users.list_users() == []                                 # the real database is untouched