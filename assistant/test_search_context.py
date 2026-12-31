"""Local regression tests for follow-up retrieval context."""
import search


def test_short_follow_up_includes_assistant_topic():
    history = [
        {"role": "user", "text": "هل في خط المعادي؟"},
        {"role": "assistant", "text": "أيوه خط المعادي موجود"},
    ]
    assert search.search_text("وبكام؟", history) == "هل في خط المعادي؟\nأيوه خط المعادي موجود\nوبكام؟"


def test_retrieval_uses_only_last_five_bounded_turns():
    history = [{"role": "user", "text": str(i) * 250} for i in range(7)]
    expected = [turn["text"][:200] for turn in history[-5:]] + ["and then?"]
    assert search.search_text("and then?", history) == "\n".join(expected)


def test_standalone_question_does_not_need_history():
    question = "Where is the nearest stop? " * 4
    assert search.search_text(question, [{"role": "user", "text": "old topic"}]) == question
    assert search.search_text("وبكام؟", []) == "وبكام؟"
