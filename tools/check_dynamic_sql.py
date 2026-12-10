#!/usr/bin/env python3
"""Скан на рискованный динамический SQL.

Правило: SQL, собранный f-строкой, безопасен только там, где подставляется
идентификатор (список колонок, имя таблицы) и значения идут через `:param`.
Опасно, когда подстановка стоит внутри кавычек — это склейка значения.

Риск = строка, где в f-строке с ключевым словом SQL стоит `{...}` внутри
кавычек. Разрешённые случаи — в ALLOW.

Коды: 0 — чисто, 1 — есть находки, 2 — ошибка сканера.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGETS = ("fsm_platform", "domains", "input", "output")
SQL_WORD = re.compile(r"\b(SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM)\b", re.I)
FSTRING = re.compile(r"""\bf["']""")
QUOTED_PLACEHOLDER = re.compile(r"""(['"])\s*\{[^}]+\}\s*\1""")
BARE_PLACEHOLDER = re.compile(r"\{[^}]+\}")

#: (файл, подстрока) — проверено руками, объяснение в комментарии.
ALLOW: tuple[tuple[str, str], ...] = (
    # списки колонок из фиксированного набора, значения через :param
    ("fsm_platform/core/transition_repository.py", "{cols}"),
)


def scan_line(line: str) -> bool:
    if not FSTRING.search(line) or not SQL_WORD.search(line):
        return False
    if not BARE_PLACEHOLDER.search(line):
        return False
    return bool(QUOTED_PLACEHOLDER.search(line))


def main() -> int:
    findings: list[str] = []
    for target in TARGETS:
        base = ROOT / target
        if not base.exists():
            continue
        for path in sorted(base.rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            try:
                text = path.read_text(encoding="utf-8")
            except OSError as exc:
                print(f"не читается {rel}: {exc}", file=sys.stderr)
                return 2
            for no, line in enumerate(text.splitlines(), 1):
                if not scan_line(line):
                    continue
                if any(a in line for a, _ in ALLOW if a == rel):
                    continue
                findings.append(f"{rel}:{no}: {line.strip()}")

    for item in findings:
        print(item)
    print(f"\nнаходок: {len(findings)}")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
