import argparse
import html
import json
import random
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urljoin, urlparse
from urllib.request import Request, urlopen


BASE_URL = "https://cyw.pe.kr"
XE_BASE = BASE_URL + "/xe/"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; cyw-a17-collector/1.0)",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
}


def fetch_html(url: str, retries: int = 3, timeout: int = 25) -> str:
    last_error: Optional[Exception] = None
    for attempt in range(1, retries + 1):
        try:
            req = Request(url, headers=HEADERS)
            with urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="ignore")
        except (HTTPError, URLError, TimeoutError) as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(0.8 * attempt)
            continue
    raise RuntimeError(f"Failed to fetch: {url} ({last_error})")


def normalize_text(text: str) -> str:
    text = html.unescape(text or "")
    text = text.replace("\r", "")
    text = text.replace("\u00a0", " ")
    lines = []
    for line in text.split("\n"):
        compact = re.sub(r"[ \t]+", " ", line).strip()
        if compact:
            lines.append(compact)
    return "\n".join(lines)


def strip_html(fragment: str) -> str:
    s = fragment or ""
    s = re.sub(r"(?is)<script\b.*?</script>", " ", s)
    s = re.sub(r"(?is)<style\b.*?</style>", " ", s)
    s = re.sub(r"(?is)<br\s*/?>", "\n", s)
    s = re.sub(r"(?is)</p\s*>", "\n", s)
    s = re.sub(r"(?is)</div\s*>", "\n", s)
    s = re.sub(r"(?is)<[^>]+>", " ", s)
    return normalize_text(s)


def get_document_srl(url: str) -> str:
    query = parse_qs(urlparse(url).query)
    return query.get("document_srl", [""])[0]


def list_url(page: int) -> str:
    return f"{XE_BASE}index.php?mid=a17&page={page}"


def parse_list_entries(list_html: str) -> List[Dict[str, str]]:
    table_match = re.search(
        r'(?is)<table[^>]*class="boardList"[^>]*>(.*?)</table>',
        list_html,
    )
    if not table_match:
        return []

    section = table_match.group(1)
    rows = re.findall(r"(?is)<tr[^>]*>(.*?)</tr>", section)
    results: List[Dict[str, str]] = []

    for row in rows:
        if 'class="title"' not in row:
            continue

        link_match = re.search(
            r'(?is)<td[^>]*class="title"[^>]*>.*?<a[^>]*href="([^"]*document_srl=\d+[^"]*)"',
            row,
        )
        if not link_match:
            continue

        href = html.unescape(link_match.group(1))
        full_url = urljoin(XE_BASE, href)
        doc_id = get_document_srl(full_url)
        if not doc_id:
            continue

        title_match = re.search(
            r'(?is)<td[^>]*class="title"[^>]*>.*?<a[^>]*>(.*?)</a>',
            row,
        )
        title = strip_html(title_match.group(1)) if title_match else ""

        author_match = re.search(
            r'(?is)<td[^>]*class="author"[^>]*>(.*?)</td>',
            row,
        )
        author = strip_html(author_match.group(1)) if author_match else ""

        date_match = re.search(
            r'(?is)<td[^>]*class="date"[^>]*>(.*?)</td>',
            row,
        )
        date = strip_html(date_match.group(1)) if date_match else ""

        results.append(
            {
                "id": doc_id,
                "url": full_url,
                "title": title,
                "author": author,
                "date": date,
            }
        )

    return results


def parse_article(article_html: str, url: str, fallback: Dict[str, str]) -> Dict[str, str]:
    doc_id = fallback.get("id") or get_document_srl(url)

    title_match = re.search(
        r'(?is)<h3[^>]*class="title"[^>]*>\s*<a[^>]*>(.*?)</a>\s*</h3>',
        article_html,
    )
    title = strip_html(title_match.group(1)) if title_match else ""

    author_match = re.search(
        r'(?is)<span[^>]*class="sum"[^>]*>.*?<a[^>]*class="[^"]*author[^"]*"[^>]*>(.*?)</a>',
        article_html,
    )
    author = strip_html(author_match.group(1)) if author_match else ""

    date_match = re.search(
        r'(?is)<span[^>]*class="date"[^>]*>(.*?)</span>',
        article_html,
    )
    date = strip_html(date_match.group(1)) if date_match else ""

    if not date:
        meta_date = re.search(
            r'(?is)<meta[^>]*property="article:published_time"[^>]*content="([^"]+)"',
            article_html,
        )
        date = meta_date.group(1).strip() if meta_date else ""

    content = ""
    if doc_id:
        block_match = re.search(
            rf"(?is)<!--BeforeDocument\({re.escape(doc_id)},0\)-->(.*?)<!--AfterDocument\({re.escape(doc_id)},0\)-->",
            article_html,
        )
        if block_match:
            content = strip_html(block_match.group(1))
        else:
            div_match = re.search(
                rf'(?is)<div[^>]*class="[^"]*document_{re.escape(doc_id)}_0[^"]*xe_content[^"]*"[^>]*>(.*?)</div>',
                article_html,
            )
            if div_match:
                content = strip_html(div_match.group(1))

    if not content:
        body_match = re.search(
            r'(?is)<div[^>]*class="boardReadBody"[^>]*>(.*?)</div>\s*<div[^>]*class="boardReadFooter"',
            article_html,
        )
        content = strip_html(body_match.group(1)) if body_match else ""

    if not title:
        title = fallback.get("title", "")
    if not author:
        author = fallback.get("author", "")
    if not date:
        date = fallback.get("date", "")

    return {
        "id": doc_id,
        "url": url,
        "title": title,
        "date": date,
        "author": author,
        "content": content,
    }


def collect_list_entries(start_page: int, end_page: int) -> Tuple[List[Dict[str, str]], List[int]]:
    unique_entries: List[Dict[str, str]] = []
    seen_ids = set()
    empty_pages: List[int] = []

    for page in range(start_page, end_page + 1):
        html_text = fetch_html(list_url(page))
        entries = parse_list_entries(html_text)
        if not entries:
            empty_pages.append(page)

        new_count = 0
        for ent in entries:
            article_id = ent.get("id", "")
            if article_id and article_id not in seen_ids:
                seen_ids.add(article_id)
                ent["list_page"] = str(page)
                unique_entries.append(ent)
                new_count += 1

        print(f"[LIST] page {page:04d} -> rows {len(entries):2d}, new {new_count:2d}")

    return unique_entries, empty_pages


def write_outputs(
    records: List[Dict[str, str]],
    output_txt: Path,
    output_jsonl: Path,
    start_page: int,
    end_page: int,
    empty_pages: List[int],
) -> None:
    generated_at = datetime.now().isoformat(timespec="seconds")
    source_url = "https://cyw.pe.kr/xe/index.php?mid=a17"

    with output_txt.open("w", encoding="utf-8-sig") as f:
        f.write("CYW 예화(a17) 전체 수집본\n")
        f.write("========================================\n")
        f.write(f"GeneratedAt: {generated_at}\n")
        f.write(f"PageRange: {start_page}-{end_page}\n")
        f.write(f"TotalArticles: {len(records)}\n")
        f.write(f"EmptyListPages: {','.join(map(str, empty_pages)) if empty_pages else 'none'}\n")
        f.write(f"Source: {source_url}\n")
        f.write("========================================\n\n")

        for idx, rec in enumerate(records, 1):
            f.write(f"[ARTICLE {idx:05d}]\n")
            f.write(f"ID: {rec.get('id', '')}\n")
            f.write(f"LIST_PAGE: {rec.get('list_page', '')}\n")
            f.write(f"URL: {rec.get('url', '')}\n")
            f.write(f"TITLE: {rec.get('title', '')}\n")
            f.write(f"DATE: {rec.get('date', '')}\n")
            f.write(f"AUTHOR: {rec.get('author', '')}\n")
            f.write("CONTENT:\n")
            f.write((rec.get("content", "") or "") + "\n")
            f.write("\n" + ("-" * 80) + "\n\n")

    with output_jsonl.open("w", encoding="utf-8-sig") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Collect CYW a17 board articles and save index-friendly outputs."
    )
    parser.add_argument("--start-page", type=int, default=1)
    parser.add_argument("--end-page", type=int, default=1170)
    parser.add_argument("--delay", type=float, default=0.2, help="Delay between article requests (seconds)")
    parser.add_argument(
        "--max-articles",
        type=int,
        default=0,
        help="Max number of articles to fetch after list collection (0 = no limit)",
    )
    parser.add_argument(
        "--output-txt",
        default="cyw_a17_all_1-1170.txt",
        help="Combined text output path",
    )
    parser.add_argument(
        "--output-jsonl",
        default="cyw_a17_all_1-1170.jsonl",
        help="JSONL output path for indexing",
    )
    args = parser.parse_args()

    if args.start_page < 1 or args.end_page < args.start_page:
        raise SystemExit("Invalid page range")

    print(f"Collecting list pages: {args.start_page} to {args.end_page}")
    list_entries, empty_pages = collect_list_entries(args.start_page, args.end_page)
    print(f"Unique article links: {len(list_entries)}")

    if args.max_articles > 0:
        list_entries = list_entries[: args.max_articles]
        print(f"Applying max-articles limit: {len(list_entries)}")

    records: List[Dict[str, str]] = []
    failures: List[str] = []

    for i, ent in enumerate(list_entries, 1):
        link = ent["url"]
        try:
            article_html = fetch_html(link)
            rec = parse_article(article_html, link, ent)
            rec["list_page"] = ent.get("list_page", "")
            records.append(rec)
            if i % 50 == 0 or i == len(list_entries):
                print(f"[ARTICLE] {i}/{len(list_entries)}")
            time.sleep(max(0.0, args.delay + random.uniform(0.0, 0.12)))
        except Exception as exc:
            failures.append(f"{link}\t{exc}")
            print(f"[ERROR] {link} -> {exc}")
            time.sleep(0.6)

    output_txt = Path(args.output_txt)
    output_jsonl = Path(args.output_jsonl)
    write_outputs(
        records=records,
        output_txt=output_txt,
        output_jsonl=output_jsonl,
        start_page=args.start_page,
        end_page=args.end_page,
        empty_pages=empty_pages,
    )

    print("Done")
    print(f"Saved TXT: {output_txt.resolve()}")
    print(f"Saved JSONL: {output_jsonl.resolve()}")
    print(f"Records: {len(records)} / {len(list_entries)}")
    if failures:
        fail_path = Path("cyw_a17_failures.log")
        fail_path.write_text("\n".join(failures), encoding="utf-8")
        print(f"Failures: {len(failures)} (log: {fail_path.resolve()})")
    else:
        print("Failures: 0")


if __name__ == "__main__":
    main()
