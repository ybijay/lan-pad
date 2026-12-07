import pytest

from lanpad.detect import looks_like_markdown


@pytest.mark.parametrize(
    "text",
    [
        "# Notes\n\n- buy milk\n- call mum",
        "```python\nprint('hi')\n```",
        "| a | b |\n|---|---|\n| 1 | 2 |",
        "See **this** and [docs](https://example.com)",
        "1. first\n2. second\n\n> quoted",
    ],
)
def test_markdown(text):
    assert looks_like_markdown(text)


@pytest.mark.parametrize(
    "text",
    [
        "hello world",
        "https://example.com/some/path?x=1",
        "Meeting at 3pm - bring laptop",
        "#hashtag and more",
        "2 * 3 = 6",
    ],
)
def test_not_markdown(text):
    assert not looks_like_markdown(text)
