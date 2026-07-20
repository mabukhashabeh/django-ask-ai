"""Generic script/language matching for multilingual answers."""

from django_ask_ai.engine.language import dominant_script, ensure_answer_language, same_script


def test_dominant_script_arabic():
    assert dominant_script("كم عدد السندات؟") == "arabic"


def test_dominant_script_latin():
    assert dominant_script("how many orders?") == "latin"


def test_same_script_allows_numeric_only_answer():
    assert same_script("كم عدد السندات؟", "141115")


def test_same_script_rejects_english_for_arabic_question():
    assert not same_script(
        "شو هو السند لامر",
        "The detected order is a type of document.",
    )


def test_ensure_answer_language_rewrites_once():
    calls = []

    def rewrite(question: str, bad: str) -> str:
        calls.append((question, bad))
        return "السند لأمر وثيقة تمثل ديناً أو التزاماً."

    out = ensure_answer_language(
        "شو هو السند لامر",
        "The detected order is a type of document.",
        rewrite=rewrite,
    )
    assert dominant_script(out) == "arabic"
    assert len(calls) == 1
