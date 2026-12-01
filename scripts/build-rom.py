#!/usr/bin/env python3
"""Builds one entry of roms.json into OUT:

  build-rom.py ID OUT

  kind redroid     OUT/<id>-system.erofs: the redroid Docker image (arm64,
                   pinned by digest), its layers flattened and made an erofs
                   image as it is (owners, modes and file capabilities kept)
  kind cuttlefish  OUT/<id>-cuttlefish.zip: AOSP's Cuttlefish build from
                   ci.android.com (the Android Build API), unchanged

and OUT/<asset>.sha256 and OUT/notes.md (the release's text). Needs python3,
and mkfs.erofs (erofs-utils 1.7 or later) for redroid images.
"""
import hashlib, json, os, subprocess, sys, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
API = "https://androidbuild-pa.googleapis.com/v4"
# The key Google's Cuttlefish tool (cvd) uses for public AOSP builds (google/android-cuttlefish).
KEY = os.environ.get("ANDROID_BUILD_API_KEY", "AIzaSyBIelMvbjtNkpa5O96eqbm_IuSUA5WsO14")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def build_api(path):
    req = urllib.request.Request(f"{API}/{path}", headers={"X-goog-api-key": KEY})
    return json.load(urllib.request.urlopen(req, timeout=60))


def fetch(url, dst, md5=None):
    for attempt in range(5):
        try:
            h = hashlib.md5()
            with urllib.request.urlopen(url, timeout=120) as r, open(dst, "wb") as f:
                done = 0
                while chunk := r.read(1 << 22):
                    f.write(chunk)
                    h.update(chunk)
                    done += len(chunk)
                    if done % (256 << 20) < len(chunk):
                        print(f"  {done >> 20} MiB", flush=True)
            if md5 and h.hexdigest() != md5:
                raise ValueError(f"md5 {h.hexdigest()} != {md5}")
            return
        except Exception as e:  # noqa: BLE001 - retry any network failure
            print(f"  retry {attempt + 1}: {e}", flush=True)
    sys.exit(f"could not download {dst}")


def redroid(rom, out):
    work = os.path.join(out, "work")
    subprocess.check_call([sys.executable, "-I", os.path.join(HERE, "oci-pull.py"), rom["image"], "--arch", "arm64",
                           "--out", work])
    asset = os.path.join(out, f"{rom['id']}-system.erofs")
    subprocess.check_call(["mkfs.erofs", "--quiet", "-b4096", "-zlz4hc", "-T0", "--tar=f", asset,
                           os.path.join(work, "rootfs.tar")])
    subprocess.check_call(["rm", "-rf", work])
    how = (f"`{rom['image']}` (redroid/redroid:{rom['tag']}, arm64) pulled from Docker Hub, its layers flattened "
           "and written as an erofs image (lz4hc, 4 KiB blocks) unchanged: `mkfs.erofs -b4096 -zlz4hc -T0 --tar=f`.")
    return asset, how


def cuttlefish(rom, out):
    name, build, target = rom["artifact"], rom["build"], rom["target"]
    meta = build_api(f"builds/{build}/{target}/attempts/latest/artifacts?pageSize=1&nameRegexp="
                     + urllib.parse.quote("^" + name.replace(".", "\\.") + "$"))["artifacts"][0]
    url = build_api(f"builds/{build}/{target}/attempts/latest/artifacts/{name}/url")["signedUrl"]
    asset = os.path.join(out, f"{rom['id']}-cuttlefish.zip")
    print(f"downloading {name} ({int(meta['size']) >> 20} MiB)", flush=True)
    fetch(url, asset, meta.get("md5"))
    how = (f"`{name}` of AOSP build {build} ({rom['branch']}, {target}, {rom['release']}) from ci.android.com, "
           "unchanged (MD5 checked against the Android Build API).")
    return asset, how


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    rid, out = sys.argv[1], sys.argv[2]
    roms = {r["id"]: r for r in json.load(open(os.path.join(HERE, "..", "roms.json")))["roms"]}
    if rid not in roms:
        sys.exit(f"no {rid} in roms.json")
    rom = roms[rid]
    os.makedirs(out, exist_ok=True)
    asset, how = (redroid if rom["kind"] == "redroid" else cuttlefish)(rom, out)
    digest, size = sha256(asset), os.path.getsize(asset)
    base = os.path.basename(asset)
    open(asset + ".sha256", "w").write(f"{digest}  {base}\n")
    open(os.path.join(out, "notes.md"), "w").write(
        f"Android {rom['android']} (API {rom['api']}) for [Silidroid](https://github.com/WindySha/Silidroid).\n\n"
        f"- `{base}`: {size:,} bytes, SHA-256 `{digest}`\n- {how}\n\n"
        "Silidroid's `sdroid` downloads it by itself (`sdroid create NAME --android "
        f"{rom['android']}`). The software in it keeps the licenses of its sources (AOSP, redroid).\n")
    print(f"built {base}: {size} bytes, sha256 {digest}")


if __name__ == "__main__":
    main()
