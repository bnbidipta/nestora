"""
The slow, free fallback for photoreal pictures: designs whose user asked for a photo while the fast GPU service was
off or busy (metadata.render: status "queued", fallback true, guide = the browser's street-view snapshot).
  1. find those houses in the AWS store; download each snapshot; write the prompt (backend photo.prompt_for)
  2. new version of the private dataset nestora-renders, run the kernel nestora-render, wait, download
  3. upload each photo to the renders bucket (photo.upload)
  4. mark the house done, only if its render key is unchanged (the user may have edited it meanwhile)

AWS through the environment (GitHub OIDC, or a profile); the Kaggle token from ~/.kaggle/access_token.
Never prints secrets. Run from the repo root:  python scripts/render_batch.py [--limit 10]
ponytail: runs daily from .github/workflows/photos.yml (or by hand); read-modify-write of the twin JSON, last writer wins
for the render field only (HouseTwinRepository.update retries on a conflict).
"""
import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
import time

import httpx

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
DATA = os.path.join(ROOT, "data", "kaggle", "nestora-renders")
KERNEL = os.path.join(ROOT, "backend", "ml", "kaggle", "render")
OUT = os.path.join(ROOT, "data", "kaggle", "render-out")


def env():
    """Secrets from the environment (GitHub Actions) or, on a laptop, backend/.env and ~/.kaggle/access_token."""
    dotenv = os.path.join(ROOT, "backend", ".env")
    if os.path.exists(dotenv):
        for line in open(dotenv, encoding="utf-8"):
            if "=" in line and not line.startswith("#"):
                k, v = line.strip().split("=", 1)
                os.environ.setdefault(k, v.strip().strip('"'))
    tok = os.path.expanduser("~/.kaggle/access_token")
    if "KAGGLE_API_TOKEN" not in os.environ and os.path.exists(tok):
        os.environ["KAGGLE_API_TOKEN"] = open(tok).read().strip()
    for k, v in {"NESTORA_TABLE": "nestora-houses", "NESTORA_BODIES": "nestora-bodies-321321189253",
                 "RENDERS_BUCKET": "nestora-renders-321321189253",
                 "RENDERS_URL": "https://gkhjbbhswheqkay7h4sxlqiv3m0rejze.lambda-url.ap-south-1.on.aws/renders",
                 "AWS_DEFAULT_REGION": "ap-south-1"}.items():
        os.environ.setdefault(k, v)


def fetch(url: str) -> bytes:
    return httpx.get(url, timeout=60, follow_redirects=True).raise_for_status().content  # renders answer with a signed link


def set_render(hid: str, rkey: str, render: dict) -> bool:
    """Sets metadata.render if the design is still the one queued (same render key)."""
    from backend.app.services.repository import HouseTwinRepository

    def fn(t):
        if (t.metadata.get("render") or {}).get("key") != rkey:
            return False
        t.metadata["render"] = render
    return HouseTwinRepository.update(hid, fn) is not None


def kaggle(*args, cwd=None):
    r = subprocess.run([sys.executable, "-c", "from kaggle.cli import main; import sys; sys.argv=['kaggle']+sys.argv[1:]; main()", *args],
                       cwd=cwd, capture_output=True, text=True, encoding="utf-8", timeout=600)
    return (r.stdout + r.stderr).strip()


def main():
    from backend.app.services import photo  # one prompt and negative list for both GPU paths
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=10)
    a = ap.parse_args()
    env()
    from backend.app.services.repository import HouseTwinRepository
    rows = []
    for hid in HouseTwinRepository.queued("render"):  # queued = chosen designs; only those whose photo fell back have a guide
        t = HouseTwinRepository.get(hid)
        r = (t.metadata.get("render") or {}) if t else {}
        if r.get("fallback") and r.get("guide"):
            rows.append({"id": hid, "twin": json.loads(t.model_dump_json())})
        if len(rows) >= a.limit:
            break
    if not rows:
        print("nothing queued")
        return
    keys = {r["id"]: r["twin"]["metadata"]["render"]["key"] for r in rows}
    print(f"{len(rows)} queued:", ", ".join(keys))

    for d in glob.glob(os.path.join(DATA, "nest_*")):
        shutil.rmtree(d)
    os.makedirs(DATA, exist_ok=True)
    meta = os.path.join(DATA, "dataset-metadata.json")
    if not os.path.exists(meta):  # data/ is not in git (fresh CI checkout)
        json.dump({"title": "nestora-renders", "id": "bnbidipta/nestora-renders", "licenses": [{"name": "other"}]}, open(meta, "w"))
    open(os.path.join(DATA, "negative.txt"), "w", encoding="utf-8").write(photo.NEG)
    for r in rows:
        d = os.path.join(DATA, r["id"])
        os.makedirs(d)
        m = r["twin"]["metadata"]
        open(os.path.join(d, "guide.png"), "wb").write(fetch(m["render"]["guide"]))
        if m["render"].get("depth"):  # exact depth from the 3D model: the kernel's outline check
            open(os.path.join(d, "depth.png"), "wb").write(fetch(m["render"]["depth"]))
        if m["render"].get("windows"):  # the design's windows, white on black: the kernel's window check
            open(os.path.join(d, "windows.png"), "wb").write(fetch(m["render"]["windows"]))
        from backend.app.models.twin import Geometry
        geo = Geometry(**r["twin"]["geometry"]) if r["twin"].get("geometry") else None
        open(os.path.join(d, "prompt.txt"), "w", encoding="utf-8").write(photo.prompt_for(m.get("look") or {}, photo.facade_counts(geo)))

    print(kaggle("datasets", "version", "-p", ".", "-m", f"batch {time.strftime('%Y-%m-%d %H:%M')}", "-r", "zip", cwd=DATA)[-200:])
    while "ready" not in kaggle("datasets", "status", "bnbidipta/nestora-renders").lower():
        time.sleep(20)
    print(kaggle("kernels", "push", "-p", ".", cwd=KERNEL)[-200:])
    time.sleep(60)
    while True:
        s = kaggle("kernels", "status", "bnbidipta/nestora-render")
        if any(w in s.lower() for w in ("complete", "error", "cancel")):
            break
        time.sleep(45)
    print(s)
    shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(OUT)
    kaggle("kernels", "output", "bnbidipta/nestora-render", "-p", OUT)

    for hid, rkey in keys.items():
        src = os.path.join(OUT, hid, f"{hid}_photo.jpg")
        if not os.path.exists(src):
            rej = os.path.join(OUT, hid, f"{hid}_rejected.json")
            if os.path.exists(rej):  # every try changed the building or its windows: say so, don't retry nightly
                set_render(hid, rkey, {"status": "failed", "key": rkey, "why": json.load(open(rej))["why"], "at": time.time()})
            print(hid, "no photo (shape or window check failed, or the run errored)")
            continue
        public = photo.upload(f"{hid}/{rkey}.jpg", open(src, "rb").read(), "image/jpeg")
        if not set_render(hid, rkey, {"status": "done", "key": rkey, "photo": public, "ai": True, "at": time.time()}):
            print(hid, "changed since it was queued; skipped")
            continue
        print(hid, "done ->", public)


if __name__ == "__main__":
    main()
