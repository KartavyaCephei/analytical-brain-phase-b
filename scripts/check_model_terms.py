"""List measure phrases (name, label, synonym) shared or nearly shared across views or units.

    uv run python scripts/check_model_terms.py MODEL.yaml|MODEL.json

One line per finding: kind  phrase  members  views  units. kind is `shared` (same phrase in 2 or
more measures) or `contained` (a phrase is contained, as whole words, in a phrase of another
measure). Only measures in different views or with different units are listed. Exit code 0.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from phase_b.flow.b4_ambiguity import contains, phrases, unit_of  # noqa: E402
from phase_b.index import policy  # noqa: E402


def findings(info) -> list[str]:
    ms = [m for m, k in info.kinds.items() if k == "measure" and info.member_views.get(m)]
    ph = {m: phrases(info, m) for m in ms}
    out: dict[tuple, set[str]] = {}
    for a in ms:
        for pa in ph[a]:
            for b in ms:
                if a == b:
                    continue
                for pb in ph[b]:
                    if pa == pb:
                        out.setdefault(("shared", pa), set()).update((a, b))
                    elif contains(pb, pa):
                        out.setdefault(("contained", pa), set()).update((a, b))
    lines = []
    for (kind, p), members in sorted(out.items(), key=lambda x: (x[0][0], x[0][1])):
        mem = sorted(members)
        views = sorted({v for m in mem for v in info.member_views[m]})
        units = sorted({unit_of(info, m) or "-" for m in mem})
        if len(views) < 2 and len(units) < 2:
            continue
        lines.append(f"{kind}\t{' '.join(p)}\t{','.join(mem)}\t{','.join(views)}\t{','.join(units)}")
    return lines


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1 or not Path(args[0]).is_file():
        print("usage: check_model_terms.py MODEL.yaml|MODEL.json", file=sys.stderr)
        return 2
    text = Path(args[0]).read_text(encoding="utf-8")
    doc = json.loads(text) if args[0].endswith(".json") else yaml.safe_load(text)
    for line in findings(policy.get_model(doc)):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
