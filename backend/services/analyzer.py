import os
import tempfile
import subprocess
import sys
import json
import ast
import re
from typing import List, Dict, Any
from services.ai_explainer import generate_llm_insights
from services.feedback_engine import adjust_confidence
from services.offline import detect_undefined_names

# ---------------------------------------------------------------------------
# Pylint runner
# ---------------------------------------------------------------------------
def run_pylint(code: str) -> str:
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".py", mode="w", encoding="utf-8") as tmp:
            tmp.write(code)
            tmp.flush()
            tmp_path = tmp.name

        try:
            result = subprocess.run(
                # sys.executable -m pylint: works even when the venv bin dir
                # is not on PATH (uvicorn by absolute path / Docker /
                # serverless). Timeout + OSError guard: if pylint is
                # missing or hangs, return "" and the caller treats it as
                # "no pylint issues" — heuristics still run.
                [sys.executable, "-m", "pylint", tmp_path, "--output-format=json", "--score=no"],
                capture_output=True, text=True, check=False, timeout=20,
            )
        except (subprocess.TimeoutExpired, OSError):
            return ""
        # Fatal and usage errors mean the report is unreliable.
        if result.returncode < 0 or result.returncode & 33:
            return ""
        return result.stdout.replace(tmp_path, "<your_file>")
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)


# ---------------------------------------------------------------------------
# Fallback Logic (Deterministic)
# ---------------------------------------------------------------------------
def get_fallback_insight(code: str, error_detail: Dict[str, Any]) -> Dict[str, Any]:
    """
    Deterministic fallback logic when LLM fails.
    """
    line_num = error_detail.get("line", 1)
    msg = error_detail.get("message", "").lower()
    symbol = error_detail.get("symbol", "").lower()
    
    lines = code.splitlines()
    line_content = lines[line_num - 1] if 0 < line_num <= len(lines) else ""
    trimmed_line = line_content.strip()

    explanation = f"Python found an issue: {msg}"
    fix = None
    suggestion = "Check the syntax on this line for typos."

    if symbol in {"undefined-variable", "used-before-assignment"} or "nameerror" in msg:
        match = re.search(r"'([^']+)'", error_detail.get("message", ""))
        name = match.group(1) if match else "variable"
        explanation = f"Python cannot find a value for '{name}' at this point."
        suggestion = f"Check the spelling of '{name}' or define it before this line."
        if symbol == "used-before-assignment":
            suggestion = f"Assign '{name}' on every path before reading it."
    elif symbol == "import-error":
        explanation = "Python could not find the module in the analysis environment."
        suggestion = "Check the module name and whether it is installed in your environment."
    elif "syntax-error" in symbol or "syntaxerror" in msg:
        if any(kw in trimmed_line for kw in ["if", "for", "while", "def"]) and not trimmed_line.endswith(":"):
            explanation = "Missing colon ':' at the end of the block header."
            fix = make_structured_fix(line_num, line_content.rstrip() + ":")
            suggestion = "Add ':' at the end of this line to open the block."

    return {"explanation": explanation, "fix": fix, "suggestion": suggestion}


def normalize(msg: str) -> str:
    return msg.lower().strip() if msg else ""


def make_structured_fix(line_num: int, new_code: str) -> Dict[str, Any]:
    """Return a replace_line fix with a backward-compatible changes[] entry."""
    return {
        "type": "replace_line",
        "line": line_num,
        "new_code": new_code,
        # kept for backward-compat with existing applyFix path
        "changes": [
            {
                "line_start": line_num,
                "line_end": line_num,
                "replacement": new_code
            }
        ]
    }


def filter_suggestion(sugg: str | None) -> str:
    if not sugg: return ""
    lower = sugg.lower()
    bad_phrases = ["use linter", "use ide", "flake8", "pylint", "linter plugin", "check syntax", "review code"]
    if any(p in lower for p in bad_phrases):
        return "Review the logic and correct the structure."
    return sugg


def make_short_explanation(explanation: str, issue_type: str, message: str) -> str:
    """Condense any explanation to ≤12 words, jargon-free."""
    # Fast-path: type-aware deterministic summaries
    if not explanation:
        explanation = ""
    msg_lower = (message or "").lower()
    exp_lower = explanation.lower()

    # Unterminated string
    if "unterminated string" in msg_lower or "unterminated string" in exp_lower:
        q = "'" if "'" in (message or "") else '"'
        return f"Missing closing {q} in the string."
    # Missing colon
    if "missing colon" in exp_lower or "expected ':'" in exp_lower or "missing colon" in msg_lower:
        return "Add ':' at the end of the block header."
    # Division by zero
    if "division by zero" in msg_lower:
        return "Dividing by zero will crash the program."
    # Infinite loop
    if "infinite loop" in msg_lower or "infinite" in exp_lower:
        return "This loop has no obvious exit."
    # Mutable default
    if "mutable default" in msg_lower:
        return "Default list is shared across all function calls."
    # Undefined variable
    if "undefined" in msg_lower or "not defined" in exp_lower or "hasn't been defined" in exp_lower:
        var_match = re.search(r"'([^']+)'", message or explanation)
        var = var_match.group(1) if var_match else "variable"
        return f"'{var}' is used before being defined."
    # Unused variable
    if "unused variable" in msg_lower:
        var_match = re.search(r"'([^']+)'", message or "")
        var = var_match.group(1) if var_match else "variable"
        return f"'{var}' is assigned but never used."
    # Shadows builtin
    if "shadows built-in" in msg_lower or "shadow" in msg_lower:
        return "This name overwrites a Python built-in."
    # Unsafe division
    if "unsafe division" in msg_lower:
        return "Division without a zero check may crash."
    # Missing return
    if "missing return" in msg_lower:
        return "Function may not return a value."
    # Wrong square
    if "square" in msg_lower and ("add" in exp_lower or "multiply" in exp_lower):
        return "Wrong formula: use multiplication, not addition."

    # Generic fallback: take first sentence, truncate to 12 words
    first_sentence = re.split(r'[.!?]', explanation.strip())[0].strip()
    words = first_sentence.split()
    if len(words) <= 12:
        return first_sentence + ("" if first_sentence.endswith(".") else ".")
    return " ".join(words[:12]) + "…"

def repair_unterminated_string(line: str) -> tuple:
    """
    Detects and repairs an unterminated string on a single line.
    Returns (repaired_line, quote_char) or (None, None) if no issue found.
    """
    # Track string state using a simple scanner (handles mixed quotes)
    in_string = False
    current_quote = None
    i = 0
    while i < len(line):
        ch = line[i]
        if ch == '\\' and in_string:
            i += 2  # skip escaped character
            continue
        if not in_string and ch in ('"', "'"):
            # Check for triple-quote strings (pass them through)
            triple = line[i:i+3]
            if triple in ('"""', "'''"):
                end = line.find(triple, i + 3)
                if end == -1:
                    # Unclosed triple-quote — append the triple and return
                    return line.rstrip() + triple, triple
                i = end + 3
                continue
            in_string = True
            current_quote = ch
        elif in_string and ch == current_quote:
            in_string = False
            current_quote = None
        i += 1

    if in_string and current_quote:
        # Find best insert position: before closing ')' or ']' or end of line
        rstripped = line.rstrip()
        # Insert before trailing closing brackets if present
        trailing = ""
        j = len(rstripped) - 1
        while j >= 0 and rstripped[j] in ')]':
            trailing = rstripped[j] + trailing
            j -= 1
        base = rstripped[:j + 1]
        repaired = base + current_quote + trailing
        return repaired, current_quote

    return None, None


def validate_and_repair_fix(code: str, fix: dict) -> tuple:
    if not fix or "changes" not in fix:
        return None, None

    # If the original file already has syntax errors we cannot use a whole-file
    # ast.parse to validate a single-line fix — it would always fail.
    # In that case we skip the strict gate and trust the per-line repair logic.
    original_already_broken = False
    try:
        ast.parse(code)
    except SyntaxError:
        original_already_broken = True

    lines = code.splitlines()
    modified_lines = lines[:]
    repaired_suggestion = None
    
    changes = sorted(fix["changes"], key=lambda c: c.get("line_start", 1), reverse=True)
    
    for change in changes:
        line_start = change.get("line_start", 1)
        line_end = change.get("line_end", line_start)
        replacement = change.get("replacement", "")
        
        # 1. Repair unterminated strings first
        repaired_str, quote_char = repair_unterminated_string(replacement)
        if repaired_str is not None:
            replacement = repaired_str
            change["replacement"] = replacement
            repaired_suggestion = f"Add closing {quote_char!r} to complete the string"

        # 2. Repair unbalanced parentheses
        open_p = replacement.count('(')
        close_p = replacement.count(')')
        if open_p > close_p:
            replacement = replacement.rstrip() + (")" * (open_p - close_p))
            change["replacement"] = replacement
            if not repaired_suggestion:
                if "print" in replacement:
                    repaired_suggestion = "Add closing ')' to complete the print statement"
                else:
                    repaired_suggestion = "Add closing ')' to complete the statement"
            
        if 1 <= line_start <= len(modified_lines):
            modified_lines[line_start-1 : line_end] = replacement.splitlines()
            
    simulated_code = "\n".join(modified_lines)

    if not original_already_broken:
        # Strict mode: original was clean → fix must also produce clean code.
        try:
            ast.parse(simulated_code)
        except SyntaxError:
            return None, None
    else:
        # Relaxed mode: original already had errors.
        # Discard the fix only if the replacement line itself is still broken
        # when parsed in isolation (avoids offering a fix that makes things worse).
        if len(changes) == 1:
            isolated = changes[0].get("replacement", "").strip()
            test_parse = isolated
            if isolated.endswith(":") and any(isolated.startswith(kw) for kw in ["if", "elif", "else", "for", "while", "def", "class", "with", "try", "except", "finally"]):
                test_parse = isolated + "\n    pass"
            try:
                ast.parse(test_parse)
            except SyntaxError:
                return None, None

    # If any repair was made, upgrade to the richer replace_line format.
    if repaired_suggestion and len(changes) == 1:
        c = changes[0]
        return make_structured_fix(c["line_start"], c["replacement"]), repaired_suggestion

    return fix, repaired_suggestion


def detect_unterminated_strings(code: str) -> List[Dict]:
    """Heuristic: find lines with unclosed string literals and generate a fix."""
    issues = []
    lines = code.splitlines()
    for i, line in enumerate(lines):
        line_num = i + 1
        repaired, quote_char = repair_unterminated_string(line)
        if repaired is None:
            continue

        # Build a candidate full code with the repair applied
        candidate_lines = lines[:]
        candidate_lines[i] = repaired
        try:
            ast.parse("\n".join(candidate_lines))
        except SyntaxError:
            # Fix didn't fully resolve — skip, validate_and_repair_fix will handle it
            pass

        issues.append({
            "line": line_num,
            "type": "syntax",
            "message": "Unterminated string literal",
            "root_cause": "String opened but not closed",
            "severity": "high",
            "confidence": 0.95,
            "source": ["heuristic"],
            "fix": make_structured_fix(line_num, repaired),
            "explanation": f"A string starting with {quote_char!r} on this line is never closed.",
            "suggestion": f"Add closing {quote_char!r} to complete the string"
        })
    return issues


def _loop_has_exit(loop: ast.While) -> bool:
    pending: list[tuple[ast.AST, bool]] = [(stmt, False) for stmt in loop.body]
    while pending:
        node, nested = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(node, ast.If) and isinstance(node.test, ast.Constant):
            branch = node.body if node.test.value else node.orelse
            pending.extend((stmt, nested) for stmt in branch)
            continue
        if isinstance(node, (ast.Return, ast.Raise)):
            return True
        if isinstance(node, ast.Break) and not nested:
            return True
        if isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
            pending.extend((stmt, True) for stmt in node.body)
            pending.extend((stmt, nested) for stmt in node.orelse)
        else:
            pending.extend((child, nested) for child in ast.iter_child_nodes(node))
    return False


def detect_runtime_risks(code: str) -> List[Dict]:
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []

    issues = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.BinOp, ast.AugAssign)) and isinstance(
            node.op, (ast.Div, ast.FloorDiv, ast.Mod)
        ):
            divisor = node.right if isinstance(node, ast.BinOp) else node.value
            while isinstance(divisor, ast.UnaryOp) and isinstance(divisor.op, (ast.USub, ast.UAdd)):
                divisor = divisor.operand
            if not isinstance(divisor, ast.Constant) or divisor.value != 0:
                continue
            if isinstance(node.op, ast.Mod) and (
                isinstance(node, ast.AugAssign)
                or not isinstance(node.left, ast.Constant)
                or not isinstance(node.left.value, (int, float))
            ):
                # Percent also formats strings.
                continue
            issues.append({
                "line": node.lineno,
                "type": "runtime",
                "message": "Division by zero",
                "root_cause": "Hardcoded division by zero",
                "severity": "high",
                "confidence": 0.95,
                "source": ["heuristic"],
                "fix": None,
                "explanation": "A zero divisor raises ZeroDivisionError in numeric division or modulo.",
                "suggestion": "Check the divisor and decide how to handle zero before calculating.",
            })
        elif (isinstance(node, ast.While) and isinstance(node.test, ast.Constant)
              and node.test.value is True and not _loop_has_exit(node)):
            issues.append({
                "line": node.lineno,
                "type": "runtime",
                "message": "Possible infinite loop",
                "root_cause": "Unconditional loop with no visible exit",
                "severity": "medium",
                "confidence": 0.5,
                "source": ["heuristic"],
                "fix": None,
                "explanation": "This loop repeats without a visible break, return or raise.",
                "suggestion": "If the loop should stop, add a condition for when to exit.",
            })
    return issues


def _mutable_default_issues(code: str, lines: List[str]) -> List[Dict]:
    """Mutable-default issues whose fix is complete and runnable.

    Changing ``basket=[]`` to ``basket=None`` alone breaks the function
    (``None`` has no ``append``), so the suggested patch also inserts
    ``if basket is None: basket = []`` as the first statement (after any
    docstring), preserving the original container expression and indent.
    Covers list/dict/set literals and ``list()``/``dict()``/``set()`` calls.
    """
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []

    def is_mutable(node) -> bool:
        if isinstance(node, (ast.List, ast.Dict, ast.Set)):
            return True
        return (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in ("list", "dict", "set")
        )

    issues = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        positional = list(node.args.posonlyargs) + list(node.args.args)
        pairs = list(zip(positional[len(positional) - len(node.args.defaults):],
                         node.args.defaults))
        pairs += [(arg, default) for arg, default
                  in zip(node.args.kwonlyargs, node.args.kw_defaults)
                  if default is not None]
        mutable = [(arg.arg, default) for arg, default in pairs
                   if is_mutable(default)]
        if not mutable or not node.body:
            continue

        def_indent = lines[node.lineno - 1][:node.col_offset]
        first = node.body[0]
        one_liner = first.lineno == node.lineno
        if one_liner:
            body_indent = def_indent + "    "
        else:
            prefix = lines[first.lineno - 1][:first.col_offset]
            body_indent = prefix if prefix.strip() == "" else def_indent + "    "
        unit = "\t" if body_indent.startswith("\t") else "    "
        init_lines = []
        for param, default in mutable:
            initializer = ast.get_source_segment(code, default) or "[]"
            init_lines.append(f"{body_indent}if {param} is None:")
            init_lines.append(f"{body_indent}{unit}{param} = {initializer}")
        init_block = "\n".join(init_lines)

        changes = []
        if one_liner:
            # Expand `def f(x=[]): body` into header + init + body.
            header = lines[node.lineno - 1][:first.col_offset].rstrip()
            for param, default in sorted(mutable, key=lambda p: -p[1].col_offset):
                segment = ast.get_source_segment(code, default)
                if segment and segment in header:
                    header = header.replace(segment, "None", 1)
            body_text = lines[node.lineno - 1][first.col_offset:]
            changes.append({
                "line_start": node.lineno,
                "line_end": node.lineno,
                "replacement": f"{header}\n{init_block}\n{body_indent}{body_text}",
            })
        else:
            # Signature: replace each mutable default with None, grouping
            # defaults that share a line range into a single change.
            by_range: Dict[tuple, list] = {}
            for param, default in mutable:
                by_range.setdefault((default.lineno, default.end_lineno),
                                    []).append(default)
            for (start, end), defaults in sorted(by_range.items()):
                if start == end:
                    text = lines[start - 1]
                    for default in sorted(defaults, key=lambda d: -d.col_offset):
                        text = (text[:default.col_offset] + "None"
                                + text[default.end_col_offset:])
                    replacement = text
                else:
                    replacement = (lines[start - 1][:defaults[0].col_offset]
                                   + "None"
                                   + lines[end - 1][defaults[-1].end_col_offset:])
                changes.append({"line_start": start, "line_end": end,
                                "replacement": replacement})
            # Init block: after the docstring if there is one, else before
            # the first statement (prepended to its first line).
            is_docstring = (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            )
            if is_docstring and len(node.body) > 1:
                doc = "\n".join(lines[first.lineno - 1:first.end_lineno])
                changes.append({
                    "line_start": first.lineno,
                    "line_end": first.end_lineno,
                    "replacement": f"{doc}\n{init_block}",
                })
            else:
                changes.append({
                    "line_start": first.lineno,
                    "line_end": first.lineno,
                    "replacement": f"{init_block}\n{lines[first.lineno - 1]}",
                })

        names = ", ".join(f"`{param}`" for param, _ in mutable)
        issues.append({
            "line": node.lineno,
            "type": "logical",
            "message": "Mutable default argument",
            "root_cause": "Default arguments evaluated once",
            "severity": "medium",
            "confidence": 0.95,
            "source": ["heuristic"],
            "fix": {"type": "patch", "changes": changes},
            "explanation": (
                f"A mutable default for {names} is created once and shared "
                "across every function call, so changes leak between calls."
            ),
            "suggestion": (
                "Use `None` as the default and create a fresh container "
                "inside the function when the argument is `None`."
            ),
        })
    return issues


def detect_logical_and_lint_issues(code: str) -> List[Dict]:
    issues = []
    lines = code.splitlines()
    issues.extend(_mutable_default_issues(code, lines))

    # 1. Simple text-based heuristics
    for i, line in enumerate(lines):
        line_num = i + 1
        trimmed = line.strip()
        
        # Shadowing built-in
        import builtins
        match = re.match(r"^([a-zA-Z_]\w*)\s*=", trimmed)
        if match:
            var_name = match.group(1)
            if var_name in dir(builtins) and var_name not in ["_", "id", "type"]:
                issues.append({
                    "line": line_num,
                    "type": "lint",
                    "message": f"Shadows built-in name '{var_name}'",
                    "root_cause": f"Variable name overwrites a Python built-in",
                    "severity": "low",
                    "confidence": 0.9,
                    "source": ["heuristic"],
                    "fix": None,
                    "explanation": f"Using '{var_name}' as a variable hides the built-in function.",
                    "suggestion": "Rename the variable to something else."
                })
                
        # Mutable default argument: handled AST-based in
        # _mutable_default_issues (fix must include in-function init).

        # List append returns None
        if re.search(r"\w+\s*=\s*\w+\.append\(", trimmed):
            issues.append({
                "line": line_num,
                "type": "logical",
                "message": "Assigning list append to variable (returns None)",
                "root_cause": "append() modifies list in place and returns None",
                "severity": "medium",
                "confidence": 0.95,
                "source": ["heuristic"],
                "fix": None,
                "explanation": "Calling append returns None, which overwrites your list.",
                "suggestion": "Call append on its own line: list.append(item)."
            })

        # List index with float division
        if "/" in trimmed and "[" in trimmed and "]" in trimmed:
            # Check if division occurs inside bracket indices, e.g. items[len(items)/2]
            match = re.search(r"\[[^\]]*/[^\]]*\]", trimmed)
            if match and "//" not in match.group(0):
                issues.append({
                    "line": line_num,
                    "type": "runtime",
                    "message": "TypeError: list indices must be integers or slices (float division index)",
                    "root_cause": "Division '/' produces a float which cannot index a list",
                    "severity": "medium",
                    "confidence": 0.9,
                    "source": ["heuristic"],
                    "fix": None,
                    "explanation": "Using '/' division inside list brackets results in a float index.",
                    "suggestion": "Use integer floor division '//' instead."
                })

    # 2. AST-based heuristics
    try:
        tree = ast.parse(code)
        
        assigned_vars = {}
        used_vars = set()
        
        for node in ast.walk(tree):
            if (isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div)
                    and isinstance(node.right, ast.Name) and "if " not in lines[node.lineno - 1]):
                issues.append({
                    "line": node.lineno,
                    "type": "runtime",
                    "message": "Unsafe division",
                    "root_cause": "Potential zero divisor",
                    "severity": "medium",
                    "confidence": 0.6,
                    "source": ["heuristic"],
                    "fix": None,
                    "explanation": f"If '{node.right.id}' is zero, division raises ZeroDivisionError.",
                    "suggestion": f"Check whether '{node.right.id}' can be zero before dividing.",
                })
            if isinstance(node, ast.Name):
                if isinstance(node.ctx, ast.Store):
                    assigned_vars[node.id] = node.lineno
                elif isinstance(node.ctx, ast.Load):
                    used_vars.add(node.id)
                    
        # Unused variable
        for var, lineno in assigned_vars.items():
            if var not in used_vars and var != "_":
                issues.append({
                    "line": lineno,
                    "type": "lint",
                    "message": f"Unused variable '{var}'",
                    "root_cause": "Variable assigned but never used",
                    "severity": "low",
                    "confidence": 0.9,
                    "source": ["heuristic"],
                    "fix": None,
                    "explanation": f"The variable '{var}' is assigned a value but is never read.",
                    "suggestion": "Remove the variable if it's not needed."
                })
                
        # Missing return
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                has_return = any(isinstance(n, ast.Return) for n in ast.walk(node))
                if not has_return:
                    issues.append({
                        "line": node.lineno,
                        "type": "logical",
                        "message": f"Missing return in '{node.name}'",
                        "root_cause": "Missing return statement",
                        "severity": "medium",
                        "confidence": 0.7,
                        "source": ["heuristic"],
                        "fix": None,
                        "explanation": f"The function '{node.name}' has no return value.",
                        "suggestion": "Ensure the function returns a value if expected."
                    })
    except Exception:
        pass

    return issues


# ---------------------------------------------------------------------------
# LAYER 1 — Syntax detection (ast.parse)
# ---------------------------------------------------------------------------
_SYNTAX_FIX_KEYWORDS = frozenset(["if", "elif", "else", "for", "while", "def", "class", "with", "try", "except", "finally"])

def _find_and_fix_unclosed_brackets(lines: list, error_line: int) -> tuple | None:
    """
    Scan backward from error_line to find unbalanced opening brackets and return (line_num, repaired_content).
    """
    for i in range(min(error_line - 1, len(lines) - 1), -1, -1):
        line = lines[i]
        # Skip comment lines or empty lines
        if not line.strip() or line.strip().startswith("#"):
            continue
        for open_ch, close_ch in [("(", ")"), ("[", "]"), ("{", "}")]:
            diff = line.count(open_ch) - line.count(close_ch)
            if diff > 0:
                repaired = line.rstrip() + (close_ch * diff)
                return i + 1, repaired
    return None

def _syntax_fix(line_num: int, msg: str, line_content: str, lines: list | None = None) -> Dict | None:
    """Return a structured fix for the most common syntax errors, or None."""
    trimmed = line_content.strip()
    msg_lower = msg.lower()

    # 1. Missing colon on block headers
    if "expected ':'" in msg_lower or "was expecting ':'" in msg_lower or "expected block" in msg_lower:
        for kw in _SYNTAX_FIX_KEYWORDS:
            if trimmed.startswith(kw) and not trimmed.endswith(":"):
                return make_structured_fix(line_num, line_content.rstrip() + ":")

    # 2. Unterminated strings or mismatched quotes
    if "unterminated string" in msg_lower or "eol while scanning" in msg_lower or "invalid syntax" in msg_lower:
        repaired, _ = repair_unterminated_string(line_content)
        if repaired:
            return make_structured_fix(line_num, repaired)

    # 3. Unclosed parenthesis / bracket on the current line
    if "was never closed" in msg_lower or "unexpected eof" in msg_lower or "unmatched" in msg_lower or "invalid syntax" in msg_lower:
        for open_ch, close_ch in [("(", ")"), ("[", "]"), ("{", "}")]:
            diff = line_content.count(open_ch) - line_content.count(close_ch)
            if diff > 0:
                return make_structured_fix(line_num, line_content.rstrip() + (close_ch * diff))

    # 4. Indentation normalizer
    if "indent" in msg_lower or "block" in msg_lower or "indentationerror" in msg_lower:
        # Case A: Expected indented block
        if "expected an indented block" in msg_lower:
            if line_content:
                return make_structured_fix(line_num, "    " + line_content)
        # Case B: Unexpected indent
        if "unexpected indent" in msg_lower:
            if line_content:
                stripped = line_content.lstrip()
                prev_indent = ""
                if lines and line_num > 1:
                    prev_line = lines[line_num - 2]
                    prev_indent = prev_line[:len(prev_line) - len(prev_line.lstrip())]
                return make_structured_fix(line_num, prev_indent + stripped)

    return None


def detect_syntax_errors(code: str) -> List[Dict]:
    """
    LAYER 1 — Run ast.parse.  Returns a list with exactly one issue on the
    first SyntaxError found, or an empty list if the code is syntactically
    valid.  This is the *authoritative* syntax gate; it never silently fails.
    """
    try:
        ast.parse(code)
        return []
    except SyntaxError as e:
        line_num = e.lineno or 1
        msg      = e.msg or str(e)
        lines    = code.splitlines()
        line_content = lines[line_num - 1] if 0 < line_num <= len(lines) else ""

        fix = _syntax_fix(line_num, msg, line_content, lines)
        # If current line fix fails, check backward for unclosed brackets
        if not fix and ("was never closed" in msg or "unexpected eof" in msg.lower() or "unmatched" in msg or "invalid syntax" in msg):
            repaired_info = _find_and_fix_unclosed_brackets(lines, line_num)
            if repaired_info:
                fix_line_num, repaired_line = repaired_info
                fix = make_structured_fix(fix_line_num, repaired_line)

        explanation = f"Python cannot parse this line: {msg}"
        suggestion  = None
        if "expected ':'" in msg:
            suggestion = "Add ':' at the end of the statement to open the block."
        elif "unterminated string" in msg.lower():
            suggestion = "Close the string with a matching quote character."
        elif "was never closed" in msg or "unmatched" in msg:
            suggestion = "Balance the opening bracket/parenthesis with a matching closing one."
        elif "invalid syntax" in msg:
            suggestion = "Review the line for typos or missing characters."

        return [{
            "line"       : line_num,
            "type"       : "syntax",
            "message"    : msg,
            "root_cause" : "SyntaxError raised by Python AST parser",
            "severity"   : "high",
            "confidence" : 1.0,
            "source"     : ["ast"],
            "fix"        : fix,
            "explanation": explanation,
            "suggestion" : suggestion,
        }]


# ---------------------------------------------------------------------------
# LAYER 2 — Structural heuristics (regex, works without a valid AST)
# ---------------------------------------------------------------------------
_BLOCK_KW_RE  = re.compile(r'^(if|elif|else|for|while|def|class|with|try|except|finally)\b')
_CONTROL_RE   = re.compile(r'^(if|elif|for|while|with)\b')
_INVALID_OP   = re.compile(r'===|!==')

def detect_structural_issues(code: str) -> List[Dict]:
    """
    LAYER 2 — Line-by-line scanner for structural problems that:
     - Can be detected without a valid AST
     - May produce multiple hits across the file (unlike ast.parse which stops at 1)
    Covers: missing colons, unclosed brackets, invalid operators.
    """
    issues: List[Dict] = []
    lines = code.splitlines()

    # Running paren / bracket / brace depth tracker
    paren_depth = brace_depth = bracket_depth = 0
    open_char_line: dict[str, int] = {}

    for i, line in enumerate(lines):
        line_num = i + 1
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        # ── 1. Missing colon ──────────────────────────────────────────────────
        # A keyword line that ends without `:` (after ignoring trailing comments)
        no_comment = re.sub(r'#.*$', '', stripped).rstrip()
        if _BLOCK_KW_RE.match(no_comment) and not no_comment.endswith(":") and not no_comment.endswith(",") and not no_comment.endswith("\\"):
            # Make sure it's not a multi-line expression split across lines
            if _CONTROL_RE.match(no_comment) or no_comment.rstrip().endswith(")") or not no_comment.endswith("("):
                fix_line = line.rstrip() + ":"
                issues.append({
                    "line"       : line_num,
                    "type"       : "syntax",
                    "message"    : f"Missing ':' after '{stripped.split()[0]}' statement",
                    "root_cause" : "Block header missing colon",
                    "severity"   : "high",
                    "confidence" : 0.92,
                    "source"     : ["heuristic"],
                    "fix"        : make_structured_fix(line_num, fix_line),
                    "explanation": f"The '{stripped.split()[0]}' statement needs a ':' to open its body.",
                    "suggestion" : f"Add ':' at the end of line {line_num}.",
                })

        # ── 2. Invalid JS-style operators ─────────────────────────────────────
        if _INVALID_OP.search(no_comment):
            op  = "===" if "===" in no_comment else "!=="
            issues.append({
                "line"       : line_num,
                "type"       : "syntax",
                "message"    : f"Invalid operator '{op}' (JavaScript syntax)",
                "root_cause" : "JavaScript comparison operator used in Python",
                "severity"   : "high",
                "confidence" : 0.98,
                "source"     : ["heuristic"],
                "fix"        : make_structured_fix(line_num, line.replace("===", "==").replace("!==", "!=")),
                "explanation": f"'{op}' is a JavaScript operator. Python uses '{'==' if op == '===' else '!='}' instead.",
                "suggestion" : f"Replace '{op}' with '{'==' if op == '===' else '!='}'.",
            })

        # ── 4. Assignment vs Equality ─────────────────────────────────────────
        if stripped.startswith("if ") and "=" in no_comment and not any(op in no_comment for op in ["==", "!=", "<=", ">="]):
            match = re.search(r"if\s+([a-zA-Z_]\w*)\s*=\s*([^\s#]+)", no_comment)
            if match:
                var_name = match.group(1)
                val_val = match.group(2)
                # Remove trailing colon if present for replacing
                val_val_clean = val_val.rstrip(":")
                fix_line = line.replace(f"{var_name} = {val_val_clean}", f"{var_name} == {val_val_clean}").replace(f"{var_name}={val_val_clean}", f"{var_name} == {val_val_clean}")
                issues.append({
                    "line"       : line_num,
                    "type"       : "syntax",
                    "message"    : "Assignment vs Equality (single '=' in conditional)",
                    "root_cause" : "Single '=' used inside an if condition",
                    "severity"   : "high",
                    "confidence" : 0.95,
                    "source"     : ["heuristic"],
                    "fix"        : make_structured_fix(line_num, fix_line),
                    "explanation": f"You used a single '=' inside your 'if' statement on line {line_num}, which is an assignment. Python requires double '==' for comparing values.",
                    "suggestion" : f"Change '=' to '==' on line {line_num}.",
                })

        # ── 3. Unclosed brackets/parens tracked across lines ──────────────────
        for ch in line:
            if   ch == '(': paren_depth   += 1; open_char_line.setdefault('(', line_num)
            elif ch == ')': paren_depth   -= 1; open_char_line.pop('(', None)
            elif ch == '[': bracket_depth += 1; open_char_line.setdefault('[', line_num)
            elif ch == ']': bracket_depth -= 1; open_char_line.pop('[', None)
            elif ch == '{': brace_depth   += 1; open_char_line.setdefault('{', line_num)
            elif ch == '}': brace_depth   -= 1; open_char_line.pop('{', None)

    # After all lines: flag still-open brackets
    pair = {'(': ')', '[': ']', '{': '}'}
    for open_ch, depth in [('(', paren_depth), ('[', bracket_depth), ('{', brace_depth)]:
        if depth > 0:
            orig_line = open_char_line.get(open_ch, 1)
            line_content = lines[orig_line - 1]
            diff = line_content.count(open_ch) - line_content.count(pair[open_ch])
            fixed = line_content.rstrip() + pair[open_ch] * max(diff, 1)
            issues.append({
                "line"       : orig_line,
                "type"       : "syntax",
                "message"    : f"Unclosed '{open_ch}' (never matched by '{pair[open_ch]}')",
                "root_cause" : f"Opening '{open_ch}' has no matching closing '{pair[open_ch]}'",
                "severity"   : "high",
                "confidence" : 0.90,
                "source"     : ["heuristic"],
                "fix"        : make_structured_fix(orig_line, fixed),
                "explanation": f"The '{open_ch}' opened on line {orig_line} is never closed.",
                "suggestion" : f"Add a closing '{pair[open_ch]}' to match the opening bracket.",
            })

    return issues


# ---------------------------------------------------------------------------
# Main Analysis Entry Point — 3-layer pipeline
# ---------------------------------------------------------------------------
ALLOWED_MESSAGE_IDS = {"E0001", "E0401", "E0601", "E0602"}

def analyze_code(code: str) -> Dict[str, List[Dict[str, Any]]]:

    # ═══════════════════════════════════════════════════════════════════════════
    # LAYER 1 — Syntax gate (ast.parse)
    # ═══════════════════════════════════════════════════════════════════════════
    syntax_issues = detect_syntax_errors(code)

    # Regex can suggest extra repairs on broken code, but cannot overrule
    # a valid AST (inline suites and operator-like text in strings are legal).
    structural_issues = detect_structural_issues(code) if syntax_issues else []

    # Merge structural into syntax list, deduped by (line, type)
    seen_keys: set[tuple] = {(s["line"], s["type"]) for s in syntax_issues}
    for s in structural_issues:
        key = (s["line"], s["type"])
        if key not in seen_keys:
            syntax_issues.append(s)
            seen_keys.add(key)
        else:
            # Same line/type as the ast issue: keep the ast entry, but adopt
            # the structural fix/explanation when ast has none (e.g. `===`
            # reads as generic "invalid syntax" to ast, while the structural
            # scanner knows the exact repair).
            existing = next(i for i in syntax_issues if (i["line"], i["type"]) == key)
            if not existing.get("fix") and s.get("fix"):
                existing["fix"] = s["fix"]
                existing["message"] = s["message"]
                existing["explanation"] = s["explanation"]
                existing["suggestion"] = s["suggestion"]

    # If ANY syntax issue was found, skip pylint + heuristics + AI and return
    # immediately. A broken file can't be meaningfully linted.
    if syntax_issues:
        final = []
        for issue in syntax_issues:
            raw_msg   = issue.get("message", "")
            issue_key = f"{issue.get('type')}:{normalize(raw_msg)}"
            short_exp = make_short_explanation(
                issue.get("explanation", ""), issue.get("type", ""), raw_msg
            )
            fix = issue.get("fix")
            if fix:
                validated, repaired_sugg = validate_and_repair_fix(code, fix)
                fix = validated
                if repaired_sugg:
                    issue["suggestion"] = repaired_sugg

            err_item = {
                "issue_key"        : issue_key,
                "line"             : issue.get("line"),
                "error"            : raw_msg,
                "short_explanation": short_exp,
                "explanation"      : issue.get("explanation", ""),
                "fix"              : fix,
                "suggestion"       : filter_suggestion(issue.get("suggestion") or ""),
                "source"           : issue.get("source"),
                "type"             : issue.get("type"),
                "root_cause"       : issue.get("root_cause"),
                "severity"         : issue.get("severity"),
                "confidence"       : issue.get("confidence"),
            }


            final.append(err_item)
        return {"errors": final}

    # ═══════════════════════════════════════════════════════════════════════════
    # LAYER 2 — Heuristics (AST is valid, dig deeper)
    # ═══════════════════════════════════════════════════════════════════════════
    heuristic_issues = (
        detect_unterminated_strings(code)
        + detect_runtime_risks(code)
        + detect_logical_and_lint_issues(code)
    )

    # ═══════════════════════════════════════════════════════════════════════════
    # LAYER 3 — Pylint (lint only — runs AFTER syntax passes)
    # ═══════════════════════════════════════════════════════════════════════════
    static_issues: List[Dict] = []
    try:
        parsed = json.loads(run_pylint(code))
    except (ValueError, OSError, subprocess.TimeoutExpired):
        parsed = None

    if not isinstance(parsed, list) or not all(
        isinstance(err, dict) and isinstance(err.get("message-id"), str)
        and isinstance(err.get("message"), str) and isinstance(err.get("symbol"), str)
        and isinstance(err.get("line"), int)
        for err in parsed
    ):
        static_issues = detect_undefined_names(code)
        parsed = []

    for err in parsed:
        if err.get("message-id") not in ALLOWED_MESSAGE_IDS:
            continue
        sym = err.get("symbol", "").lower()
        static_issues.append({
            "line"     : err.get("line"),
            "type"     : "syntax" if "syntax" in sym else "lint",
            "message"  : err.get("message", ""),
            "root_cause": None,
            "severity" : "high" if "error" in sym else "medium",
            "confidence": 1.0,
            "source"   : ["static"],
            "raw_err"  : err,
        })


    # ═══════════════════════════════════════════════════════════════════════════
    # AI Enhancement (optional, non-blocking)
    # ═══════════════════════════════════════════════════════════════════════════
    ai_insight  = generate_llm_insights(code, static_issues=static_issues)
    ai_issues: List[Dict] = []
    if ai_insight:
        g_fix  = ai_insight.get("fix")
        g_exp  = ai_insight.get("explanation")
        g_sugg = ai_insight.get("suggestion")
        for issue in (ai_insight.get("issues") or []):
            if isinstance(issue, dict):
                ai_issues.append({
                    "line"       : issue.get("line"),
                    "type"       : issue.get("type", "logical"),
                    "message"    : issue.get("message", ""),
                    "root_cause" : issue.get("root_cause"),
                    "severity"   : issue.get("severity", "medium"),
                    "confidence" : issue.get("confidence", 0.9),
                    "source"     : ["ai"],
                    "fix"        : g_fix,
                    "explanation": g_exp,
                    "suggestion" : g_sugg,
                })

    # 5. Normalization and Deduplication
    merged_map = {}
    
    def get_key(issue):
        key = (issue.get("line"), issue.get("type"))
        if issue.get("raw_err", {}).get("message-id") in {"E0601", "E0602"}:
            return (*key, issue["message"])
        return key

    # PRIORITY 1: Static
    for s_issue in static_issues:
        key = get_key(s_issue)
        if not s_issue.get("explanation"):
            s_issue.update(get_fallback_insight(code, s_issue["raw_err"]))
        merged_map[key] = s_issue

    # PRIORITY 2: Heuristics
    for h_issue in heuristic_issues:
        key = get_key(h_issue)
        if key in merged_map:
            existing = merged_map[key]
            # A possible risk must not obscure a definite failure on the same line.
            if existing["severity"] == "high" and h_issue.get("severity") != "high":
                continue
            if "heuristic" not in existing["source"]:
                existing["source"].append("heuristic")
            # Heuristic explanations/fixes supersede generic fallback
            existing["fix"] = h_issue.get("fix") or existing.get("fix")
            existing["explanation"] = h_issue.get("explanation") or existing.get("explanation")
            existing["suggestion"] = h_issue.get("suggestion") or existing.get("suggestion")
            existing["message"] = h_issue.get("message") or existing.get("message")
        else:
            merged_map[key] = h_issue

    # PRIORITY 3: AI
    named_lines = {key[0] for key in merged_map if len(key) == 3}
    for ai_issue in ai_issues:
        key = get_key(ai_issue)
        # A generic AI lint item must not duplicate or replace named diagnostics.
        if merged_map.get(key, {}).get("severity") == "high":
            continue
        if ai_issue["type"] == "lint" and ai_issue["line"] in named_lines:
            continue
        if key in merged_map:
            existing = merged_map[key]
            if "ai" not in existing["source"]:
                existing["source"].append("ai")
            
            # AI enhances message and explanation
            if ai_issue.get("message"):
                existing["message"] = ai_issue.get("message")
            if ai_issue.get("explanation"):
                existing["explanation"] = ai_issue.get("explanation")
            
            # AI enhances but does NOT overwrite deterministic fixes
            if not existing.get("fix"):
                existing["fix"] = ai_issue.get("fix")
            
            # For suggestion: prefer heuristic, so only use AI if missing
            if not existing.get("suggestion"):
                existing["suggestion"] = ai_issue.get("suggestion")
        else:
            merged_map[key] = ai_issue


    # 6. Final Output Formatting (Maintaining Frontend Compatibility)
    errors_list = []
    for issue in merged_map.values():
        raw_msg = issue.get("message") or ""
        issue_key = f"{issue.get('type')}:{normalize(raw_msg)}"
        
        base_conf = issue.get("confidence")
        adjusted_conf = adjust_confidence(base_conf, issue_key) if base_conf is not None else None
        
        fix = issue.get("fix")
        filtered_suggestion = filter_suggestion(issue.get("suggestion"))
        
        if fix:
            validated_fix, repaired_sugg = validate_and_repair_fix(code, fix)
            if validated_fix:
                fix = validated_fix
                if repaired_sugg:
                    filtered_suggestion = repaired_sugg
            else:
                fix = None
        
        full_explanation = issue.get("explanation") or ""
        short_expl = make_short_explanation(full_explanation, issue.get("type", ""), raw_msg)

        err_item = {
            "issue_key": issue_key,
            "line": issue.get("line"),
            "error": raw_msg,  # Frontend expects "error"
            "short_explanation": short_expl,
            "explanation": full_explanation,      # detailed (kept for backward-compat)
            "fix": fix,
            "suggestion": filtered_suggestion,
            "source": issue.get("source"),
            "type": issue.get("type"),
            "root_cause": issue.get("root_cause"),
            "severity": issue.get("severity"),
            "confidence": adjusted_conf
        }


        errors_list.append(err_item)

    # No issues found is a valid result: return an empty list rather than
    # a placeholder "system" issue (the UI renders [] as "no blocking errors").
    final_response = {"errors": errors_list}

    return final_response

