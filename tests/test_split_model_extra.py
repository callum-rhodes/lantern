"""More SplitModel cases (web_app/shared_ui.py), covering what test_split_model.py doesn't."""
from __future__ import annotations

from decimal import Decimal

from web_app.shared_ui import OWED, PAID, PCT, VALUE, SplitModel

A, B, C = 1, 2, 3


def model(total_cents: int = 10000, people: tuple[int, ...] = (A, B)) -> SplitModel:
    m = SplitModel(A, total_cents)
    m.set_people(list(people))
    return m


def test_rebalance_two_people_in_currency() -> None:
    m = model()
    m.rebalance(OWED, A, 60.0)
    assert m.values[OWED] == {A: 60.0, B: 40.0} and m.auto[OWED] is False
    m.rebalance(OWED, A, 150.0)                                  # clamped to the total
    assert m.values[OWED] == {A: 100.0, B: 0.0}
    m.rebalance(OWED, A, -5.0)                                   # clamped to zero
    assert m.values[OWED] == {A: 0.0, B: 100.0}


def test_rebalance_in_percent_and_with_three_people() -> None:
    m = model()
    m.set_mode(OWED, PCT)
    m.rebalance(OWED, A, 25.5)
    assert m.values[OWED] == {A: 25.5, B: 74.5}
    m = model(9000, (A, B, C))
    m.rebalance(OWED, A, 30.0)
    assert m.values[OWED] == {A: 30.0, B: 30.0, C: 30.0}
    m.set_value(OWED, B, 0.0)
    m.set_value(OWED, C, 0.0)
    m.rebalance(OWED, A, 30.0)                                   # no weights: others share equally
    assert m.values[OWED] == {A: 30.0, B: 30.0, C: 30.0}


def test_rebalance_without_a_total_does_nothing() -> None:
    m = SplitModel(A, 0)
    m.rebalance(OWED, A, 10.0)
    assert m.auto[OWED] is True


def test_refill_variants() -> None:
    m = model(0)
    assert m.values[OWED] == {A: None, B: None} and m.cents(OWED) is None
    m = model(10000)
    m.set_mode(PAID, PCT)
    assert m.values[PAID] == {A: 100.0, B: 0.0}
    m.set_mode(PAID, PCT)                                        # same mode: no-op
    assert m.mode[PAID] == PCT


def test_set_mode_without_a_total() -> None:
    m = model(10000)
    m.set_value(OWED, A, 30.0)
    m.set_total(0)
    m.set_mode(OWED, PCT)
    assert m.values[OWED] == {A: None, B: None}


def test_percent_to_currency_falls_back_when_percentages_are_off() -> None:
    m = model(10000)
    m.set_mode(OWED, PCT)
    m.set_value(OWED, A, 30.0)
    m.set_value(OWED, B, 30.0)                                   # only 60%: not a valid split
    m.set_mode(OWED, VALUE)
    assert m.values[OWED] == {A: 30.0, B: 30.0}
    assert m.remaining(OWED) == (Decimal("40.00"), False)


def test_typed_columns_survive_people_changes() -> None:
    m = model(10000, (A, B))
    m.set_value(OWED, A, 70.0)
    m.set_value(OWED, B, 30.0)
    m.set_people([A, B, C])
    assert m.values[OWED] == {A: 70.0, B: 30.0, C: None}
    m.set_people([A])
    assert m.values[OWED] == {A: 70.0}


def test_invalid_numbers_are_flagged_not_crashes() -> None:
    m = model()
    assert m._cell_cents(None) == 0 and m._cell_cents(float("nan")) == -1
    m.set_value(OWED, A, float("nan"))
    assert m.cents(OWED) is None and m.remaining(OWED)[1] is False
    assert "add up" in (m.problem() or "")
    m.refill(OWED)
    m.set_mode(OWED, PCT)
    m.set_value(OWED, A, -1.0)
    assert m.cents(OWED) is None and m.remaining(OWED)[1] is False
