import pytest

import render_api


@pytest.mark.parametrize("text,expected", [
    ("https://github.com/foo/bar", ("https://github.com/foo/bar", None)),
    ("https://github.com/foo/bar.git", ("https://github.com/foo/bar", None)),
    ("https://github.com/foo/bar/tree/dev", ("https://github.com/foo/bar", "dev")),
    ("https://github.com/foo/bar/tree/feature/x", ("https://github.com/foo/bar", "feature/x")),
    ("git@github.com:foo/bar.git", ("https://github.com/foo/bar", None)),
    ("foo/bar", ("https://github.com/foo/bar", None)),
    ("github.com/foo/bar/", ("https://github.com/foo/bar", None)),
])
def test_parse_repo_url_ok(text, expected):
    assert render_api.parse_repo_url(text) == expected


@pytest.mark.parametrize("text", ["", "hello", "https://github.com/foo", "https://evil.com/a/b", "a b/c"])
def test_parse_repo_url_bad(text):
    with pytest.raises(ValueError):
        render_api.parse_repo_url(text)
