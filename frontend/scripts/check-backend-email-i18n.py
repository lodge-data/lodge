"""Reject Lodge-authored email copy passed directly to outbound senders."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

EMAIL_SENDERS = frozenset(
    {
        "send_gmail_email",
        "send_personal_email",
        "send_resend_email",
        "send_smtp_email",
        "send_tenant_email",
        "send_tenant_smtp_email",
        "send_user_or_tenant_email",
    }
)
COPY_ARGUMENTS = frozenset({"html", "subject", "text"})
IGNORED_PARTS = frozenset({"migrations", "scripts", "tests"})


def call_name(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def main() -> None:
    backend_root = Path(sys.argv[1]).resolve()
    findings: list[str] = []
    for file_path in backend_root.rglob("*.py"):
        relative = file_path.relative_to(backend_root)
        if IGNORED_PARTS.intersection(relative.parts):
            continue
        tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or call_name(node) not in EMAIL_SENDERS:
                continue
            for keyword in node.keywords:
                if (
                    keyword.arg in COPY_ARGUMENTS
                    and isinstance(keyword.value, ast.Constant)
                    and isinstance(keyword.value.value, str)
                    and keyword.value.value.strip()
                ):
                    findings.append(
                        f"{relative}:{keyword.value.lineno}: literal {keyword.arg} "
                        f"passed to {call_name(node)}"
                    )
    if findings:
        print("Lodge-authored outbound email copy must use email_copy(locale):", file=sys.stderr)
        for finding in findings:
            print(f"- {finding}", file=sys.stderr)
        raise SystemExit(1)
    print("All outbound system-email copy uses the localized email catalog.")


if __name__ == "__main__":
    main()
