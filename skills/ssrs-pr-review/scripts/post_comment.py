#!/usr/bin/env python3
"""Post the review as one pull request comment, and update that same comment on every later push.

    post_comment.py --repo OWNER/NAME --pr 12 --body review.md

The token comes from the GITHUB_TOKEN environment variable (or the one --token-env names) and the API
from GITHUB_API_URL, so it works on GitHub Enterprise Server too. The comment is found again by the
marker on its first line. Posting is best effort: a pull request from a fork gets a read-only token,
so a refused post prints a warning and exits 0, and the job summary still has the review.

Standard library only.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pr_review import MARKER  # noqa: E402

USER_AGENT = "ssrs-rdl-mapper-pr-review"


def _request(method: str, url: str, token: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28", "User-Agent": USER_AGENT,
        **({"Content-Type": "application/json"} if data else {})})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.status, json.loads(resp.read() or b"null")


def find_comment(api: str, repo: str, pr: int, token: str, request=_request) -> int | None:
    page = 1
    while True:
        _, items = request("GET", f"{api}/repos/{repo}/issues/{pr}/comments?per_page=100&page={page}", token)
        for c in items or []:
            if (c.get("body") or "").startswith(MARKER):
                return c["id"]
        if not items or len(items) < 100:
            return None
        page += 1


def upsert(api: str, repo: str, pr: int, body: str, token: str, request=_request) -> tuple[str, str | None]:
    """('updated' | 'created', html_url)."""
    cid = find_comment(api, repo, pr, token, request)
    if cid is not None:
        _, c = request("PATCH", f"{api}/repos/{repo}/issues/comments/{cid}", token, {"body": body})
        return "updated", (c or {}).get("html_url")
    _, c = request("POST", f"{api}/repos/{repo}/issues/{pr}/comments", token, {"body": body})
    return "created", (c or {}).get("html_url")


def main(argv=None, request=_request) -> int:
    ap = argparse.ArgumentParser(description="Create or update the SSRS review comment on a pull request.")
    ap.add_argument("--repo", required=True, help="OWNER/NAME")
    ap.add_argument("--pr", required=True, type=int, help="pull request number")
    ap.add_argument("--body", required=True, type=Path, help="review.md from pr_review.py")
    ap.add_argument("--token-env", default="GITHUB_TOKEN", help="environment variable that holds the token")
    args = ap.parse_args(argv)
    token = os.environ.get(args.token_env)
    if not token:
        print(f"::warning::{args.token_env} is not set, so the review was not posted as a comment")
        return 0
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
    body = args.body.read_text(encoding="utf-8")
    if not body.startswith(MARKER):
        body = MARKER + "\n" + body
    try:
        action, url = upsert(api, args.repo, args.pr, body, token, request)
    except urllib.error.HTTPError as exc:
        hint = (" Pull requests from forks get a read-only token; the review is in the job summary."
                if exc.code in (403, 404) else "")
        print(f"::warning::could not post the review comment (HTTP {exc.code}).{hint}")
        return 0
    except (urllib.error.URLError, TimeoutError) as exc:
        print(f"::warning::could not reach the GitHub API to post the review comment: {exc}")
        return 0
    print(f"review comment {action}" + (f": {url}" if url else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
