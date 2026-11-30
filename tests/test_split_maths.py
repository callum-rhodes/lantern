"""The pure split functions in db/shared_transactions.py."""
from __future__ import annotations

import pytest

from db.shared_transactions import SplitError, pair_debts, percents_to_cents, shares


def test_split_error_is_a_value_error() -> None:
    assert issubclass(SplitError, ValueError)


# ---- percents_to_cents --------------------------------------------------

def test_percents_to_cents() -> None:
    assert percents_to_cents(10000, [50, 50]) == [5000, 5000]
    assert percents_to_cents(10000, ["25", "75"]) == [2500, 7500]
    assert percents_to_cents(10000, [33.33, 33.33, 33.33]) == [3334, 3333, 3333]   # extra cent to the first
    assert percents_to_cents(1, [50, 50]) == [1, 0]
    assert sum(percents_to_cents(999, [12.5, 37.5, 50])) == 999


@pytest.mark.parametrize("total, percents, message", [
    (10000, ["abc"], "numbers"),
    (10000, ["1/0"], "numbers"),
    (10000, [], "nobody"),
    (0, [100], "greater than zero"),
    (-5, [100], "greater than zero"),
    (True, [100], "greater than zero"),
    (10.5, [100], "greater than zero"),
    (10000, [-10, 110], "negative"),
    (10000, [50, 40], "add up to 100"),
])
def test_percents_to_cents_errors(total, percents, message) -> None:
    with pytest.raises(SplitError, match=message):
        percents_to_cents(total, percents)


# ---- shares -------------------------------------------------------------

def test_shares() -> None:
    assert shares(10000, [1, 1, 1]) == [3334, 3333, 3333]
    assert shares(100, [1, 2, 3]) == [17, 33, 50]
    assert shares(10, [0, 1]) == [0, 10]
    assert shares(0, [1, 1]) == [0, 0]
    assert shares(10, ["1.5", "1.5"]) == [5, 5]


@pytest.mark.parametrize("total, weights, message", [
    (10, ["x"], "numbers"),
    (-1, [1], "zero or more"),
    (True, [1], "zero or more"),
    (10, [], "nothing to share"),
    (10, [1, -1], "nothing to share"),
    (10, [0, 0], "nothing to share"),
])
def test_shares_errors(total, weights, message) -> None:
    with pytest.raises(SplitError, match=message):
        shares(total, weights)


# ---- pair_debts ---------------------------------------------------------

def test_pair_debts_simple_and_empty() -> None:
    assert pair_debts({1: 2500, 2: -2500}) == {(2, 1): 2500}
    assert pair_debts({}) == {}
    assert pair_debts({1: 0, 2: 0}) == {}


def test_pair_debts_spreads_over_creditors() -> None:
    assert pair_debts({1: 1000, 2: 1500, 3: -2500}) == {(3, 1): 1000, (3, 2): 1500}
    assert pair_debts({1: 3000, 2: -1000, 3: -2000}) == {(2, 1): 1000, (3, 1): 2000}


def test_pair_debts_is_independent_of_dict_order() -> None:
    assert pair_debts({5: 1, 4: 1, 9: -2}) == {(9, 4): 1, (9, 5): 1}
    assert pair_debts({9: -2, 4: 1, 5: 1}) == {(9, 4): 1, (9, 5): 1}


@pytest.mark.xfail(strict=True, reason="rounding is done per debtor, so with several debtors and "
                                       "creditors the lowest-id creditor can be over-credited by a cent")
def test_pair_debts_credit_each_creditor_exactly_their_net() -> None:
    nets = {1: 1, 2: 1, 3: -1, 4: -1}
    debts = pair_debts(nets)
    for creditor in (1, 2):
        assert sum(c for (_, cr), c in debts.items() if cr == creditor) == nets[creditor]


def test_pair_debts_must_balance() -> None:
    with pytest.raises(SplitError, match="do not balance"):
        pair_debts({1: 100, 2: -50})
