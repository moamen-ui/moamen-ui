#!/usr/bin/env python3
"""Update the merged pull request line in README.md.

Counts merged pull requests by moamen-ui in repositories owned by others and
the distinct repositories, then rewrites only the line between the stats
markers. On any error, an incomplete result, or a number lower than the one
shown, README.md is left untouched and the exit code is non-zero.
"""
import datetime
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

AUTHOR = "moamen-ui"
EXCLUDE = ("safcsp", "pinsay-dev", "moamen-ui")
BASE_QUERY = "author:%s is:pr is:merged %s" % (
    AUTHOR,
    " ".join("-user:" + u for u in EXCLUDE),
)
FIRST_DAY = datetime.date(2008, 1, 1)
LIMIT = 1000
README = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "README.md")
START, END = "<!-- stats:start -->", "<!-- stats:end -->"
LINE_RE = re.compile(r"^\*\*(\d+) merged pull requests in (\d+) open source projects\*\*$")
GRAPHQL = """
query($q: String!, $after: String) {
  search(query: $q, type: ISSUE, first: 100, after: $after) {
    issueCount
    pageInfo { hasNextPage endCursor }
    nodes { ... on PullRequest { repository { nameWithOwner } } }
  }
}
"""


class StatsError(Exception):
    pass


def call(query, after):
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not token:
        raise StatsError("no GITHUB_TOKEN in the environment")
    url = os.environ.get("GITHUB_GRAPHQL_URL", "https://api.github.com/graphql")
    body = json.dumps({"query": GRAPHQL, "variables": {"q": query, "after": after}}).encode()
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
            "User-Agent": "profile-stats-updater",
        },
    )
    last = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.load(resp)
            break
        except urllib.error.HTTPError as e:
            last = "HTTP %d" % e.code
            if e.code < 500:
                raise StatsError(last)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            last = type(e).__name__
        if attempt < 2:
            time.sleep(2 * (attempt + 1))
    else:
        raise StatsError("request failed: " + str(last))
    if data.get("errors") or not data.get("data") or not data["data"].get("search"):
        raise StatsError("GraphQL error")
    return data["data"]["search"]


def search_all(query):
    """Return (issueCount, [repo names]) for one query, all pages."""
    repos, after, count = [], None, None
    while True:
        page = call(query, after)
        if count is None:
            count = page["issueCount"]
        for node in page["nodes"]:
            repo = (node or {}).get("repository") or {}
            if not repo.get("nameWithOwner"):
                raise StatsError("a result has no repository")
            repos.append(repo["nameWithOwner"])
        if not page["pageInfo"]["hasNextPage"]:
            break
        after = page["pageInfo"]["endCursor"]
        if not after:
            raise StatsError("missing page cursor")
    return count, repos


def search_range(first, last):
    """All repos of PRs merged between two dates (inclusive), splitting when over the limit."""
    count, repos = search_all("%s merged:%s..%s" % (BASE_QUERY, first, last))
    if count <= LIMIT:
        if len(repos) != count:
            raise StatsError("incomplete range %s..%s: %d of %d" % (first, last, len(repos), count))
        return count, repos
    if first == last:
        raise StatsError("more than %d pull requests merged on %s" % (LIMIT, first))
    mid = first + (last - first) // 2
    c1, r1 = search_range(first, mid)
    c2, r2 = search_range(mid + datetime.timedelta(days=1), last)
    return c1 + c2, r1 + r2


def collect():
    total, repos = search_all(BASE_QUERY)
    if total <= LIMIT:
        if len(repos) != total:
            raise StatsError("incomplete result: %d of %d" % (len(repos), total))
        return total, len(set(repos))
    today = datetime.datetime.now(datetime.timezone.utc).date() + datetime.timedelta(days=1)
    split_total, split_repos = search_range(FIRST_DAY, today)
    if split_total != total:
        raise StatsError("split result %d differs from total %d" % (split_total, total))
    return total, len(set(split_repos))


def main():
    with open(README, encoding="utf-8") as f:
        text = f.read()
    if text.count(START) != 1 or text.count(END) != 1:
        raise StatsError("stats markers not found exactly once")
    head, rest = text.split(START)
    middle, tail = rest.split(END)
    lines = middle.strip("\n").split("\n")
    if len(lines) != 1:
        raise StatsError("expected one line between the markers")
    shown = LINE_RE.match(lines[0])
    if not shown:
        raise StatsError("cannot read the numbers shown in README.md")
    old_prs, old_projects = int(shown.group(1)), int(shown.group(2))

    prs, projects = collect()
    if prs < old_prs or projects < old_projects:
        raise StatsError(
            "new numbers (%d, %d) are lower than shown (%d, %d)" % (prs, projects, old_prs, old_projects)
        )
    line = "**%d merged pull requests in %d open source projects**" % (prs, projects)
    if line == lines[0]:
        print("no change: " + line)
        return
    with open(README, "w", encoding="utf-8") as f:
        f.write(head + START + "\n" + line + "\n" + END + tail)
    print("updated: " + line)


if __name__ == "__main__":
    try:
        main()
    except (StatsError, OSError, KeyError, TypeError, ValueError) as e:
        print("error: %s: %s" % (type(e).__name__, e), file=sys.stderr)
        sys.exit(1)
