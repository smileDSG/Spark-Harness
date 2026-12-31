"""Checks for LoCoMo offline retrieval candidate ranking."""

from locomo_ranker import bm25_index, rank


def test_bm25_uses_event_words_and_preserves_source_ids():
    turns = [
        {"dia_id": "D1:1", "speaker": "Gina", "session_date": "January 2023",
         "text": "Gina discussed a clothing store."},
        {"dia_id": "D2:1", "speaker": "Gina", "session_date": "February 2023",
         "text": "Gina launched an advertising campaign for her clothing store."},
    ]
    index = bm25_index(turns)
    assert rank("When did Gina launch an advertising campaign?", turns, index,
                variant="v1", limit=1) == ["D2:1"]


def test_speaker_is_soft_boost_not_filter():
    turns = [
        {"dia_id": "D1:1", "speaker": "Jon", "session_date": "January 2023",
         "text": "Gina started a fashion internship."},
        {"dia_id": "D2:1", "speaker": "Gina", "session_date": "February 2023",
         "text": "Gina talked about music."},
    ]
    index = bm25_index(turns)
    assert rank("What internship did Gina start?", turns, index,
                variant="v2", limit=2)[0] == "D1:1"
