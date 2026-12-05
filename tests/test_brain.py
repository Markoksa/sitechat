import pytest

from sitechat.brain import FaqIndex, MIN_CONFIDENCE, contact_details, intent_of, score_lead, tier, tokens
from conftest import FAQ


@pytest.mark.parametrize("text,intent", [
    ("hi", "greeting"), ("Hello there!", "greeting"), ("how much does it cost?", "pricing"), ("I want to book a call", "booking"),
    ("can I talk to a real person", "human"), ("please stop messaging me", "stop"), ("I need a bot for my shop", "buy"),
    ("thanks a lot", "thanks"), ("what colour is the sky?", "question"), ("blue", "other"),
    ("hi I would like to know about your delivery times for a shop", "question" if False else "other"),
])
def test_intents(text, intent):
    assert intent_of(text) == intent


def test_contact_details_extraction():
    assert contact_details("my name is sara ali, mail me at Sara.Ali@Example.com or +20 102 152 0370") == {"name": "Sara Ali", "email": "sara.ali@example.com", "phone": "+201021520370"}
    assert contact_details("just a question about 2024 prices") == {}
    assert contact_details("I'm Omar") == {"name": "Omar"}


def test_faq_retrieval_picks_the_right_answer_and_rejects_nonsense():
    idx = FaqIndex([{"question": q, "answer": a, "keywords": k} for q, a, k in FAQ])
    top = idx.search("what is the price of a bot")[0]
    assert "$300" in top[1]["answer"] and top[0] >= MIN_CONFIDENCE
    assert "3 to 7 days" in idx.search("how long will delivery take")[0][1]["answer"]
    assert idx.search("do you sell pizza") == [] or idx.search("do you sell pizza")[0][0] < MIN_CONFIDENCE
    assert idx.search("???") == [] and FaqIndex([]).search("price") == []


def test_tokens_drop_stopwords_and_plurals():
    assert tokens("What are the prices?") == ["price"]


def test_scoring_and_tiers():
    s = score_lead(0, "question", 0)
    s = score_lead(s, "pricing", 0)
    s = score_lead(s, "buy", 1)
    assert s >= 60 and tier(s) == "hot" and tier(35) == "warm" and tier(5) == "cold"
    assert score_lead(100, "buy", 2) == 100 and score_lead(80, "stop", 0) == 0


def test_a_question_that_is_only_stop_words_still_matches_itself():
    from sitechat.brain import FaqIndex
    index = FaqIndex([{"question": "What do you do?", "answer": "We build bots.", "keywords": ""}, {"question": "How much is it?", "answer": "From $29.", "keywords": "price"}])
    assert index.search("what do you do")[0][1]["answer"] == "We build bots."
    assert index.search("WHAT DO YOU DO?!")[0][0] == 1.0
