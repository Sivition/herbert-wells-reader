#!/usr/bin/env python3
"""Build a Wells channel-to-catalog mapping from a Telegram Desktop JSON export.
Dry run by default. Does not publish files or modify Telegram.
Only uniquely matched FB2 metadata titles are assigned automatically.
"""
import argparse, json, re, unicodedata
from pathlib import Path
from import_editions import load, atomic_json, messages, safe_xml, validate

def norm(s):
    return re.sub(r"[^\w]+", " ", unicodedata.normalize("NFKC", s).casefold().replace("ё","е")).strip()

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("export", type=Path)
    p.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    p.add_argument("--report", type=Path, required=True)
    p.add_argument("--apply", action="store_true")
    args = p.parse_args()
    root = args.export.resolve().parent
    repo = args.repo.resolve()
    if args.report.resolve().is_relative_to(repo):
        p.error("Report must be outside the public repository")
    catalog_path = repo / "data/catalog.json"
    catalog = load(catalog_path)
    titles = {}
    seen = {}
    for book in catalog:
        for title in [book["title"], book.get("original",""), *book.get("aliases",[])]:
            if title.strip():
                titles.setdefault(norm(title), set()).add(book["id"])
        for f in book.get("telegramFiles",[]):
            match = re.fullmatch(r"https://t\.me/HW_books/([1-9]\d*)", f.get("url",""), re.I)
            if match:
                mid = int(match[1])
                if mid in seen:
                    p.error("Duplicate existing message ID: "+str(mid))
                seen[mid] = book["id"]
    books = {b["id"]:b for b in catalog}
    added, existing, unresolved = [], [], []
    ids = set()
    for m in messages(load(args.export)):
        raw = m.get("file")
        if not isinstance(raw,str):
            continue
        mid = m.get("id")
        if not isinstance(mid,int) or mid <= 0 or mid in ids:
            p.error("Invalid or duplicate exported file message ID")
        ids.add(mid)
        path = (root / raw).resolve()
        name = m.get("file_name") or path.name
        item = {"id":mid,"file":name,"url":f"https://t.me/HW_books/{mid}"}
        if mid in seen:
            existing.append(dict(item,book_id=seen[mid]))
            continue
        try:
            if not path.is_relative_to(root) or not path.is_file():
                raise ValueError("Attachment missing or outside export")
            if path.suffix.casefold() != ".fb2":
                raise ValueError("Requires manual format/title mapping")
            validate(path,"fb2")
            xml = safe_xml(path.read_bytes())
            element = xml.find("./{*}description/{*}title-info/{*}book-title")
            title = "".join(element.itertext()).strip() if element is not None else ""
            item["title"] = title
            candidates = titles.get(norm(title),set())
            if len(candidates) != 1:
                item["candidates"] = sorted(candidates)
                raise ValueError("No unique title match")
            bid = next(iter(candidates))
            books[bid].setdefault("telegramFiles",[]).append({"title":f"{name} · №{mid}","url":item["url"]})
            added.append(dict(item,book_id=bid))
        except Exception as exc:
            unresolved.append(dict(item,reason=str(exc)))
    atomic_json(args.report.resolve(), {"added":added,"existing":existing,"unresolved":unresolved})
    print(f"Matched {len(added)}, existing {len(existing)}, unresolved {len(unresolved)}")
    if args.apply:
        atomic_json(catalog_path,catalog)
        print("Updated LOCAL catalog only. Review report before importing files or publishing.")
    else:
        print("Dry run: catalog unchanged.")

if __name__ == "__main__":
    main()
