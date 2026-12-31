"""Read-only GitHub Releases integration for the OTA control plane."""
import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

_REPOSITORY_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")

_ALLOWED_REDIRECT_HOSTS = {
    "api.github.com",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
}


class _SafeGitHubRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        parsed = urlsplit(new_url)
        if parsed.scheme != "https" or parsed.hostname not in _ALLOWED_REDIRECT_HOSTS:
            raise GitHubIntegrationError("GitHub asset redirect destination is not trusted")
        redirected = super().redirect_request(request, fp, code, message, headers, new_url)
        if redirected is not None and urlsplit(request.full_url).hostname != parsed.hostname:
            redirected.remove_header("Authorization")
            redirected.unredirected_hdrs.pop("Authorization", None)
        return redirected


_SAFE_OPENER = build_opener(_SafeGitHubRedirectHandler)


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


def download_release_asset(asset_id: int, destination, max_bytes: int) -> tuple[str, int, str]:
    """Download a single Windows EXE asset from the configured repository with strict size bounds."""
    import hashlib
    from pathlib import Path
    from urllib.parse import unquote

    config = configuration()
    if not config["configured"]:
        raise GitHubIntegrationError("GitHub repository is not configured")
    if asset_id < 1:
        raise GitHubIntegrationError("Invalid GitHub release asset ID")
    url = f"https://api.github.com/repos/{config['repository']}/releases/assets/{asset_id}"
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "YAGODKA-OTA",
    }
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        with urlopen(Request(url, headers=headers), timeout=15) as response:
            metadata = json.loads(response.read(256 * 1024))
        if not isinstance(metadata, dict):
            raise GitHubIntegrationError("GitHub returned invalid asset metadata")
        filename = Path(unquote(str(metadata.get("name", ""))).replace("\\\\", "/")).name
        expected_size = metadata.get("size")
        if not filename.lower().endswith(".exe"):
            raise GitHubIntegrationError("Selected GitHub asset is not a Windows EXE file")
        if not isinstance(expected_size, int) or expected_size < 1:
            raise GitHubIntegrationError("GitHub asset has an invalid size")
        if expected_size > max_bytes:
            raise GitHubIntegrationError("GitHub Windows EXE exceeds the configured upload size limit")
        download_headers = dict(headers)
        download_headers["Accept"] = "application/octet-stream"
        digest = hashlib.sha256()
        size = 0
        with _SAFE_OPENER.open(Request(url, headers=download_headers), timeout=60) as response, open(destination, "wb") as output:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes or size > expected_size:
                    raise GitHubIntegrationError("Downloaded GitHub asset exceeded its declared size")
                digest.update(chunk)
                output.write(chunk)
        if size != expected_size:
            raise GitHubIntegrationError("Downloaded GitHub asset size does not match GitHub metadata")
        return filename, size, digest.hexdigest()
    except HTTPError as exc:
        if exc.code == 404:
            raise GitHubIntegrationError("GitHub release asset was not found") from exc
        if exc.code == 403:
            raise GitHubIntegrationError("GitHub API rate limit or repository access denied") from exc
        raise GitHubIntegrationError(f"GitHub asset API returned HTTP {exc.code}") from exc
    except (URLError, TimeoutError) as exc:
        raise GitHubIntegrationError("Could not download the GitHub release asset") from exc
    except (json.JSONDecodeError, UnicodeDecodeError, OSError) as exc:
        raise GitHubIntegrationError("GitHub release asset response could not be processed") from exc
