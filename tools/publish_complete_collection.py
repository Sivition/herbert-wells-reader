"""Import the entire owner-supplied Wells collection into the reading app.

No credentials are read or stored. Git uses its normal authentication.
The source directory is read-only. No force push. All checks precede push.
"""
from pathlib import Path
import collections
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

URL = "https://github.com/Sivition/herbert-wells-reader.git"
ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home() / "LocalWorkAgentWorkspace" / "Herbert Wells"
MAX = 32 * 1024 * 1024

def git(repo, *args, capture=False):
    return subprocess.run(
        ["git", "-c", "core.autocrlf=false", *args],
        cwd=repo, check=True, text=True, encoding="utf-8",
        stdout=subprocess.PIPE if capture else None,
    ).stdout

def normalized(name):
    return "".join(c.casefold() for c in name if c.isalnum())

def sha256(data):
    return hashlib.sha256(data).hexdigest()

def blob_sha(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()

def expected_local_name(record):
    name = record["name"]
    # Two Telegram registry names lack the source edition number.
    if record["id"] in (106, 179):
        return name.rsplit(".", 1)[0] + ".77675." + record["format"]
    return name

def prepare(repo):
    records = json.loads((repo / "data/telegram-registry.json").read_text(encoding="utf-8"))["messages"]
    catalog = json.loads((repo / "data/catalog.json").read_text(encoding="utf-8"))
    counts = collections.Counter(r["format"] for r in records)
    if len(records) != 236 or counts != {"fb2": 120, "rtf": 115, "html": 1} or {r["id"] for r in records} != set(range(7, 243)):
        raise ValueError("Unexpected registry count, format distribution or message IDs")
    if len({r["name"] for r in records}) != 236:
        raise ValueError("Duplicate registry filenames")
    links = collections.Counter((b["id"], f["url"], f["title"]) for b in catalog for f in b.get("telegramFiles", []))
    expected = collections.Counter((r["bookId"], r["url"], r["name"]) for r in records)
    if links != expected:
        raise ValueError("Catalog links do not match registry")
    candidates = collections.defaultdict(list)
    by_normalized = collections.defaultdict(list)
    for p in ROOT.rglob("*"):
        if p.is_file() and p.suffix.lower() in {".fb2", ".rtf", ".html"}:
            candidates[p.name].append(p)
            by_normalized[normalized(p.name)].append(p)
    errors, selected, used = [], [], set()
    for r in records:
        name, fmt, mid = r["name"], r["format"], r["id"]
        try:
            if Path(name).name != name or Path(name).suffix.lower() != "." + fmt or r["url"] != "https://t.me/HW_books/" + str(mid):
                raise ValueError("Invalid registry entry")
            alias = expected_local_name(r)
            matches = candidates.get(alias) or by_normalized.get(normalized(alias), [])
            if not matches:
                raise ValueError("No matching source filename")
            if len({sha256(p.read_bytes()) for p in matches}) != 1:
                raise ValueError("Ambiguous matching sources with different contents")
            src = sorted(matches)[0]
            if src.resolve() in used:
                raise ValueError("Source already assigned to another registry entry")
            if not 0 < src.stat().st_size <= MAX:
                raise ValueError("File size outside reader limits")
            data = src.read_bytes()
            if fmt == "fb2":
                if re.search(br"<!DOCTYPE|<!ENTITY", data, re.I):
                    raise ValueError("Unsafe XML declaration")
                root = ET.fromstring(data)
                if root.tag.split("}")[-1] != "FictionBook":
                    raise ValueError("Not a FictionBook document")
                bodies = [x for x in root if x.tag.split("}")[-1] == "body"]
                if not any("".join(b.itertext()).strip() for b in bodies):
                    raise ValueError("No readable FB2 body")
            used.add(src.resolve())
            selected.append((r, src, data))
        except Exception as e:
            errors.append(f"{mid} {name}: {e}")
    if errors:
        print("\n".join(errors), file=sys.stderr)
        raise ValueError(f"{len(errors)} preflight errors; no publication performed")
    print(f"PREFLIGHT OK: {len(selected)} / 236 files; catalog and all 120 FB2 documents validated", flush=True)
    return selected

def publish(repo, selected):
    target = repo / "data/editions"
    target.mkdir(parents=True, exist_ok=True)
    # Disable all line-ending conversion for original book files.
    (target / ".gitattributes").write_bytes(b"*.fb2 -text\n*.rtf -text\n*.html.txt -text\n")
    manifest = {}
    blobs = {}
    for r, src, data in selected:
        mid, fmt = str(r["id"]), r["format"]
        filename = mid + "." + fmt + (".txt" if fmt == "html" else "")
        rel = "data/editions/" + filename
        dest = repo / rel
        dest.write_bytes(data)
        if sha256(dest.read_bytes()) != sha256(data):
            raise ValueError("Copy checksum mismatch: " + rel)
        manifest[mid] = {
            "file": rel, "format": fmt, "rights": "owner-authorized",
            "source": "Owner-supplied file for " + r["url"],
            "sourceFilename": src.name, "size": len(data), "sha256": sha256(data),
            "gitBlobSha": blob_sha(data)
        }
        blobs[rel] = blob_sha(data)
    index_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    (target / "index.json").write_bytes(index_bytes)
    git(repo, "add", "--", "data/editions")
    staged = {}
    for line in git(repo, "ls-files", "--stage", "--", "data/editions", capture=True).splitlines():
        metadata, path = line.split("\t", 1)
        staged[path] = metadata.split()[1]
    bad = [p for p, sha in blobs.items() if staged.get(p) != sha]
    if bad:
        raise ValueError("Git index byte mismatch: " + ", ".join(bad))
    tracked_books = {p for p in staged if p.endswith((".fb2", ".rtf", ".html.txt"))}
    if tracked_books != set(blobs):
        raise ValueError("Unexpected or missing edition files")
    print("GIT INDEX OK: all 236 original byte sequences verified", flush=True)
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=repo).returncode == 0:
        print("No changes: all files already committed")
    else:
        git(repo, "-c", "user.name=Sivition", "-c", "user.email=176743980+Sivition@users.noreply.github.com",
            "commit", "-m", "Publish 236 verified Wells editions with reading and download index")
        git(repo, "push", "origin", "HEAD:refs/heads/main")
    head = git(repo, "rev-parse", "HEAD", capture=True).strip()
    remote = git(repo, "ls-remote", "origin", "refs/heads/main", capture=True).split()
    if not remote or remote[0] != head:
        raise ValueError("Remote main verification failed; check remote state before retrying")
    print("SUCCESS: 236/236 editions committed and remote main verified: " + head)
    print("Reading app: https://sivition.github.io/herbert-wells-reader/")
    print("GitHub Pages deployment is separate and must be checked.")

def main():
    if not ROOT.is_dir():
        raise ValueError("Source directory not found: " + str(ROOT))
    if not shutil.which("git"):
        raise ValueError("Git for Windows not found")
    with tempfile.TemporaryDirectory(prefix="wells-complete-") as tmp:
        repo = Path(tmp) / "repo"
        git(None, "clone", "--depth", "1", "--single-branch", "--branch", "main", URL, str(repo))
        selected = prepare(repo)
        publish(repo, selected)

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("ERROR: " + str(exc), file=sys.stderr)
        sys.exit(1)
