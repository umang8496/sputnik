"""Download source archives for the v3 corpus. Written by v3_builder.ipynb (section 02).

Run from the v3/ folder:   python v3_fetch.py [N]
  N (default 1500) is how many of the most-downloaded PyPI projects to consider.

For each project not already installed in this venv, the script asks PyPI's JSON API for
the latest release and downloads its source archive (sdist), or a wheel if there is no
sdist, into v3_raw/. Nothing is installed or executed: section 03 only reads the .py
members of each archive as text.

The pinned list (name, version, file) goes to v3_packages.txt, so a rerun with
--pinned downloads exactly the same files even after the top-packages ranking changes.
Files already in v3_raw/ are skipped, so an interrupted run can simply be restarted."""
import concurrent.futures as cf, json, pathlib, re, sys, time, urllib.request
from importlib import metadata

HERE = pathlib.Path(__file__).parent
RAW, PINNED = HERE / "v3_raw", HERE / "v3_packages.txt"
TOP_URL = "https://hugovk.github.io/top-pypi-packages/top-pypi-packages.min.json"
MAX_MB = 25                       # skip giant archives (mostly data, docs or vendored binaries)
UA = {"User-Agent": "mini-llm-corpus-fetch/1.0"}

def norm(name):                   # PEP 503 name normalisation: "Typing_Extensions" -> "typing-extensions"
    return re.sub(r"[-_.]+", "-", name).lower()

def get(url, timeout=60):
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
                return r.read()
        except Exception as e:
            if getattr(e, "code", None) == 404 or attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))

def pick(project):
    """Latest release's sdist, else its most portable wheel. Returns (version, filename, url) or a skip reason."""
    info = json.loads(get(f"https://pypi.org/pypi/{project}/json"))
    files = [f for f in info["urls"] if not f.get("yanked")]
    sdists = [f for f in files if f["packagetype"] == "sdist" and f["filename"].endswith((".tar.gz", ".zip"))]
    wheels = sorted((f for f in files if f["packagetype"] == "bdist_wheel"),
                    key=lambda f: ("none-any" not in f["filename"], f["size"]))
    choice = (sdists or wheels or [None])[0]
    if choice is None:
        return "no sdist or wheel"
    if choice["size"] > MAX_MB * 1e6:
        return f"too big ({choice['size'] / 1e6:.0f} MB)"
    return info["info"]["version"], choice["filename"], choice["url"]

def fetch(project, pinned=None):
    try:
        if pinned:
            version, filename, url = pinned
        else:
            r = pick(project)
            if isinstance(r, str):
                return project, r
            version, filename, url = r
        dest = RAW / filename
        if not dest.exists():
            data = get(url, timeout=300)
            tmp = dest.with_suffix(dest.suffix + ".part")
            tmp.write_bytes(data); tmp.rename(dest)      # never leave a half-written archive behind
        return project, (version, filename, url)
    except Exception as e:
        return project, f"error: {type(e).__name__}"

if __name__ == "__main__":
    RAW.mkdir(exist_ok=True)
    if "--pinned" in sys.argv:
        jobs = [(l.split()[0], tuple(l.split()[1:4])) for l in PINNED.read_text().splitlines() if l.strip()]
    else:
        n = int(next((a for a in sys.argv[1:] if a.isdigit()), 1500))
        installed = {norm(d.metadata["Name"]) for d in metadata.distributions()}
        top = [norm(r["project"]) for r in json.loads(get(TOP_URL))["rows"][:n]]
        jobs = [(p, None) for p in top if p not in installed]
        print(f"top {n} projects, {n - len(jobs)} already installed in the venv -> {len(jobs)} to fetch")

    ok, skipped, t0 = [], {}, time.time()
    with cf.ThreadPoolExecutor(16) as pool:
        for i, (project, r) in enumerate(pool.map(lambda j: fetch(*j), jobs), 1):
            if isinstance(r, str):
                skipped[project] = r
            else:
                ok.append((project, *r))
            if i % 250 == 0:
                print(f"  {i:5}/{len(jobs)} done, {time.time() - t0:.0f}s", flush=True)

    if "--pinned" not in sys.argv:
        PINNED.write_text("".join(f"{p} {v} {f} {u}\n" for p, v, f, u in sorted(ok)))
    mb = sum((RAW / f).stat().st_size for _, _, f, _ in ok) / 1e6
    print(f"downloaded {len(ok)} archives, {mb:,.0f} MB, in {time.time() - t0:.0f}s")
    reasons = {}
    for r in skipped.values():
        reasons[r.split(" (")[0]] = reasons.get(r.split(" (")[0], 0) + 1
    for r, c in sorted(reasons.items(), key=lambda x: -x[1]):
        print(f"  skipped {c:4}  {r}")
