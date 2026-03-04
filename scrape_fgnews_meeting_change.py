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
from urllib.parse import parse_qs, urlencode, urljoin, urlparse
from urllib.request import Request, urlopen


BASE_URL = "http://www.fgnews.co.kr"
LIST_URL = BASE_URL + "/front/sub/list.do?first_category_id=7&second_category_id=42&pageIndex={page}"
LIST_POST_URL = BASE_URL + "/front/sub/list.do?first_category_id=7&second_category_id=42&pageIndex=1"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; fgnews-meeting-change-collector/1.0)",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
}


def fetch_html(url: str, retries: int = 3, timeout: int = 20, data: Optional[bytes] = None) -> str:
    last_error: Optional[Exception] = None
    for attempt in range(1, retries + 1):
        try:
            req = Request(url, headers=HEADERS, data=data)
            with urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="ignore")
        except (HTTPError, URLError, TimeoutError) as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(0.7 * attempt)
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
    s = fragment
    s = re.sub(r"(?is)<script\b.*?</script>", " ", s)
    s = re.sub(r"(?is)<style\b.*?</style>", " ", s)
    s = re.sub(r"(?is)<br\s*/?>", "\n", s)
    s = re.sub(r"(?is)</p\s*>", "\n", s)
    s = re.sub(r"(?is)<[^>]+>", " ", s)
    return normalize_text(s)


def get_article_id(url: str) -> str:
    query = parse_qs(urlparse(url).query)
    return query.get("id", [""])[0]


def parse_list_links(list_html: str) -> List[str]:
    pattern = re.compile(
        r"location\.href\s*=\s*['\"]([^'\"]*?/front/view\.do\?[^'\"]+)['\"]",
        re.IGNORECASE,
    )
    links = []
    for raw in pattern.findall(list_html):
        full = urljoin(BASE_URL, html.unescape(raw))
        if "first_category_id=7" in full and "second_category_id=42" in full and "id=" in full:
            links.append(full)
    return links


def fetch_list_html(page: int) -> str:
    form = {
        "id": "",
        "searchVO.pageIndex": str(page),
        "searchVO.recordPerPage": "8",
    }
    data = urlencode(form).encode("utf-8")
    return fetch_html(LIST_POST_URL, data=data)


def parse_article(article_html: str, url: str) -> Dict[str, str]:
    title_match = re.search(
        r'<div[^>]*class="[^"]*view_title[^"]*"[^>]*>(.*?)</div>',
        article_html,
        re.IGNORECASE | re.DOTALL,
    )
    title = strip_html(title_match.group(1)) if title_match else ""

    meta_match = re.search(
        r'<div[^>]*class="[^"]*txt-sm[^"]*txt-gray[^"]*"[^>]*>(.*?)</div>',
        article_html,
        re.IGNORECASE | re.DOTALL,
    )
    meta_text = strip_html(meta_match.group(1)) if meta_match else ""
    date_match = re.search(r"\b\d{4}\.\d{2}\.\d{2}\b", meta_text)
    date = date_match.group(0) if date_match else ""
    reporter = ""
    if "/" in meta_text:
        reporter = meta_text.split("/", 1)[1].strip()
    if not reporter:
        rep_match = re.search(r"([가-힣A-Za-z0-9·\s]+기자)", meta_text)
        reporter = rep_match.group(1).strip() if rep_match else ""

    text_match = re.search(
        r'<textarea[^>]*id="tts_area"[^>]*>(.*?)</textarea>',
        article_html,
        re.IGNORECASE | re.DOTALL,
    )
    if text_match:
        content = normalize_text(text_match.group(1))
    else:
        fallback_match = re.search(
            r'<div[^>]*class="[^"]*cls-contents[^"]*"[^>]*>(.*?)<div style="clear:\s*both;',
            article_html,
            re.IGNORECASE | re.DOTALL,
        )
        content = strip_html(fallback_match.group(1)) if fallback_match else ""

    return {
        "id": get_article_id(url),
        "url": url,
        "title": title,
        "date": date,
        "reporter": reporter,
        "content": content,
    }


def collect_links(start_page: int, end_page: int) -> Tuple[List[str], Dict[str, int], List[int]]:
    unique_links: List[str] = []
    link_to_page: Dict[str, int] = {}
    seen_ids = set()
    empty_pages = []

    for page in range(start_page, end_page + 1):
        html_text = fetch_list_html(page)
        links = parse_list_links(html_text)
        if not links:
            empty_pages.append(page)

        new_count = 0
        for link in links:
            article_id = get_article_id(link)
            if article_id and article_id not in seen_ids:
                seen_ids.add(article_id)
                unique_links.append(link)
                link_to_page[link] = page
                new_count += 1
        print(f"[LIST] page {page:03d} -> links {len(links):2d}, new {new_count:2d}")

    return unique_links, link_to_page, empty_pages


def write_outputs(
    records: List[Dict[str, str]],
    output_txt: Path,
    output_jsonl: Path,
    start_page: int,
    end_page: int,
    empty_pages: List[int],
) -> None:
    generated_at = datetime.now().isoformat(timespec="seconds")
    source_url = (
        "http://www.fgnews.co.kr/front/sub/list.do"
        "?first_category_id=7&second_category_id=42&pageIndex=1"
    )

    with output_txt.open("w", encoding="utf-8") as f:
        f.write("FGNEWS 만남과 변화 전체 수집본\n")
        f.write("========================================\n")
        f.write(f"GeneratedAt: {generated_at}\n")
        f.write(f"PageRange: {start_page}-{end_page}\n")
        f.write(f"TotalArticles: {len(records)}\n")
        f.write(f"EmptyListPages: {','.join(map(str, empty_pages)) if empty_pages else 'none'}\n")
        f.write(f"Source: {source_url}\n")
        f.write("========================================\n\n")

        for idx, rec in enumerate(records, 1):
            f.write(f"[ARTICLE {idx:04d}]\n")
            f.write(f"ID: {rec.get('id', '')}\n")
            f.write(f"LIST_PAGE: {rec.get('list_page', '')}\n")
            f.write(f"URL: {rec.get('url', '')}\n")
            f.write(f"TITLE: {rec.get('title', '')}\n")
            f.write(f"DATE: {rec.get('date', '')}\n")
            f.write(f"REPORTER: {rec.get('reporter', '')}\n")
            f.write("CONTENT:\n")
            f.write((rec.get("content", "") or "") + "\n")
            f.write("\n" + ("-" * 80) + "\n\n")

    with output_jsonl.open("w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Collect all FGNEWS '만남과 변화' articles and save index-friendly text output."
    )
    parser.add_argument("--start-page", type=int, default=1)
    parser.add_argument("--end-page", type=int, default=152)
    parser.add_argument("--delay", type=float, default=0.25, help="Delay between article requests (seconds)")
    parser.add_argument(
        "--output-txt",
        default="fgnews_meeting_change_all_1-152.txt",
        help="Combined text output path",
    )
    parser.add_argument(
        "--output-jsonl",
        default="fgnews_meeting_change_all_1-152.jsonl",
        help="JSONL output path for indexing",
    )
    args = parser.parse_args()

    print(f"Collecting list pages: {args.start_page} to {args.end_page}")
    links, link_to_page, empty_pages = collect_links(args.start_page, args.end_page)
    print(f"Unique article links: {len(links)}")

    records: List[Dict[str, str]] = []
    failures: List[str] = []

    for i, link in enumerate(links, 1):
        try:
            article_html = fetch_html(link)
            rec = parse_article(article_html, link)
            rec["list_page"] = str(link_to_page.get(link, ""))
            records.append(rec)
            if i % 25 == 0 or i == len(links):
                print(f"[ARTICLE] {i}/{len(links)}")
            time.sleep(max(0.0, args.delay + random.uniform(0.0, 0.15)))
        except Exception as exc:
            failures.append(f"{link}\t{exc}")
            print(f"[ERROR] {link} -> {exc}")
            time.sleep(0.5)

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
    print(f"Records: {len(records)} / {len(links)}")
    if failures:
        fail_path = Path("fgnews_meeting_change_failures.log")
        fail_path.write_text("\n".join(failures), encoding="utf-8")
        print(f"Failures: {len(failures)} (log: {fail_path.resolve()})")
    else:
        print("Failures: 0")


if __name__ == "__main__":
    main()
