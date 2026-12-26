"""engine.live.suggest — what an advisor may hang first (Spec 126, section 6).

Nothing here is hung by itself. `ROLE_IDEAS` is keyed by the end of an advisor id.
"""
from __future__ import annotations

STARTER: tuple[str, ...] = ("hot", "queue", "context", "unfinished")

ROLE_IDEAS: dict[str, list[tuple[str, str]]] = {
    "cto": [
        ("CI", "latest runs on the main branch"),
        ("Failing checks", "audits and tests that fail now"),
        ("Pull requests", "open ones and their age"),
        ("Issues by age", "how long the open ones have waited"),
        ("Release", "what is merged and not yet released"),
        ("Bundle size", "the entry chunk against its budget"),
        ("Main flow probe", "the last synthetic check of the main user flow"),
    ],
    "coo": [
        ("Feedback funnel", "items by status"),
        ("Unclosed sessions", "sessions that ended without a close"),
        ("Lead time", "time from start to merge"),
    ],
    "ceo": [
        ("Specs by status", "what is proposed, in progress and done"),
        ("Kill dates", "days left to each one"),
        ("Deadlines", "grants and other dated commitments"),
        ("Roadmap", "how far each stage has got"),
    ],
    "cxo": [("Silent sources", "data stickers that are stale or failing, across boards")],
    "chro": [
        ("Briefing sizes", "the size of each advisor's briefing"),
        ("Roster drift", "hired advisors against the files that describe them"),
    ],
    "cro": [
        ("Traffic and clicks", "never one series across a break in how it is counted"),
        ("Revenue", "what was earned in the current period"),
        ("Next readings", "dates of the planned measurements"),
    ],
    "cdpo": [("Third parties", "domains the build talks to, and changes to that list")],
    "ciso": [
        ("Dependency alerts", "open ones by severity"),
        ("Last audit", "days since the last security audit"),
    ],
    "cmo": [
        ("Downloads", "package downloads per week"),
        ("Stars", "repository stars"),
        ("Publishing plan", "what goes out next and when"),
    ],
}
