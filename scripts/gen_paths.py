"""Генератор путей по графу: покрытие вместо ручных сценариев.

Обходит граф от начальных состояний до терминальных и выдаёт пути парами
(состояние, действие). Каждый путь — один тест-кейс; путь, где guard запрещает
переход, идёт в отдельный список негативов.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Dict, List

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stand import graph  # noqa: E402

MAX_PATHS = 200


def walk(state: str, path: List[dict], out: List[List[dict]], depth: int = 0) -> None:
    if len(out) >= MAX_PATHS or depth > 12:
        return
    if state in graph.TERMINAL:
        out.append(list(path))
        return
    moves = [t for t in graph.TRANSITIONS if t.from_state == state]
    if not moves:
        out.append(list(path) + [{"state": state, "action": None, "note": "тупик"}])
        return
    for tr in moves:
        path.append({"state": state, "action": tr.action, "to": tr.to_state, "guard": tr.guard})
        walk(tr.to_state, path, out, depth + 1)
        path.pop()


def main() -> None:
    out: List[List[dict]] = []
    walk(graph.S.CREATED, [], out)

    # Негативы: каждое действие из каждого состояния, где перехода нет.
    negatives: List[Dict[str, str]] = []
    states = [v for k, v in vars(graph.S).items() if not k.startswith("_")]
    for state in states:
        for action in sorted({t.action for t in graph.TRANSITIONS}):
            if graph.find(action, state) is None:
                negatives.append({"state": state, "action": action, "expect": "FAILED: no transition"})

    result = {
        "start": graph.S.CREATED,
        "terminal": sorted(graph.TERMINAL),
        "paths": [{"steps": p} for p in out],
        "negative": negatives,
    }
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs", "generated_paths.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
    print(f"путей: {len(out)} (шагов всего: {sum(len(p) for p in out)}), негативов: {len(negatives)}")
    print(f"-> {os.path.normpath(path)}")


if __name__ == "__main__":
    main()
