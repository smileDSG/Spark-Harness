"""Deterministic source-date checks for the development audit."""

import pytest

from audit_locomo_temporal import event_day, stated_gold_day


def test_relative_day_uses_source_timestamp_not_conversation_text():
    assert event_day("11:24 am on 25 April, 2023", "yesterday") == "2023-04-24"
    assert event_day("11:24 am on 25 April, 2023", "Yesterday") == "2023-04-24"
    assert event_day("1:14 pm on 25 May, 2023", "last Saturday") == "2023-05-20"


def test_unknown_expression_is_not_guessed():
    with pytest.raises(ValueError, match="unsupported exact-day"):
        event_day("1:14 pm on 25 May, 2023", "last week")


def test_stated_gold_date_accepts_both_locomo_date_formats():
    assert stated_gold_day("7 May 2023") == "2023-05-07"
    assert stated_gold_day("19 January, 2023") == "2023-01-19"
