import pytest

from app.core.errors import UserError
from app.core.parsing import (
    format_duration, parse_duration, parse_user_ref, safe_text, strip_bot_mention, tokenize,
    validate_nick, validate_url,
)


def test_tokenize_keeps_mentions_with_spaces():
    assert tokenize("[id1|Павел Дуров] 10m спам") == ["[id1|Павел Дуров]", "10m", "спам"]


@pytest.mark.parametrize("token,expected", [
    ("123", 123), ("id123", 123), ("@id123", 123), ("[id5|Имя]", 5), ("[club7|Группа]", -7),
    ("https://vk.com/id42", 42), ("abc", None),
])
def test_parse_user_ref(token, expected):
    assert parse_user_ref(token) == expected


def test_parse_user_ref_bare_disabled():
    assert parse_user_ref("123", allow_bare=False) is None


@pytest.mark.parametrize("token,seconds", [
    ("10m", 600), ("1h", 3600), ("1d", 86400), ("1w", 604800),
    ("10мин", 600), ("1ч", 3600), ("1д", 86400), ("15", 900), ("2нед", 1209600),
])
def test_parse_duration(token, seconds):
    assert parse_duration(token) == seconds


@pytest.mark.parametrize("token", ["0m", "abc", "10x", "-5m", ""])
def test_parse_duration_invalid(token):
    assert parse_duration(token) is None


def test_format_duration():
    assert format_duration(90061) == "1 д 1 ч 1 мин"
    assert format_duration(60) == "1 мин"


def test_validate_url():
    assert validate_url("https://example.com/a", 2048) == "https://example.com/a"
    for bad in ("ftp://example.com", "https://", "javascript:alert(1)", "https://exa mple.com"):
        with pytest.raises(UserError):
            validate_url(bad, 2048)
    with pytest.raises(UserError):
        validate_url("https://example.com/" + "a" * 100, 50)


def test_validate_nick():
    assert validate_nick("Вася_1.2-3", 2, 32) == "Вася_1.2-3"
    for bad in ("a", "x" * 33, "с пробелом", "@nick", "#tag", "a/b", "a\\b", "ник\u0007"):
        with pytest.raises(UserError):
            validate_nick(bad, 2, 32)


def test_safe_text_neutralizes_mass_mentions():
    assert "@all" not in safe_text("привет @all и @online")


def test_strip_bot_mention():
    assert strip_bot_mention("[club5|@bot] /help", 5) == "/help"
    assert strip_bot_mention("[club6|@other] /help", 5) == "[club6|@other] /help"
