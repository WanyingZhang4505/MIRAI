import argparse
import requests
from requests.adapters import HTTPAdapter
from newspaper import Article
from newsplease import NewsPlease
import hashlib
import logging
from tqdm import tqdm
from user_agent import generate_user_agent
import sqlite3
from datetime import datetime
import json
import re
from urllib.parse import urlparse

logging.basicConfig(level=logging.ERROR, format='[%(asctime)s] - %(levelname)s - %(message)s')

TIMEOUT = (3, 5)
MIN_TEXT_LEN = 120
HOST_FAIL_SKIP = 8
NON_ARTICLE_PATHS = {
    "contacto", "contact", "about", "nosotros", "publicidad",
    "rss", "feed", "login", "registro", "privacy", "privacidad",
}
BAN_MARKERS = (
    "has banned you",
    "banned you from accessing",
    "access denied",
    "attention required! | cloudflare",
)
HOME_PATHS = {"", "/", "/index.html", "/index.htm", "/index.php", "/es", "/en", "/es/", "/en/"}

SESSION = requests.Session()
SESSION.mount("http://", HTTPAdapter(max_retries=0))
SESSION.mount("https://", HTTPAdapter(max_retries=0))


def _host(url):
    host = urlparse(url).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def _path(url):
    path = urlparse(url).path or "/"
    return path.rstrip("/") or "/"


def _is_homepage_redirect(orig, final):
    orig_parsed = urlparse(orig)
    orig_path = _path(orig)
    orig_is_home = (orig_path in HOME_PATHS or orig_path == "/") and not orig_parsed.query
    if orig_is_home:
        return False
    final_parsed = urlparse(final)
    final_path = _path(final)
    if final_parsed.query:
        return False
    return final_path in HOME_PATHS or final_path == "/"


def _is_non_article(url):
    parsed = urlparse(url)
    path = _path(url).lower()
    if (path in HOME_PATHS or path == "/") and not parsed.query:
        return True
    parts = [p for p in path.split("/") if p]
    return any(p in NON_ARTICLE_PATHS for p in parts)


def _looks_blocked(text):
    low = (text or "").lower()
    return any(m in low for m in BAN_MARKERS)


def _canonical_url(html):
    m = re.search(r'rel=["\']canonical["\'][^>]*href=["\']([^"\']+)["\']', html or "", re.I)
    if not m:
        m = re.search(r'href=["\']([^"\']+)["\'][^>]*rel=["\']canonical["\']', html or "", re.I)
    return m.group(1) if m else None


def _looks_like_homepage(url, html, title):
    canon = _canonical_url(html)
    if canon and _is_homepage_redirect(url, canon):
        return True
    title_low = (title or "").strip().lower()
    host = _host(url)
    if title_low in {host, "www." + host, host.split(".")[0]}:
        return True
    if title_low.startswith("inicio"):
        return True
    return False


def download_site(url: str):
    headers = {
        "User-Agent": generate_user_agent()
    }
    try:
        if _is_non_article(url):
            raise RuntimeError("non-article url")
        response = SESSION.get(url, timeout=TIMEOUT, headers=headers, allow_redirects=True)
        if response.status_code >= 400:
            raise RuntimeError(f"HTTP {response.status_code}")
        html = response.text or ""
        if _looks_blocked(html):
            raise RuntimeError("blocked by site")
        if _is_homepage_redirect(url, response.url):
            raise RuntimeError(f"redirected to homepage: {response.url}")

        article = Article(url, headers=headers)
        article.download(input_html=html)
        article.parse()
        extracted = NewsPlease.from_html(html, url=response.url)
        main_text = ""
        if extracted is not None and not isinstance(extracted, dict):
            main_text = extracted.maintext or ""
        if not main_text:
            main_text = article.text or ""
        if _looks_blocked(article.title) or _looks_blocked(main_text):
            raise RuntimeError("blocked by site")
        if _looks_like_homepage(url, html, article.title):
            raise RuntimeError("page looks like homepage")
        if len(main_text.strip()) < MIN_TEXT_LEN:
            raise RuntimeError("empty or too short article text")
        return {
            'URLID': url,
            'MD5': hashlib.md5(url.encode()).hexdigest(),
            'Title': article.title,
            'Top Image': article.top_image,
            'Text': main_text,
            'Html': article.html,
            'Images': ', '.join(article.images)
        }, None
    except Exception as e:
        return None, {
            'URL': url,
            'Error': str(e),
            'Timestamp': str(datetime.now()),
            'Headers': str(headers)
        }


def save_to_database(results, output_path, table_name):
    conn = sqlite3.connect(output_path)
    cursor = conn.cursor()
    if table_name == 'sites_data':
        for row in results:
            cursor.execute('''
                INSERT INTO sites_data (URLID, MD5, Title, Top_Image, Text, Html, Images)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            ''', (row['URLID'], row['MD5'], row['Title'], row['Top Image'], row['Text'], row['Html'], row['Images']))
    elif table_name == 'failed_sites_data':
        for row in results:
            cursor.execute('''
                INSERT INTO failed_sites_data (URL, Error, Timestamp, Headers)
                VALUES (?, ?, ?, ?)
            ''', (row['URL'], row['Error'], row['Timestamp'], row['Headers']))
    conn.commit()
    conn.close()
    tqdm.write(f"[saved] {len(results)} rows -> {table_name} ({output_path})")


def _is_host_dead_error(err):
    low = (err or "").lower()
    keys = (
        "timed out", "timeout", "max retries exceeded", "name or service not known",
        "failed to establish", "connection refused", "network is unreachable",
        "ssl", "certificate", "http 403", "http 401", "http 429", "blocked by site",
    )
    return any(k in low for k in keys)


def process_urls_from_txt(file_path: str, output_path: str, start_idx: int, end_idx: int):
    urls = json.load(open(file_path))[start_idx:end_idx]

    successful, failed = 0, 0
    success_data, fail_data = [], []
    host_fail = {}
    skipped_hosts = set()

    progress_bar = tqdm(urls, desc="Processing URLs")

    for url in progress_bar:
        url = url.strip()
        host = _host(url)
        if host in skipped_hosts:
            failed += 1
            fail_data.append({
                'URL': url,
                'Error': f'skipped dead host: {host}',
                'Timestamp': str(datetime.now()),
                'Headers': ''
            })
        else:
            s_result, f_result = download_site(url)
            if s_result:
                successful += 1
                success_data.append(s_result)
                host_fail[host] = 0
            if f_result:
                failed += 1
                fail_data.append(f_result)
                if _is_host_dead_error(f_result.get("Error")):
                    host_fail[host] = host_fail.get(host, 0) + 1
                    if host_fail[host] >= HOST_FAIL_SKIP:
                        skipped_hosts.add(host)
                        tqdm.write(f"[skip host] {host} after {HOST_FAIL_SKIP} consecutive host errors")
                else:
                    host_fail[host] = 0
        if len(success_data) >= 100:
            save_to_database(success_data, output_path, 'sites_data')
            success_data.clear()
        if len(fail_data) >= 100:
            save_to_database(fail_data, output_path, 'failed_sites_data')
            fail_data.clear()

        progress_bar.set_postfix(successful=successful, failed=failed)

    if success_data:
        save_to_database(success_data, output_path, 'sites_data')
    if fail_data:
        save_to_database(fail_data, output_path, 'failed_sites_data')

    print(f"done successful={successful} failed={failed} skipped_hosts={len(skipped_hosts)}")
    return successful, failed

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Download and process URLs in parallel.")
    parser.add_argument("--total_processes", type=int, required=True, help="Total number of processes")
    parser.add_argument("--current_process", type=int, required=True, help="Current process number (1-indexed)")
    parser.add_argument("--output_db", type=str, required=True, help="Output SQLite database file name")
    parser.add_argument("--input_file", type=str, default="data/text_tmp/unique_urls.json", help="Input file with URLs")
    args = parser.parse_args()

    input_file_path = args.input_file
    output_db_path = f"data/text_tmp/{args.output_db}"

    conn = sqlite3.connect(output_db_path)
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS sites_data (
            URLID TEXT PRIMARY KEY,
            MD5 TEXT,
            Title TEXT,
            Top_Image TEXT,
            Text TEXT,
            Html TEXT,
            Images TEXT
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS failed_sites_data (
            URL TEXT PRIMARY KEY,
            Error TEXT,
            Timestamp TEXT,
            Headers TEXT
        )
    ''')
    conn.commit()
    conn.close()

    total_urls = len(json.load(open(input_file_path)))

    print(f"Total number of URLs: {total_urls}")
    total_processes = args.total_processes
    current_process = args.current_process

    urls_per_process = total_urls // total_processes
    start_idx = (current_process - 1) * urls_per_process
    if current_process == total_processes:
        end_idx = total_urls
    else:
        end_idx = current_process * urls_per_process

    successful, failed = process_urls_from_txt(input_file_path, output_db_path, start_idx, end_idx)
    logging.info(f"Process {current_process} completed. {successful} URLs processed successfully, {failed} failed.")
