"""Unit tests for the deterministic analysis pipeline.

These run without GEMINI_API_KEY (see conftest), so they cover the
AST -> heuristic -> pylint layers only. Pylint runs as a subprocess in
analyze_code, which is why most cases here go through the detector
functions directly and only a few exercise the full pipeline.
"""

import re
from pathlib import Path

import pytest

from services.analyzer import (
    analyze_code,
    detect_logical_and_lint_issues,
    detect_runtime_risks,
    detect_structural_issues,
    detect_syntax_errors,
    detect_unterminated_strings,
    make_short_explanation,
    repair_unterminated_string,
    validate_and_repair_fix,
)


def errors(code):
    return analyze_code(code)["errors"]


# --- full pipeline -------------------------------------------------------

def test_clean_code_returns_no_issues():
    # Regression: clean code with no AI key used to return a placeholder
    # "Advanced analysis unavailable" system issue.
    assert errors("x = 1\nprint(x)\n") == []


@pytest.mark.parametrize("code", ["", "# just a comment\n"])
def test_empty_and_comment_only_code_return_no_issues(code):
    assert errors(code) == []


def test_missing_colon_is_syntax_issue_with_fix():
    (issue,) = errors("if x > 5\n    print(x)\n")
    assert issue["line"] == 1
    assert issue["type"] == "syntax"
    assert issue["severity"] == "high"
    assert issue["fix"]["changes"][0]["replacement"] == "if x > 5:"


def test_js_operator_gets_structural_fix_not_generic_invalid_syntax():
    found = errors("x = 5\nif x === 5:\n    print(x)\n")
    assert len(found) == 1
    assert "===" in found[0]["error"]
    assert found[0]["fix"]["changes"][0]["replacement"] == "if x == 5:"


def test_undefined_variable_reported():
    found = errors("print(username)\n")
    assert any("username" in e["error"] for e in found)


def test_issue_shape_is_stable():
    (issue,) = errors("if True\n    pass\n")
    assert {
        "issue_key", "line", "error", "short_explanation", "explanation",
        "fix", "suggestion", "source", "type", "root_cause", "severity",
        "confidence",
    } <= set(issue)


# --- detectors -----------------------------------------------------------

def test_detect_syntax_errors_valid_code():
    assert detect_syntax_errors("x = 1\n") == []


def test_detect_syntax_errors_reports_first_error_only():
    found = detect_syntax_errors("if True\n    pass\nfor i in range(3)\n    pass\n")
    assert len(found) == 1
    assert found[0]["source"] == ["ast"]


def test_unterminated_string_detector_offers_repair():
    found = detect_unterminated_strings('print("hello)\n')
    assert len(found) == 1
    assert found[0]["fix"]["new_code"] == 'print("hello")'


def test_repair_unterminated_string_leaves_good_line_alone():
    assert repair_unterminated_string('print("hello")') == (None, None)


def test_structural_detector_missing_colon_and_assignment_in_if():
    colon = detect_structural_issues("for i in range(3)\n    print(i)\n")
    assert any("Missing ':'" in i["message"] for i in colon)

    assign = detect_structural_issues("if score = 100:\n    print(score)\n")
    assert any("Assignment vs Equality" in i["message"] for i in assign)


def test_runtime_risks_division_by_zero_and_infinite_loop():
    div = detect_runtime_risks("total = 10 / 0\n")
    assert [i["message"] for i in div] == ["Division by zero"]

    loop = detect_runtime_risks("while True:\n    pass\n")
    assert [i["message"] for i in loop] == ["Possible infinite loop"]


@pytest.mark.parametrize(
    "code,expected",
    [
        ("def add(item, bucket=[]):\n    bucket.append(item)\n    return bucket\n",
         "Mutable default argument"),
        ("list = [1, 2]\nprint(list)\n", "Shadows built-in name 'list'"),
        ("x = 10\n", "Unused variable 'x'"),
        ("items = []\nitems = items.append(1)\nprint(items)\n",
         "Assigning list append to variable (returns None)"),
        ("def avg(total, count):\n    return total / count\n", "Unsafe division"),
    ],
)
def test_logical_and_lint_heuristics(code, expected):
    messages = [i["message"] for i in detect_logical_and_lint_issues(code)]
    assert expected in messages


def _apply_fix(code, fix):
    """Apply fix changes the way the frontend Apply button does."""
    lines = code.split("\n")
    for change in sorted(fix["changes"], key=lambda c: -c["line_start"]):
        lines[change["line_start"] - 1:change["line_end"]] = \
            change["replacement"].split("\n")
    return "\n".join(lines)


def _mutable_issue(code):
    found = [i for i in detect_logical_and_lint_issues(code)
             if i["message"] == "Mutable default argument"]
    assert len(found) == 1
    return found[0]


def test_mutable_default_list_fix_runs_and_isolates_calls():
    # Regression: fix used to only change [] to None, so applying it
    # crashed with AttributeError: 'NoneType' has no 'append'.
    code = (
        "def add_item(item, basket=[]):\n"
        "    basket.append(item)\n"
        "    return basket\n"
        "\n"
        "print(add_item('pen'))\n"
        "print(add_item('book'))\n"
    )
    fixed = _apply_fix(code, _mutable_issue(code)["fix"])
    assert "basket=None" in fixed
    assert "if basket is None:" in fixed
    assert "basket = []" in fixed
    namespace = {}
    exec(fixed, namespace)
    assert namespace["add_item"]("pen") == ["pen"]
    assert namespace["add_item"]("book") == ["book"]
    # Explicit argument still respected.
    assert namespace["add_item"]("ruler", ["pen"]) == ["pen", "ruler"]


def test_mutable_default_dict_fix_runs_and_isolates_calls():
    code = (
        "def tally(word, counts={}):\n"
        "    counts[word] = counts.get(word, 0) + 1\n"
        "    return counts\n"
    )
    fixed = _apply_fix(code, _mutable_issue(code)["fix"])
    assert "counts=None" in fixed
    assert "counts = {}" in fixed
    namespace = {}
    exec(fixed, namespace)
    assert namespace["tally"]("a") == {"a": 1}
    assert namespace["tally"]("b") == {"b": 1}


def test_mutable_default_set_and_nested_indent_fix_runs():
    code = (
        "def outer():\n"
        "    def collect(tag, seen=set()):\n"
        "        seen.add(tag)\n"
        "        return seen\n"
        "    return collect\n"
    )
    fixed = _apply_fix(code, _mutable_issue(code)["fix"])
    assert "        if seen is None:" in fixed
    assert "            seen = set()" in fixed
    namespace = {}
    exec(fixed, namespace)
    collect = namespace["outer"]()
    assert collect("x") == {"x"}
    assert collect("y") == {"y"}


def test_mutable_default_fix_preserves_docstring_position():
    code = (
        "def add_item(item, basket=[]):\n"
        '    """Add an item."""\n'
        "    basket.append(item)\n"
        "    return basket\n"
    )
    fixed = _apply_fix(code, _mutable_issue(code)["fix"])
    namespace = {}
    exec(fixed, namespace)
    assert namespace["add_item"].__doc__ == "Add an item."
    assert namespace["add_item"]("pen") == ["pen"]
    assert namespace["add_item"]("book") == ["book"]


def test_validate_and_repair_fix_rejects_fix_that_breaks_clean_code():
    fix = {"type": "patch",
           "changes": [{"line_start": 1, "line_end": 1, "replacement": "x = = 1"}]}
    validated, _ = validate_and_repair_fix("x = 1\nprint(x)\n", fix)
    assert validated is None


def test_short_explanation_is_short():
    text = make_short_explanation(
        "The variable 'username' is used but hasn't been defined yet. " * 3,
        "lint",
        "Undefined variable 'username'",
    )
    assert len(text.split()) <= 12


# --- 100-snippet corpus --------------------------------------------------
# Preserved from the old ad-hoc backend/test.py runner. It is a crash
# guard, not an accuracy benchmark: every snippet must go through the
# syntax/structural detectors without raising.

def _load_snippets():
    raw = (Path(__file__).parent / "fixtures" / "snippets_100.txt").read_text(
        encoding="utf-8"
    )
    blocks = re.split(r"### TEST (\d+)\s*\n", raw)
    snippets = {}
    i = 1
    while i + 1 < len(blocks):
        snippets[int(blocks[i])] = blocks[i + 1].strip()
        i += 2
    return snippets


def test_snippet_corpus_is_complete_and_never_crashes_detectors():
    snippets = _load_snippets()
    assert len(snippets) == 100
    for snippet_id, code in snippets.items():
        for detector in (detect_syntax_errors, detect_structural_issues,
                         detect_unterminated_strings, detect_runtime_risks,
                         detect_logical_and_lint_issues):
            result = detector(code)
            assert isinstance(result, list), (snippet_id, detector.__name__)
