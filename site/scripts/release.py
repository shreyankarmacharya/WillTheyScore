"""Inspect a deployed release. IndexNow requires a separate, explicit operator action."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from export_data import build_data, inputs, publication_state, pub
from verify import Page, material_hash

ORIGIN = "https://will-they-score.vercel.app/"
CHECKPOINTS = Path(__file__).resolve().parents[1] / ".release"


def get(url):
    with urlopen(Request(url, headers={"Cache-Control": "no-cache"}), timeout=15) as response:
        if response.status != 200 or response.geturl() != url or "noindex" in response.headers.get("X-Robots-Tag", "").lower():
            raise ValueError(f"Unexpected response for {url}")
        return response.read().decode()


def check(manifest, state, now):
    if manifest["origin"] != ORIGIN or not manifest["pages"].get(ORIGIN):
        raise ValueError("Unexpected production manifest")
    if manifest["state"] != state or (manifest["expires"] and now >= manifest["expires"]):
        raise ValueError("Stale deployment or expired forecast")
    for url in manifest["pages"]:
        if not url.startswith(ORIGIN) or not url.endswith("/") or "?" in url or "#" in url:
            raise ValueError("Unrecognized canonical")


def inspect(state, full):
    manifest = json.loads(get(ORIGIN + "publication.json"))
    check(manifest, state, pub.utc())
    urls = manifest["pages"] if full else [ORIGIN]
    for url in urls:
        html = get(url)
        page = Page(html)
        if (page.canonicals != [url] or "noindex" in page.meta.get("robots", "")
                or material_hash(html) != manifest["pages"][url]):
            raise ValueError(f"Unverified page {url}")
    if full and json.loads(get(ORIGIN + "publication.json")) != manifest:
        raise ValueError("Deployment changed during checks")
    return manifest


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    temporary.replace(path)


def notify(manifest, path):
    checkpoint = json.loads(path.read_text())
    previous = checkpoint["pages"]
    current = manifest["pages"]
    changes = sorted(url for url in current.keys() | previous.keys() if current.get(url) != previous.get(url))
    if not changes:
        print("No changed pages")
        return
    if time.time() - checkpoint.get("sent", 0) < 300:
        raise ValueError("Coalescing changes. Run again after five minutes.")
    key = os.environ["INDEXNOW_KEY"]
    if not re.fullmatch("[a-zA-Z0-9-]{8,128}", key) or get(ORIGIN + key + ".txt").strip() != key:
        raise ValueError("IndexNow key is not live")
    for url in changes:
        if not url.startswith(ORIGIN):
            raise ValueError("Cross-host URL")
        if url not in current:
            try:
                get(url)
            except HTTPError as err:
                if err.code not in (404, 410) or err.geturl() != url:
                    raise
            else:
                raise ValueError(f"Removal unconfirmed for {url}")
    body = json.dumps({"host": urlsplit(ORIGIN).hostname, "key": key, "urlList": changes}).encode()
    request = Request("https://api.indexnow.org/indexnow", data=body,
                      headers={"Content-Type": "application/json; charset=utf-8"})
    if json.loads(get(ORIGIN + "publication.json")) != manifest:
        raise ValueError("Release changed before submission")
    save(path, {**checkpoint, "sent": time.time()})
    with urlopen(request, timeout=20) as response:
        if response.status not in (200, 202):
            raise ValueError(f"IndexNow returned {response.status}")
        print("IndexNow", response.status, "accepted" if response.status == 200 else "pending", changes)
        save(path, {"pages": current, "sent": time.time(), "response": response.status})


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["watch", "verify", "baseline", "notify"])
    parser.add_argument("--attempts", type=int, default=1)
    args = parser.parse_args()
    state = publication_state(build_data(*inputs(), pub.utc()))
    for retry in range(args.attempts):
        try:
            manifest = inspect(state, args.action != "watch")
            break
        except (ValueError, URLError, TimeoutError) as err:
            print(err)
            if retry == args.attempts - 1:
                raise
            time.sleep(min(10 * 2 ** retry, 40))
    now = pub.utc()
    evidence = {"verifiedAt": now, "revision": manifest["revision"], "state": state,
                "issuedAt": manifest["issuedAt"], "verifiedAfterCutoff": now >= manifest["issueCutoff"],
                "workflowRun": os.environ.get("GITHUB_RUN_ID"), "event": os.environ.get("GITHUB_EVENT_NAME")}
    print(json.dumps(evidence))
    save(CHECKPOINTS / "verified.json", evidence)
    checkpoint = CHECKPOINTS / "indexnow.json"
    if args.action == "baseline":
        if checkpoint.exists():
            raise ValueError("IndexNow is already initialized")
        save(checkpoint, {"pages": manifest["pages"]})
    elif args.action == "notify":
        notify(manifest, checkpoint)


if __name__ == "__main__":
    main()
