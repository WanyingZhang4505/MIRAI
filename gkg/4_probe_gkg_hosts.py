"""第 6 步之前：探测 gkg_urls.json 里每个域名是否还能打开。

死站 / 封禁站 / 旧文一律跳回首页的站，不再进入抓取列表。
能打开且旧文还在的域名排在前面。
用法：python gkg/4_probe_gkg_hosts.py
输出：data/text_tmp/gkg_host_probe.json
      data/text_tmp/gkg_urls_live.json
"""
import json
import os
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlparse

import sys
import requests
from requests.adapters import HTTPAdapter
from user_agent import generate_user_agent

ROOT = "/scratch/alicezh/mirai/MIRAI"
sys.path.insert(0, os.path.join(ROOT, "dataset_construction"))
from _download_articles import download_site
TEXT_DIR = os.path.join(ROOT, "data/text_tmp")
URLS_IN = os.path.join(TEXT_DIR, "gkg_urls.json")
PROBE_OUT = os.path.join(TEXT_DIR, "gkg_host_probe.json")
LIVE_OUT = os.path.join(TEXT_DIR, "gkg_urls_live.json")
WORKERS = 32
TIMEOUT = (3, 6)
BAN_MARKERS = (
    "has banned you",
    "banned you from accessing",
    "access denied",
    "attention required! | cloudflare",
)
NON_ARTICLE_PATHS = {
    "contacto", "contact", "about", "nosotros", "publicidad",
    "rss", "feed", "login", "registro", "privacy", "privacidad",
}
HOME_PATHS = {"", "/", "/index.html", "/index.htm", "/index.php", "/es", "/en"}


def host_of(url):
    host = urlparse(url).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def is_non_article(url):
    parsed = urlparse(url)
    path = (parsed.path or "/").rstrip("/") or "/"
    if (path.lower() in HOME_PATHS or path == "/") and not parsed.query:
        return True
    parts = [p for p in path.lower().split("/") if p]
    return any(p in NON_ARTICLE_PATHS for p in parts)


def is_bare_home(url):
    if not url:
        return False
    p = urlparse(url)
    path = (p.path or "/").rstrip("/") or "/"
    return (path.lower() in HOME_PATHS or path == "/") and not p.query


def article_kept(sample_url, result):
    return (
        result.get("ok")
        and result.get("status") == 200
        and not result.get("blocked")
        and not is_non_article(sample_url)
        and not is_bare_home(result.get("final_url"))
    )


def make_session():
    s = requests.Session()
    s.mount("http://", HTTPAdapter(max_retries=0))
    s.mount("https://", HTTPAdapter(max_retries=0))
    s.headers.update({"User-Agent": generate_user_agent()})
    return s


def fetch(session, url):
    try:
        r = session.get(url, timeout=TIMEOUT, allow_redirects=True)
        text = r.text or ""
        blocked = any(m in text.lower() for m in BAN_MARKERS)
        return {
            "ok": True,
            "status": r.status_code,
            "final_url": r.url,
            "blocked": blocked,
            "error": None,
        }
    except Exception as e:
        return {
            "ok": False,
            "status": None,
            "final_url": None,
            "blocked": False,
            "error": str(e),
        }


def classify(sample):
    if sample["blocked"] or sample["status"] in (401, 403, 429):
        return "blocked"
    if sample["ok"] and sample["status"] is not None and sample["status"] < 500:
        return "live"
    return "dead"


def probe_host(host, sample_url):
    session = make_session()
    first = fetch(session, sample_url)
    status = classify(first)
    used = sample_url
    result = first
    if status != "live":
        home = f"https://{host}/"
        second = fetch(session, home)
        home_status = classify(second)
        if home_status == "live":
            status, used, result = "live", home, second
        elif status == "dead" and home_status == "blocked":
            status, used, result = "blocked", home, second
        elif not first["ok"]:
            http_home = f"http://{host}/"
            third = fetch(session, http_home)
            http_status = classify(third)
            if http_status == "live":
                status, used, result = "live", http_home, third
            elif status == "dead" and http_status == "blocked":
                status, used, result = "blocked", http_home, third
    session.close()
    return host, {
        "status": status,
        "sample_url": sample_url,
        "probed_url": used,
        "http_status": result["status"],
        "final_url": result["final_url"],
        "error": result["error"],
        "article_ok": article_kept(sample_url, first),
    }


def recheck_host(host, sample_urls):
    last_err = None
    last_url = sample_urls[0] if sample_urls else ""
    for url in sample_urls[:3]:
        last_url = url
        ok, fail = download_site(url)
        if ok:
            return host, {
                "status": "live",
                "sample_url": url,
                "probed_url": url,
                "http_status": 200,
                "final_url": url,
                "error": None,
                "article_ok": True,
            }
        last_err = (fail or {}).get("Error")
        low = (last_err or "").lower()
        if any(k in low for k in ("http 403", "http 401", "http 429", "blocked by site")):
            return host, {
                "status": "blocked",
                "sample_url": url,
                "probed_url": url,
                "http_status": 403,
                "final_url": url,
                "error": last_err,
                "article_ok": False,
            }
    return host, {
        "status": "stale",
        "sample_url": last_url,
        "probed_url": last_url,
        "http_status": None,
        "final_url": None,
        "error": last_err,
        "article_ok": False,
    }


def load_probe():
    if not os.path.exists(PROBE_OUT):
        return {}
    with open(PROBE_OUT) as f:
        return json.load(f)


def save_probe(probe):
    tmp = PROBE_OUT + ".part"
    with open(tmp, "w") as f:
        json.dump(probe, f)
    os.replace(tmp, PROBE_OUT)


def main():
    os.chdir(ROOT)
    urls = json.load(open(URLS_IN))
    by_host = defaultdict(list)
    for u in urls:
        by_host[host_of(u)].append(u)
    probe = load_probe()
    todo = [h for h in by_host if h not in probe]
    print(f"urls={len(urls)} hosts={len(by_host)} already_probed={len(probe)} todo={len(todo)}")

    def sample_for(host):
        arts = [u for u in by_host[host] if not is_non_article(u)]
        return arts[0] if arts else by_host[host][0]

    done = 0
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = {ex.submit(probe_host, h, sample_for(h)): h for h in todo}
        for fut in as_completed(futs):
            host, info = fut.result()
            probe[host] = info
            done += 1
            if done % 100 == 0 or done == len(todo):
                save_probe(probe)
                cnt = Counter(v["status"] for v in probe.values())
                print(f"probed {len(probe)}/{len(by_host)} {dict(cnt)}", flush=True)

    save_probe(probe)

    for h, info in probe.items():
        if "article_ok" in info:
            continue
        sample = info.get("sample_url") or ""
        info["article_ok"] = (
            info.get("status") == "live"
            and info.get("http_status") == 200
            and not is_non_article(sample)
            and not is_bare_home(info.get("final_url"))
        )

    recheck = [h for h, info in probe.items() if info.get("status") == "live" and not info.get("extract_ok")]
    print(f"recheck live hosts by article extract: {len(recheck)}", flush=True)
    done = 0
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = {
            ex.submit(recheck_host, h, [u for u in by_host[h] if not is_non_article(u)] or by_host[h]): h
            for h in recheck
        }
        for fut in as_completed(futs):
            host, info = fut.result()
            info["extract_ok"] = bool(info.get("article_ok") and info.get("status") == "live")
            probe[host] = info
            done += 1
            if done % 100 == 0 or done == len(recheck):
                save_probe(probe)
                cnt = Counter(v["status"] for v in probe.values())
                print(f"rechecked {done}/{len(recheck)} {dict(cnt)}", flush=True)

    save_probe(probe)
    good_hosts = {h for h, v in probe.items() if v.get("status") == "live" and v.get("article_ok")}
    weak_hosts = set()
    live_urls = [u for u in urls if host_of(u) in good_hosts and not is_non_article(u)]
    with open(LIVE_OUT, "w") as f:
        json.dump(live_urls, f)

    cnt = Counter(v["status"] for v in probe.values())
    skipped = len(urls) - len(live_urls)
    print(f"host status: {dict(cnt)}")
    print(f"live urls: {len(live_urls)}; skipped urls: {skipped} -> {LIVE_OUT}")
    print("top skipped hosts:")
    keep_hosts = good_hosts | weak_hosts
    skip_hosts = Counter(host_of(u) for u in urls if host_of(u) not in keep_hosts)
    for h, c in skip_hosts.most_common(15):
        print(f"  {c:7d} {probe.get(h, {}).get('status', '?'):8s} {h}")


if __name__ == "__main__":
    main()
