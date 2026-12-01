#!/usr/bin/env python3
"""Pull one platform of an OCI/Docker image from a registry without a Docker daemon,
and flatten its layers into a single tar (whiteouts applied), ready for
`mkfs.erofs --tar=f`.

  oci-pull.py redroid/redroid:16.0.0_64only-latest --arch arm64 --out build/redroid16
  oci-pull.py redroid/redroid@sha256:<digest> --out ...   (one manifest, pinned)

writes <out>/layers/*.tar.gz, <out>/config.json and <out>/rootfs.tar.
Ownership, modes and xattrs (security.capability) are kept as PAX headers,
so no root privileges are needed on the Mac.
"""
import argparse, hashlib, json, os, sys, tarfile, urllib.error, urllib.parse, urllib.request

REG = "https://registry-1.docker.io"
ACCEPT = ", ".join([
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
])


class _NoAuthElsewhere(urllib.request.HTTPRedirectHandler):
    """Docker Hub redirects blob downloads to a CDN or S3 with a signed URL:
    the registry's bearer token must not follow (S3 answers 400 to both)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlsplit(newurl).netloc != urllib.parse.urlsplit(req.full_url).netloc:
            new.remove_header("Authorization")
        return new


urllib.request.install_opener(urllib.request.build_opener(_NoAuthElsewhere))


def _open(req):
    """urlopen, waiting out rate limits (429) and server hiccups (5xx)."""
    for attempt in range(8):
        try:
            return urllib.request.urlopen(req, timeout=60)
        except urllib.error.HTTPError as e:
            if e.code != 429 and e.code < 500 or attempt == 7:
                raise
            wait = int(e.headers.get("Retry-After") or 0) or min(300, 15 * 2 ** attempt)
            print(f"  HTTP {e.code}: waiting {wait} s", flush=True)
            import time
            time.sleep(wait)


def token(repo):
    url = f"https://auth.docker.io/token?service=registry.docker.io&scope=repository:{repo}:pull"
    return json.load(_open(url))["token"]


def get(url, tok, accept=ACCEPT):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {tok}", "Accept": accept})
    return _open(req)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def fetch_blob(repo, digest, tok_fn, dst, size=0):
    """Download a blob with resume (HTTP Range) and retries; verify its digest."""
    if os.path.exists(dst) and sha256_file(dst) == digest:
        print(f"  have {os.path.basename(dst)}")
        return
    part = dst + ".part"
    for attempt in range(200):
        have = os.path.getsize(part) if os.path.exists(part) else 0
        if size and have >= size:
            break
        try:
            req = urllib.request.Request(f"{REG}/v2/{repo}/blobs/{digest}", headers={
                "Authorization": f"Bearer {tok_fn()}", "Accept": "*/*", "Range": f"bytes={have}-"})
            r = urllib.request.urlopen(req, timeout=60)
            if have and r.status != 206:
                have = 0  # server ignored the range: start over
            with open(part, "ab" if have else "wb") as f:
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
                    have += len(chunk)
                    if sys.stdout.isatty():
                        print(f"\r  {os.path.basename(dst)} {have >> 20}/{size >> 20} MiB", end="", flush=True)
                    elif have % (128 << 20) < len(chunk):  # a log: a line now and then
                        print(f"  {os.path.basename(dst)} {have >> 20}/{size >> 20} MiB", flush=True)
            if not size or have >= size:
                break
        except Exception as e:  # noqa: BLE001 - network errors of every kind: retry
            print(f"\n  retry {attempt + 1} at {have >> 20} MiB: {e}", flush=True)
            import time
            time.sleep(min(30, 2 + attempt))
    print()
    got = sha256_file(part)
    if got != digest:
        os.unlink(part)
        sys.exit(f"digest mismatch for {digest} (got {got}); partial file removed, run again")
    os.rename(part, dst)


def flatten(layers, out_tar):
    """Apply layers in order (later wins, .wh. whiteouts delete) and write one tar."""
    entries = {}  # path -> (layer index, TarInfo)

    for li, path in enumerate(layers):
        with tarfile.open(path, "r:*") as t:
            for m in t:
                name = m.name.lstrip("./").rstrip("/")
                if not name:
                    continue
                base = os.path.basename(name)
                parent = os.path.dirname(name)
                if base == ".wh..wh..opq":
                    pre = parent + "/"
                    for k in [k for k in entries if k.startswith(pre) and entries[k][0] < li]:
                        del entries[k]
                    continue
                if base.startswith(".wh."):
                    victim = os.path.join(parent, base[4:])
                    entries.pop(victim, None)
                    pre = victim + "/"
                    for k in [k for k in entries if k.startswith(pre)]:
                        del entries[k]
                    continue


                entries[name] = (li, m)
    print(f"  {len(entries)} entries after whiteouts")
    keep = {(li, m.offset) for li, m in entries.values()}
    with tarfile.open(out_tar + ".part", "w", format=tarfile.PAX_FORMAT) as out:
        for li, path in enumerate(layers):
            with tarfile.open(path, "r:*") as t:
                for m in t:
                    if (li, m.offset) not in keep:
                        continue
                    m.name = m.name.lstrip("./").rstrip("/")
                    if m.islnk():
                        m.linkname = m.linkname.lstrip("./")
                    out.addfile(m, t.extractfile(m) if m.isreg() else None)
    os.rename(out_tar + ".part", out_tar)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("--arch", default="arm64")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    ref = a.image
    if "@" in ref:  # repo@sha256:... pins one manifest (an index or one platform's)
        repo, tag = ref.split("@", 1)
    else:
        repo, tag = (ref.rsplit(":", 1) + ["latest"])[:2] if ":" in ref else (ref, "latest")
    if "/" not in repo:
        repo = "library/" + repo
    os.makedirs(os.path.join(a.out, "layers"), exist_ok=True)
    tok = token(repo)
    idx = json.load(get(f"{REG}/v2/{repo}/manifests/{tag}", tok))
    if "manifests" in idx:
        m = [x for x in idx["manifests"] if x.get("platform", {}).get("architecture") == a.arch
             and x.get("platform", {}).get("os", "linux") == "linux"]
        if not m:
            sys.exit(f"no {a.arch} manifest: {[x.get('platform') for x in idx['manifests']]}")
        man = json.load(get(f"{REG}/v2/{repo}/manifests/{m[0]['digest']}", tok))
        print(f"{repo}:{tag} {a.arch} -> {m[0]['digest']}")
    else:
        man = idx
    json.dump(man, open(os.path.join(a.out, "manifest.json"), "w"), indent=2)
    cfg_path = os.path.join(a.out, "config.json")
    tok_fn = lambda: token(repo)  # tokens are short-lived: a fresh one per request
    fetch_blob(repo, man["config"]["digest"], tok_fn, cfg_path, man["config"].get("size", 0))
    layers = []
    for i, l in enumerate(man["layers"]):
        dst = os.path.join(a.out, "layers", f"{i:02d}-{l['digest'][7:19]}.tar.gz")
        print(f"layer {i}: {l['size'] >> 20} MiB")
        fetch_blob(repo, l["digest"], tok_fn, dst, l["size"])
        layers.append(dst)
    print("flattening")
    flatten(layers, os.path.join(a.out, "rootfs.tar"))
    print("done:", os.path.join(a.out, "rootfs.tar"))


if __name__ == "__main__":
    main()
