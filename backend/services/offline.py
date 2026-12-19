"""Conservative name checks for snippets when Pylint is unavailable."""

import ast
import builtins
import symtable

_IMPLICIT = set(dir(builtins)) | {
    "__file__",
    "__cached__",
    "__builtins__",
    "__class__",
    "__annotations__",
    "__module__",
    "__qualname__",
}


def _unresolved_names(root: symtable.SymbolTable) -> set[str]:
    """Prefer missing a warning to blaming a name bound in another scope."""
    referenced = set()
    bound = _IMPLICIT.copy()
    pending = [root]
    while pending:
        scope = pending.pop()
        pending.extend(scope.get_children())
        for symbol in scope.get_symbols():
            if symbol.is_local() or symbol.is_imported() or symbol.is_assigned():
                bound.add(symbol.get_name())
            elif symbol.is_global() and symbol.is_referenced():
                referenced.add(symbol.get_name())
    return referenced - bound


def _issue(line: int, name: str) -> dict:
    message = f"Undefined variable '{name}'"
    return {
        "line": line,
        "message": message,
        "type": "lint",
        "source": ["static"],
        "severity": "medium",
        "confidence": 0.95,
        "root_cause": None,
        "explanation": f"Python needs a value for '{name}', but this snippet never defines it.",
        "suggestion": f"Check the spelling of '{name}', or define or import it before using it.",
        "fix": None,
        "raw_err": {
            "line": line,
            "message": message,
            "symbol": "undefined-variable",
            "message-id": "E0602",
        },
    }


def detect_undefined_names(code: str) -> list[dict]:
    """Report unbound reads without running the snippet or guessing a fix."""
    try:
        tree = ast.parse(code)
        table = symtable.symtable(code, "<snippet>", "exec")
    except (SyntaxError, ValueError, RecursionError, OverflowError):
        return []

    unresolved = _unresolved_names(table)
    if not unresolved:
        return []

    reads = set()
    annotations: set[tuple[int, str]] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.alias) and node.name == "*":
            return []
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if node.id in {"exec", "globals", "locals", "vars"}:
                return []
            if node.id in unresolved:
                reads.add((node.lineno, node.id))
        # Forward references in annotations need not be available at runtime.
        annotation = getattr(node, "annotation", None) or getattr(node, "returns", None)
        if annotation:
            annotations.update(
                (part.lineno, part.id)
                for part in ast.walk(annotation)
                if isinstance(part, ast.Name)
            )
    return [_issue(line, name) for line, name in sorted(reads - annotations)]
