"""Parse qoj.ac contest standings straight from the inlined `standings=` array.

row = [score, penalty, [name, rating, type, username, colour, ?, null], rank, rating]
type 2 = starred (unofficial); every other type is official.
"""

from __future__ import annotations

import json
import os
import re
import sys

sys.path.insert(0, "/opt/qojportal")
os.environ.setdefault("HOME", "/home/accuber")
import qojapi as Q  # noqa: E402

STARRED = 2


def _array(page: str) -> list:
    start = page.index("[", page.index("standings="))
    depth = 0
    for i in range(start, len(page)):
        depth += (page[i] == "[") - (page[i] == "]")
        if depth == 0:
            return json.loads(page[start:i + 1])
    raise ValueError("unterminated standings array")


def rows(cid: int, official_only: bool = False) -> list[dict]:
    s = Q.session()
    if official_only:
        # the page checkbox writes this cookie; the server then drops starred rows
        s.cookies.set("show_unofficial_mode", "", domain="qoj.ac", path="/contest")
    page = Q.get(s, f"https://qoj.ac/contest/{cid}/standings").text
    out = []
    for r in _array(page):
        out.append({
            "name": r[2][0],
            "type": r[2][2],
            "rank": r[3],
            "score": r[0],
            "penalty": int(r[1]),
            "starred": r[2][2] == STARRED,
        })
    return out


def boards(cid: int) -> tuple[list[dict], list[dict]]:
    """(full board, official-only board)."""
    return rows(cid, False), rows(cid, True)


if __name__ == "__main__":
    cid = int(sys.argv[1]) if len(sys.argv) > 1 else 1821
    full, off = boards(cid)
    starred = [r for r in full if r["starred"]]
    print(f"full={len(full)} official_view={len(off)} starred={len(starred)}")
    print("union check:", len(off) + len(starred) == len(full))
    print("first official:", off[0]["rank"], off[0]["name"])
    print("first starred :", starred[0]["rank"], starred[0]["name"])
