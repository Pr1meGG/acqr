"""Standalone name checks require neither an AI provider nor a linter."""

import pytest

from services.offline import detect_undefined_names


def test_reports_missing_name_once_per_line_without_guessing_a_value() -> None:
    """Report the name and line with guidance instead of a patch."""
    issues = detect_undefined_names("print(user, user)\nprint(user)")
    assert [item["line"] for item in issues] == [1, 2]
    issue = issues[0]
    assert issue["source"] == ["static"]
    assert issue["raw_err"]["message-id"] == "E0602"
    assert "user" in issue["explanation"]
    assert "spelling" in issue["suggestion"]
    assert issue["fix"] is None


@pytest.mark.parametrize(
    "code",
    [
        "def f(value=missing): return value",
        "def f(x): return x + missing",
        "print([x + missing for x in range(2)])",
        "def f(x: Forward): return missing",
    ],
)
def test_finds_unbound_globals(code: str) -> None:
    """Recognize missing names in defaults, function bodies and comprehensions."""
    (issue,) = detect_undefined_names(code)
    assert issue["message"] == "Undefined variable 'missing'"


@pytest.mark.parametrize(
    "code",
    [
        "import math as m\nprint(m.pi, __file__, __name__)",
        "def outer(x):\n def inner(): return x\n return inner",
        "print([i for i in range(3)])",
        "class C:\n x = 1\n y = x\n def f(self): return __class__",
        "try: pass\nexcept ValueError as err: print(err)",
        "from mod import *\nprint(dynamic)",
        "globals()['k'] = 42\nprint(k)",
        "exec('k = 42')\nprint(k)",
        "def f(x: Forward) -> Result: return x",
        "def f(): return later()\ndef later(): return 1",
        "if missing",
        "nonlocal missing",
    ],
)
def test_ignores_valid_or_ambiguous_reads_and_invalid_input(code: str) -> None:
    """Leave ambiguous cases to the full linter."""
    assert detect_undefined_names(code) == []
