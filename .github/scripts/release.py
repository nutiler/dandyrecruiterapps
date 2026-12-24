"""Prepare, verify, or publish the reviewed DandyRecruiter Apps downloads."""

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen
from zipfile import ZIP_STORED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[2]
REPOSITORY = "nutiler/dandyrecruiterapps"
VERSION = "1.2.0"
TAG = f"v{VERSION}"
MANIFEST = "release-manifest.json"
HELPER = "DandyRecruiterHelper.ahk"
ARCHIVE = f"DandyRecruiter-Apps-{VERSION}.zip"
PREVIEW_ARCHIVE = "DandyRecruiter-Guild-Tools-Preview.zip"
HELPER_FILES = (
    HELPER,
    "Guild Sync.pyw",
    "guild_credentials.py",
    "guild_relay_app.py",
    "guild_relay_checkpoint.py",
    "guild_relay_history.py",
    "guild_relay_reconcile.py",
    "guild_relay_spool.py",
    "guild_relay_worker.py",
    "guild_tools.py",
    "send_history.py",
)
BOT_FILES = (
    "activity_text.py",
    "bot.py",
    "config.example.json",
    "discord_reader.py",
    "game_activity.py",
    "guild_sync.py",
    "member_controls.py",
    "README.md",
)
# Historical standalone addon sources remain reviewable but are not installed.
# Recruiter 1.6.4 supplies the game-side journal and foreground panel.
LEGACY_ADDON_FILES = (
    "DandyGuildRelay/DandyGuildRelay.lua",
    "DandyGuildRelay/DandyGuildRelay.toc",
    "DandyGuildRelay/modules/interface/LiveRelay.lua",
    "DandyGuildRelay/modules/shared/ChatMessages.lua",
)
PACKAGE_PATHS = {
    "README.md": "SETUP.md",
    "LICENSE": "LICENSE",
    **{name: f"DandyRecruiterHelper/{name}" for name in HELPER_FILES},
    **{f"guild-activity-bot/{name}": f"DandyRecruiterHelper/guild-activity-bot/{name}" for name in BOT_FILES},
}
PUBLIC_SOURCES = set(PACKAGE_PATHS) | set(LEGACY_ADDON_FILES) | {
    ".github/scripts/release.py",
    ".github/workflows/release.yml",
    ".gitignore",
    "test_guild_credentials.py",
    "test_guild_tools.py",
    "test_relay_protocol.py",
    "test_worker_integration.py",
    "test_release.py",
    "guild-activity-bot/.gitignore",
    "guild-activity-bot/test_bot.py",
    "guild-activity-bot/test_discord_reader.py",
    "guild-activity-bot/test_game_activity.py",
    "guild-activity-bot/test_guild_sync.py",
    "guild-activity-bot/test_member_controls.py",
}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha256(content):
    return hashlib.sha256(content).hexdigest()


def read_source(name):
    path = ROOT / name
    for entry in (path, *path.parents):
        if entry == ROOT:
            break
        require(not entry.is_symlink() and entry.resolve() == entry, f"Linked source: {name}")
    require(path.is_file(), f"Missing source: {name}")
    # All approved inputs are text. Undo checkout line-ending conversion
    # before hashing, including for the manifest. The original Windows helper
    # was distributed with CRLF and must keep its reviewed byte identity.
    content = path.read_bytes().replace(b"\r\n", b"\n")
    return content.replace(b"\n", b"\r\n") if name == HELPER else content


def build_release():
    require(re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.[0-9]", VERSION), "Stable version required")
    sources = {name: read_source(name) for name in sorted(PUBLIC_SOURCES)}
    helper_header = sources[HELPER].decode("utf-8-sig").splitlines()[:8]
    require(any(line.startswith(f"; DandyRecruiterAHK {VERSION} -") for line in helper_header), "Helper version mismatch")
    require(f'helperBuild := "stable-{VERSION} '.encode() in sources[HELPER], "Helper tray build mismatch")
    require(sources[HELPER].startswith(b"\xef\xbb\xbf"), "The Windows helper requires its UTF-8 signature")

    zipped = io.BytesIO()
    with ZipFile(zipped, mode="w") as archive:
        for source, destination in sorted(PACKAGE_PATHS.items(), key=lambda pair: pair[1]):
            entry = ZipInfo(destination, date_time=(1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            entry.compress_type = ZIP_STORED
            archive.writestr(entry, sources[source])

    assets = {HELPER: sources[HELPER], ARCHIVE: zipped.getvalue()}
    manifest = {
        "version": VERSION,
        "sources": {name: sha256(content) for name, content in sources.items()},
        "assets": {name: sha256(content) for name, content in assets.items()},
    }
    return sources, assets, manifest


def write_stage(directory, assets, manifest=None):
    directory.mkdir(parents=True, exist_ok=False)
    for name, payload in assets.items():
        (directory / name).write_bytes(payload)
    if manifest is not None:
        (directory / MANIFEST).write_bytes((json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8"))


class RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, request, file, code, message, headers, url):
        return None


def api(path, method="GET", payload=None, binary=False):
    host = "https://uploads.github.com" if binary else "https://api.github.com"
    request = Request(
        f"{host}/repos/{REPOSITORY}{path}",
        method=method,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {os.environ['GH_TOKEN']}",
            "User-Agent": "DandyRecruiterApps-release",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    if payload is not None:
        request.data = payload if binary else json.dumps(payload).encode("utf-8")
        request.add_header("Content-Type", "application/octet-stream" if binary else "application/json")
    with build_opener(RejectRedirects).open(request, timeout=30) as response:
        return json.load(response)


def verify_remote_source(commit, files):
    repository = api("")
    require(repository["full_name"].lower() == REPOSITORY and repository["private"] is False, "Unexpected repository")
    main = api("/git/ref/heads/main")["object"]
    require(main["type"] == "commit" and main["sha"] == commit, "Dispatch commit no longer matches main")
    tree = api(f"/git/trees/{commit}?recursive=1")
    require(not tree["truncated"], "Incomplete source tree")

    blobs = {}
    for item in tree["tree"]:
        if item["type"] == "tree" and item["mode"] == "040000":
            continue
        require(item["type"] == "blob" and item["mode"] == "100644", f"Unexpected source entry: {item['path']}")
        blobs[item["path"]] = item
    require(blobs.keys() == files.keys(), "Unexpected source files in the public commit")

    for name, payload in files.items():
        blob = blobs[name]
        header = f"blob {len(payload)}\0".encode("ascii")
        require(blob["sha"] == hashlib.sha1(header + payload).hexdigest(), f"Source differs from commit: {name}")


def refuse_overwrite():
    releases = api("/releases?per_page=100")
    require(len(releases) < 100, "Release history requires a complete audit before publication")
    require(all(release["tag_name"] != TAG for release in releases), "Release or draft already exists. Inspect it before retrying.")
    try:
        api(f"/git/ref/tags/{TAG}")
    except HTTPError as problem:
        if problem.code != 404:
            raise
    else:
        raise RuntimeError("Tag already exists. Existing tags are preserved.")


def verify_asset(asset, name, payload):
    require(asset["name"] == name and asset["size"] == len(payload), f"Asset identity mismatch: {name}")
    require(asset["state"] == "uploaded" and asset.get("digest") == f"sha256:{sha256(payload)}", f"Asset hash mismatch: {name}")


def verify_release_assets(release_id, assets, uploaded):
    items = api(f"/releases/{release_id}/assets")
    require(len(items) == len(assets) and {asset["name"] for asset in items} == assets.keys(), "Unexpected release assets")
    for item in items:
        name = item["name"]
        require(item["id"] == uploaded[name], f"Asset ID mismatch: {name}")
        verify_asset(item, name, assets[name])
    return items


def verify_public_download(url, payload):
    request = Request(url, headers={"User-Agent": "DandyRecruiterApps-release-verification"})
    for delay in (0, 2, 5, 10, 20):
        time.sleep(delay)
        try:
            with urlopen(request, timeout=30) as response:
                if response.read(len(payload) + 1) == payload:
                    return
        except HTTPError as problem:
            if problem.code not in {404, 500, 502, 503, 504}:
                raise
    raise RuntimeError(f"Public download differs from reviewed bytes or is unavailable: {url}")


def publish(assets, sources, manifest_bytes):
    require(TAG != "v1.1.4", "Version 1.1.4 is already released. Build the local preview instead.")
    commit = os.environ["GITHUB_SHA"]
    require(os.environ.get("GITHUB_REPOSITORY", "").lower() == REPOSITORY, "Unexpected workflow repository")
    require(os.environ.get("GITHUB_REF") == "refs/heads/main", "Publication requires main")
    require(os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch", "Publication requires manual dispatch")
    require(re.fullmatch(r"[0-9a-f]{40}", commit), "Invalid dispatch commit")
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    require(head == commit, "Checkout differs from dispatch commit")
    verify_remote_source(commit, {**sources, MANIFEST: manifest_bytes})
    refuse_overwrite()

    repository_url = f"https://github.com/{REPOSITORY}"
    notes = "\n".join([
        f"- **{HELPER}** is the standalone Windows recruiting helper for AutoHotkey v2.",
        f"- **{ARCHIVE}** includes that same helper, the Windows relay and Discord sync app, the activity bot and setup instructions.",
        "",
        "Pair with [DandyRecruiter 1.6.4 for WoW Forever](https://www.curseforge.com/wow/addons/dandyrecruiter/files/10569372). Disable separate Guild Relay addons and use Guild Discord Relay in the Inviter.",
        "",
        "Existing step keys are preserved. Review invites, announcements and Purge notices before the separate submit step. Guild Purge checks the named native confirmation.",
        "",
        "The relay can compare the retained WoW journal with Discord before going live. Only the webhook posts. The optional read-only bot supports catch-up, member links and local XP. Back up your private folder and relay data before upgrading.",
        "",
        f"[Setup and controls]({repository_url}/blob/{commit}/README.md)",
        "",
        *(f"- SHA-256 for **{name}** is `{sha256(payload)}`." for name, payload in assets.items()),
    ])
    release = api("/releases", "POST", {
        "tag_name": TAG,
        "target_commitish": commit,
        "name": f"DandyRecruiter Apps {VERSION}",
        "body": notes,
        "draft": True,
        "prerelease": False,
        "generate_release_notes": False,
    })
    release_id = release["id"]
    require(release["tag_name"] == TAG and release["draft"] is True, "Draft release identity mismatch")
    uploaded = {}
    for name, payload in assets.items():
        asset = api(f"/releases/{release_id}/assets?name={quote(name)}", "POST", payload, binary=True)
        verify_asset(asset, name, payload)
        uploaded[name] = asset["id"]

    verify_release_assets(release_id, assets, uploaded)
    published = api(f"/releases/{release_id}", "PATCH", {
        "draft": False, "prerelease": False, "make_latest": "true",
    })
    reference = api(f"/git/ref/tags/{TAG}")["object"]
    require(reference["type"] == "commit" and reference["sha"] == commit, "Release tag mismatch")
    for record in (published, api("/releases/latest")):
        require(record["id"] == release_id and record["tag_name"] == TAG, "Stable latest release identity mismatch")
        require(record["draft"] is False and record["prerelease"] is False, "Stable publication failed")

    downloads = {}
    for item in verify_release_assets(release_id, assets, uploaded):
        name = item["name"]
        download = f"{repository_url}/releases/download/{TAG}/{name}"
        latest = f"{repository_url}/releases/latest/download/{name}"
        require(item["browser_download_url"] == download, f"Unexpected download URL: {name}")
        verify_public_download(download, assets[name])
        verify_public_download(latest, assets[name])
        downloads[name] = download

    summary = f"Published stable [{TAG}]({repository_url}/releases/tag/{TAG}) and verified versioned and latest downloads.\n\n"
    summary += "\n".join(f"- [{name}]({downloads[name]}) SHA-256 `{sha256(payload)}`" for name, payload in assets.items()) + "\n"
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as output:
        output.write(summary)
    print(summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "build", "preview", "publish"))
    parser.add_argument("--output-dir", required=True, type=Path)
    options = parser.parse_args()
    sources, assets, manifest = build_release()
    if options.command == "prepare":
        write_stage(options.output_dir, assets, manifest)
        return

    manifest_bytes = read_source(MANIFEST)
    require(json.loads(manifest_bytes) == manifest, "Sources or assets differ from the reviewed release manifest")
    if options.command == "preview":
        write_stage(options.output_dir, {PREVIEW_ARCHIVE: assets[ARCHIVE]})
        return
    write_stage(options.output_dir, assets)
    if options.command == "publish":
        publish(assets, sources, manifest_bytes)


if __name__ == "__main__":
    main()
