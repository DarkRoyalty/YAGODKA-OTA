"""Read-only GitHub Releases integration for the OTA control plane."""
import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

_REPOSITORY_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")


class GitHubIntegrationError(RuntimeError):
    pass


def configuration() -> dict:
    repository = os.getenv("GITHUB_REPOSITORY", "").strip()
    token = os.getenv("GITHUB_TOKEN", "").strip()
    valid_repository = bool(_REPOSITORY_RE.fullmatch(repository))
    return {
        "configured": valid_repository,
        "authenticated": bool(token),
        "repository": repository if valid_repository else None,
        "source": "GitHub Releases",
    }


def list_releases(limit: int = 20) -> list[dict]:
    config = configuration()
    if not config["configured"]:
        raise GitHubIntegrationError("Set GITHUB_REPOSITORY to owner/repository in the backend environment")
    repository = config["repository"]
    url = f"https://api.github.com/repos/{repository}/releases?per_page={limit}"
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "YAGODKA-OTA",
    }
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(url, headers=headers, method="GET")
    try:
        with urlopen(request, timeout=12) as response:
            payload = json.loads(response.read(4 * 1024 * 1024 + 1))
    except HTTPError as exc:
        if exc.code == 404:
            raise GitHubIntegrationError("Repository or Releases endpoint was not found") from exc
        if exc.code == 403:
            raise GitHubIntegrationError("GitHub API rate limit or repository access denied") from exc
        raise GitHubIntegrationError(f"GitHub API returned HTTP {exc.code}") from exc
    except (URLError, TimeoutError) as exc:
        raise GitHubIntegrationError("Could not reach GitHub API") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise GitHubIntegrationError("GitHub API returned an invalid response") from exc
    if not isinstance(payload, list):
        raise GitHubIntegrationError("GitHub API returned an unexpected release list")
    releases = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        assets = []
        for asset in item.get("assets", []):
            if not isinstance(asset, dict):
                continue
            assets.append({
                "id": asset.get("id"),
                "name": str(asset.get("name", ""))[:255],
                "size_bytes": asset.get("size"),
                "content_type": str(asset.get("content_type", ""))[:100],
                "download_count": asset.get("download_count"),
                "browser_download_url": asset.get("browser_download_url"),
                "created_at": asset.get("created_at"),
            })
        releases.append({
            "id": item.get("id"),
            "tag_name": str(item.get("tag_name", ""))[:128],
            "name": str(item.get("name") or item.get("tag_name") or "")[:255],
            "draft": bool(item.get("draft")),
            "prerelease": bool(item.get("prerelease")),
            "published_at": item.get("published_at"),
            "html_url": item.get("html_url"),
            "body": str(item.get("body") or "")[:4000],
            "assets": assets,
        })
    return releases
