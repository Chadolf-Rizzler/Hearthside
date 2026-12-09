"""Her reply language: his message decides, the configured language stays the default, and an explicit
request ("réponds en japonais") wins and is remembered until he says otherwise.
"""
from contract import emotions


def test_the_script_names_the_language():
    assert emotions.detect_lang("こんにちは、元気ですか？") == "ja"
    assert emotions.detect_lang("散歩に行きましょう") == "ja"        # kanji without kana is still Japanese
    assert emotions.detect_lang("안녕하세요") == "ko"
    assert emotions.detect_lang("Bonjour, ça va ?") == "fr"
    assert emotions.detect_lang("Are you there?") == "en"


def test_a_short_or_ambiguous_message_does_not_guess():
    assert emotions.detect_lang("Salut") == ""
    assert emotions.detect_lang("4821") == ""
    assert emotions.detect_lang("") == ""


def test_an_explicit_request_names_the_language():
    assert emotions.explicit_lang_request("Réponds en japonais.") == "ja"
    assert emotions.explicit_lang_request("Peux-tu répondre en japonais ?") == "ja"
    assert emotions.explicit_lang_request("answer in Korean please") == "ko"
    assert emotions.explicit_lang_request("Parle-moi en français") == "fr"
    assert emotions.explicit_lang_request("日本語で答えて") == "ja"
    assert emotions.explicit_lang_request("한국어로 말해줘") == "ko"
    assert emotions.explicit_lang_request("switch back to English") == "en"


def test_a_mention_or_a_negation_is_not_a_request():
    assert emotions.explicit_lang_request("I like Japanese food") == ""
    assert emotions.explicit_lang_request("je ne parle pas japonais") == ""
    assert emotions.explicit_lang_request("Bonjour, ça va ?") == ""


def test_the_setting_is_the_default_and_the_tie_breaker():
    assert emotions.reply_lang("fr", message="Salut") == ("fr", "setting")
    assert emotions.reply_lang("fr", message="こんにちは") == ("ja", "detected")
    assert emotions.reply_lang("fr", message="Are you there?") == ("en", "detected")
    assert emotions.reply_lang("en", message="Bonjour, ça va ?") == ("fr", "detected")
    assert emotions.reply_lang("klingon", message="") == ("en", "setting")
    # no message: exactly the old answer, so existing callers keep their behaviour
    assert emotions.reply_lang("en") == ("en", "setting")
    assert emotions.reply_lang("ja") == ("ja", "setting")


def test_an_explicit_request_wins_and_is_remembered():
    assert emotions.reply_lang("fr", message="Réponds en japonais.") == ("ja", "explicit")
    # a later ordinary French message keeps what he asked for until he tells her otherwise
    assert emotions.reply_lang("fr", message="Bonjour, ça va ?", override="ja") == ("ja", "explicit")
    assert emotions.reply_lang("fr", message="Réponds en français.", override="ja") == ("fr", "explicit")


def test_fixed_mode_is_the_old_behaviour():
    assert emotions.reply_lang("fr", message="こんにちは", mode="fixed") == ("fr", "setting")
    assert emotions.reply_lang("fr", message="こんにちは", mode="fixed", override="ja") == ("fr", "setting")
    # he can always ask for a language, even with the setting pinned
    assert emotions.reply_lang("fr", message="Réponds en japonais.", mode="fixed") == ("ja", "explicit")
