"""Opt-in global public metadata only. Repository text never becomes code."""

import json
import re
from datetime import UTC, datetime
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from ..parts.catalog import require
from . import release


def request(path):
    req = Request(
        "https://api.github.com/" + path,
        headers={
            "User-Agent": "cad-workshop-lab",
            "Accept": "application/vnd.github+json",
        },
    )
    with urlopen(req, timeout=24) as response:
        raw = response.read(1_000_001)
    require(len(raw) <= 1_000_000, "Oversize discovery response.")
    return json.loads(raw)


def repo_id(repo):
    require(
        isinstance(repo, str)
        and re.fullmatch(
            r"[A-Za-z0-9][\w.-]{0,60}/[A-Za-z0-9][\w.-]{0,99}", repo, re.ASCII
        ),
        "Use owner/repository.",
    )
    return repo.lower()


def scan(watch, topic, fetch=request):
    names = list(dict.fromkeys(repo_id(v) for v in [release.REPO, *watch]))
    require(
        len(names) <= 12 and re.fullmatch("[a-z][a-z0-9-]{0,34}", topic),
        "Use up to 12 watches and one public GitHub topic.",
    )
    result = {
        "schema": 1,
        "checked": datetime.now(UTC).isoformat(),
        "topic": topic,
        "releases": {},
        "discoveries": [],
        "errors": [],
    }
    for name in names:
        try:
            entry = fetch(f"repos/{name}/releases/latest")
            tag = entry["tag_name"]
            require(
                isinstance(tag, str) and tag.isprintable() and 0 < len(tag) <= 120,
                "Invalid release tag.",
            )
            result["releases"][name] = {
                "tag": tag,
                "published": entry["published_at"],
                "digests": {
                    asset["name"]: asset.get("digest")
                    for asset in entry["assets"][:100]
                },
            }
        except (OSError, ValueError, KeyError, TypeError) as error:
            reason = (
                str(error.code)
                if isinstance(error, HTTPError)
                else type(error).__name__
            )
            result["errors"].append(name + " release unavailable (" + reason + ")")
    try:
        query = urlencode(
            {
                "q": f"topic:{topic} archived:false fork:false",
                "sort": "updated",
                "per_page": 10,
            }
        )
        for repo in fetch("search/repositories?" + query)["items"][:10]:
            key = repo_id(repo["full_name"])
            if key not in names:
                result["discoveries"].append(
                    {
                        "repository": key,
                        "updated": repo["pushed_at"],
                        "license": (repo.get("license") or {}).get("spdx_id"),
                    }
                )
    except (OSError, ValueError, KeyError, TypeError) as error:
        result["errors"].append(
            "Topic search unavailable (" + type(error).__name__ + ")"
        )
    return result


def diff(current, previous=None):
    prior = {} if previous is None else previous["releases"]
    items = []
    for key, e in current["releases"].items():
        name = repo_id(key)
        changes = []
        if name in prior and e["tag"] != prior[name]["tag"]:
            changes.append("New release")
        elif name in prior and prior[name]["digests"] != e["digests"]:
            changes.append("Asset list or digest changed")
        if name == release.REPO:
            if e["tag"] != "v" + release.VERSION:
                changes.append("Different from Workshop pin")
            elif e["digests"].get(release.PACKAGE) != "sha256:" + release.DIGEST:
                changes.append("Pinned binary missing or changed")
        items.append({"repository": name, "tag": e["tag"], "review": changes})
    return items
