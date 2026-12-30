"""Safe mustache-style ``{{variable}}`` template extraction, validation, and rendering.

Deliberately avoids ``eval``, ``format_map`` attribute access, or Jinja2 execution
so templates cannot execute arbitrary code (prevents SSTI vulnerabilities).
"""

from __future__ import annotations

import re
from typing import Any

from app.utils.exceptions import ValidationAppError

# Matches strictly simple identifier placeholders such as {{customer_name}}.
_PLACEHOLDER_PATTERN = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")
# Detects suspicious double-brace expressions (e.g., {{a.b}}, {{a()}}, {{1+1}}).
_ANY_BRACE_EXPR_PATTERN = re.compile(r"\{\{(.*?)\}\}", re.DOTALL)
# Rejects executable template constructs such as {% ... %}.
_BLOCK_TAG_PATTERN = re.compile(r"\{%.*?%\}", re.DOTALL)


def validate_template_syntax(text: str, *, field_name: str = "body") -> list[str]:
    """Validate that ``text`` only contains safe ``{{identifier}}`` placeholders.

    Returns the ordered, deduplicated list of variable names discovered.
    """
    if _BLOCK_TAG_PATTERN.search(text):
        raise ValidationAppError(
            f"Unsafe template syntax detected in '{field_name}'. "
            "Control blocks ({% ... %}) are not allowed."
        )

    for match in _ANY_BRACE_EXPR_PATTERN.finditer(text):
        expr = match.group(1).strip()
        if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", expr):
            raise ValidationAppError(
                f"Invalid template placeholder '{{{{{expr}}}}}' in '{field_name}'. "
                "Only simple variable names like {{customer_name}} are permitted."
            )

    seen: set[str] = set()
    ordered: list[str] = []
    for var_name in _PLACEHOLDER_PATTERN.findall(text):
        if var_name not in seen:
            seen.add(var_name)
            ordered.append(var_name)
    return ordered


def extract_template_variables(*, subject: str | None = None, body: str) -> list[str]:
    """Extract and validate all placeholder variables from subject and body."""
    ordered: list[str] = []
    if subject:
        for name in validate_template_syntax(subject, field_name="subject"):
            if name not in ordered:
                ordered.append(name)
    for name in validate_template_syntax(body, field_name="body"):
        if name not in ordered:
            ordered.append(name)
    return ordered


def render_template_text(text: str, variables: dict[str, Any]) -> str:
    """Safely substitute ``{{var}}`` placeholders using ``variables``.

    Raises ``ValidationAppError`` if any required placeholder is missing or None.
    """
    required = validate_template_syntax(text, field_name="template")
    missing = [name for name in required if name not in variables or variables[name] is None]
    if missing:
        raise ValidationAppError(
            f"Missing required template variable(s): {', '.join(missing)}.",
            details=[{"field": name, "message": "Required template variable is missing."} for name in missing],
        )

    def _replace(match: re.Match[str]) -> str:
        name = match.group(1)
        return str(variables[name])

    return _PLACEHOLDER_PATTERN.sub(_replace, text)
