"""enginelib.gh — thin wrappers around the gh CLI for issue queries.

Public API (taxonomy lock):
  gh_advisor_issues(advisor, repo) -> list[str]
  gh_global_p0(repo) -> list[str]

Each row: "#<number> | <title> | <space-joined label names>" (R-F2 format).
"""

import json
import os
import subprocess

from enginelib.advisors import advisor_label


def _gh_env() -> dict[str, str] | None:
    """Env for the gh call, or None to inherit.

    plugin.json declares `userConfig.GH_TOKEN` (sensitive) and commands/init.md promised the
    platform would expose it to engine subprocesses — but the platform exposes it as
    CLAUDE_PLUGIN_OPTION_GH_TOKEN, and gh honours only GH_TOKEN/GITHUB_TOKEN. Nothing bridged the
    two, so the declared setting did nothing and every call silently used whatever ambient
    `gh auth` session happened to exist. With no plugin token configured we inherit, so plain
    `gh auth login` keeps working.

    Precedence caveat: an already-set GH_TOKEN *or* GITHUB_TOKEN suppresses the bridge. Those
    two are not equally deliberate — GITHUB_TOKEN is injected automatically by GitHub Actions
    and commonly exported by devcontainers and direnv. In any of those environments a user who
    fills in the plugin's GH_TOKEN setting has it silently ignored in favour of the ambient one,
    which is the same "declared setting does nothing" shape this function exists to fix.
    """
    token = os.environ.get("CLAUDE_PLUGIN_OPTION_GH_TOKEN", "").strip()
    if not token or os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN"):
        return None
    return {**os.environ, "GH_TOKEN": token}


def _run_gh(args: list[str]) -> str:
    """Thin seam: call gh with *args, return stdout. Raises RuntimeError on failure."""
    result = subprocess.run(["gh", *args], capture_output=True, text=True, env=_gh_env())
    if result.returncode != 0:
        raise RuntimeError(result.stderr)
    return result.stdout


def _parse_rows(json_str: str) -> list[str]:
    issues = json.loads(json_str)
    rows = []
    for issue in issues:
        number = issue["number"]
        title = issue["title"]
        labels = " ".join(label["name"] for label in issue["labels"])
        rows.append(f"#{number} | {title} | {labels}")
    return rows


def gh_advisor_issues(advisor: str, repo: str) -> list[str]:
    """Open issues labeled advisor:<advisor> in repo. Returns formatted rows."""
    args = [
        "issue", "list",
        "-R", repo,
        "--label", advisor_label(advisor),
        "--state", "open",
        "--json", "number,title,labels",
    ]
    return _parse_rows(_run_gh(args))


# #204 — the snapshot cap. Was 50, which is below a real advisor queue: the authoring
# instance measured 74 open issues for one advisor against a snapshot of exactly 50, and
# nothing anywhere said 24 were missing. The number is still finite, so gh_fetch records
# whether it was reached and queue.py discloses it — a cap you can see is a cap; a cap you
# cannot see is a wrong answer.
SEARCH_LIMIT = 200


def search_issues(advisor: str, repos: list[str]) -> str:
    return search_open_by_label(advisor_label(advisor), repos)


def search_open_by_label(label: str, repos: list[str]) -> str:
    # Fail-closed on privacy: scope by explicit --repo slugs, NEVER account-wide
    # (--owner). An empty repo list is a caller bug — refuse rather than leak
    # every repo the account owns into this instance's memory tree (#50).
    if not repos:
        raise ValueError("search_open_by_label requires at least one repo scope (privacy)")
    return _search([label], "open", repos)


def _search(labels: list[str], state: str, repos: list[str]) -> str:
    # TRIPWIRE — sole `gh search issues` call site (lifecycle gh snapshot).
    repo_args = [arg for repo in repos for arg in ("--repo", repo)]
    label_args = [arg for label in labels for arg in ("--label", label)]
    try:
        return _run_gh([
            "search", "issues",
            *repo_args,
            *label_args,
            "--state", state,
            # updatedAt is gh's own field name and the one queue.py's issue-age enrichment
            # (spec 084 #8) renders from. It was never requested, so the suffix has never
            # appeared in a real briefing (#204).
            "--json", "number,title,labels,state,repository,updatedAt",
            "--limit", str(SEARCH_LIMIT),
        ])
    except RuntimeError:
        return _list_over_rest(labels, state, repos)


# One JSON object per line, so the output reads the same however many pages there were.
# The REST issues endpoint also returns pull requests; `gh search issues` does not.
_REST_ROW = (
    ".[] | select(.pull_request | not)"
    " | {number, title, state, labels: [.labels[] | {name}], updatedAt: .updated_at}"
)


def _list_over_rest(labels: list[str], state: str, repos: list[str]) -> str:
    """The rows of `_search`, read repo by repo over REST.

    Claude Code cloud sessions refuse `gh search` (403, GraphQL is closed) and serve
    `repos/<attached repo>/...` only. Raises RuntimeError when any repo cannot be read: a
    partial list would look complete.
    """
    rows = []
    for repo in repos:
        out = _run_gh([
            "api", f"repos/{repo}/issues", "--method", "GET", "--paginate",
            "-f", f"labels={','.join(labels)}",
            "-f", f"state={state}",
            "-f", "per_page=100",
            "--jq", _REST_ROW,
        ])
        repository = {"name": repo.split("/")[-1], "nameWithOwner": repo}
        rows += [{**json.loads(line), "repository": repository} for line in out.splitlines() if line]
    return json.dumps(rows[:SEARCH_LIMIT])


def search_closed_by_labels(advisor: str, repos: list[str], sticky_labels: list[str]) -> str:
    """Closed issues labelled advisor:<id> AND a sticky label, as one JSON array.

    One `gh search issues --state closed` per sticky label (AND within a call, OR
    across labels), results de-duped by issue number. Keeps closed "sticky" issues
    (e.g. grants) visible in briefings without pulling every closed issue (#7).
    Empty `sticky_labels` → "[]" (no gh call). Scope by explicit --repo, never
    account-wide (#50 privacy — same fail-closed contract as search_issues).
    """
    if not repos:
        raise ValueError("search_closed_by_labels requires at least one repo scope (privacy)")
    seen: dict[int, dict] = {}
    for sticky in sticky_labels:
        for issue in json.loads(_search([advisor_label(advisor), sticky], "closed", repos)):
            seen[issue["number"]] = issue
    return json.dumps(list(seen.values()))


def gh_global_p0(repo: str) -> list[str]:
    """Open p0 issues in repo. Returns formatted rows."""
    args = [
        "issue", "list",
        "-R", repo,
        "--label", "p0",
        "--state", "open",
        "--json", "number,title,labels",
    ]
    return _parse_rows(_run_gh(args))


def list_labels(repo: str) -> list[str]:
    """Every label name defined on *repo*.

    `--limit` is explicit because gh's default page is 30 and a truncated label set
    would make `audit advisor-labels` report live advisors as label-less — a false
    CRIT dressed as a measurement.
    """
    raw = _run_gh(["label", "list", "-R", repo, "--json", "name", "--limit", str(SEARCH_LIMIT)])
    return [row["name"] for row in json.loads(raw)]


def create_label(repo: str, name: str) -> None:
    """Create label *name* on *repo*. Raises RuntimeError if gh refuses (including 'already exists')."""
    owner = name.split(":", 1)[-1]
    _run_gh(["label", "create", name, "-R", repo, "--description", f"Issues owned by {owner}"])


def open_issue_label_counts(repo: str) -> tuple[dict[str, int], bool]:
    """(label → open-issue count, page-cap-reached) for *repo*, counted client-side.

    Client-side on purpose: for ~60s after a `gh label edit`, `gh issue list --label X`
    under-reports as GitHub's search index catches up — measured returning 0, then 30,
    then the true 34 for the same label. Listing once and counting locally asks the
    index one question instead of one per label.

    The bool is the page cap, returned rather than swallowed: a count that silently
    stops at the limit is a wrong answer, while a count known to be a floor is a fact.
    """
    raw = _run_gh([
        "issue", "list", "-R", repo, "--state", "open",
        "--json", "labels", "--limit", str(SEARCH_LIMIT),
    ])
    issues = json.loads(raw)
    counts: dict[str, int] = {}
    for issue in issues:
        for label in issue["labels"]:
            counts[label["name"]] = counts.get(label["name"], 0) + 1
    return counts, len(issues) >= SEARCH_LIMIT


def has_any_issues(repo: str) -> bool:
    """Return True if *repo* has ever had at least one GitHub issue (open or closed)."""
    raw = _run_gh([
        "issue", "list", "-R", repo, "--state", "all", "--limit", "1", "--json", "number",
    ])
    return bool(json.loads(raw))


def closed_issue_and_pr_numbers(repo: str) -> set[int]:
    """Return the union of closed issue numbers and merged PR numbers on *repo*."""
    issues_raw = _run_gh([
        "issue", "list", "-R", repo, "--state", "closed", "--limit", "1000", "--json", "number",
    ])
    prs_raw = _run_gh([
        "pr", "list", "-R", repo, "--state", "merged", "--limit", "1000", "--json", "number",
    ])
    nums = {int(row["number"]) for row in json.loads(issues_raw) if "number" in row}
    nums |= {int(row["number"]) for row in json.loads(prs_raw) if "number" in row}
    return nums


def create_issue(title: str, body: str, labels: list[str]) -> None:
    """Create a GitHub issue via the gh CLI (routes through _run_gh seam)."""
    _run_gh([
        "issue", "create",
        "--title", title,
        "--body", body,
        *(x for label in labels for x in ("--label", label)),
    ])
