"""TicketDive / TIGET の新着出演イベントと発売5分前を ntfy で通知し、一覧 EVENTS.md を作る。
閲覧のみで、ログインや購入はしない。

python watch.py          常時監視
python watch.py --once   1回だけ確認(GitHub Actions 用)
python watch.py --test   テスト通知を送る
"""
import hashlib
import html
import json
import os
import re
import sys
import time
import unicodedata
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urljoin

from playwright.sync_api import sync_playwright

import page as webpage

HERE = Path(__file__).resolve().parent
STATE = HERE / "state.json"
LIST = HERE / "EVENTS.md"
JST = timezone(timedelta(hours=9))
SCHEDULE_AHEAD = timedelta(hours=24)  # ntfyに予約を入れ始める時期(上限は3日前)
RECHECK = timedelta(hours=24)  # 発売予定のないイベントの詳細を見直す間隔
FAIL_ALERT = 3  # 連続失敗がこの回数になったら知らせる
MAX_PAGES = 10

SITES = {
    "TicketDive": ("https://ticketdive.com/search?q=", 'a[href*="/event/"]'),
    "TIGET": ("https://tiget.net/events?q%5Bwords%5D=", 'a[href*="/events/"]'),
}


def enabled(cfg):
    """監視するサイト。TIGETはアクセスを拒否されたため、運営の対応があるまで既定で止めている。"""
    return [x for x in SITES if x in cfg.get("sites", ["TicketDive"])]


def now():
    return datetime.now(JST)


def norm(s):
    return unicodedata.normalize("NFKC", s).casefold()


def matches(text, names):
    """大文字小文字・全角半角を無視。別の英単語の一部には反応しない。"""
    t = norm(text)
    return any(
        re.search(r"(?<![a-z0-9])" + re.escape(norm(n)) + r"(?![a-z0-9])", t)
        for n in names
    )


def parse(site, text):
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    status = ""
    if site == "TIGET":
        status = next((x for x in lines if x in ("完売・受付終了", "一部完売", "残りわずか")), "")
        # ラベルと値が同じ行でも別の行でも読めるようにする
        flat = "\n".join(lines)
        def field(label):
            m = re.search(r"(?m)^" + label + r"[ \t\n]+(.+)$", flat)
            v = m.group(1).strip() if m else ""
            return "" if v.startswith(("あと", "一部完売", "残りわずか", "完売")) else v
        return lines[0], field("開催"), field("場所"), status
    i = next((k for k, x in enumerate(lines) if re.match(r"\d{4}/\d\d/\d\d", x)), None)
    if i is None:
        return lines[0], "", "", ""
    title = lines[i - 1] if i else lines[0]
    status = lines[0] if i >= 2 else ""
    return title, lines[i], lines[i + 1] if i + 1 < len(lines) else "", status


def collect(page, site, selector, names, found):
    cards = page.eval_on_selector_all(
        selector, "els => els.map(e => [e.href, e.innerText])"
    )
    pattern = r"/events/\d+$" if site == "TIGET" else r"/event/[^/]+$"
    urls = set()
    for url, text in cards:
        url = url.split("?")[0].split("#")[0].rstrip("/")
        if not re.search(pattern, url) or not text.strip():
            continue
        urls.add(url)
        if matches(text, names):
            title, date, venue, status = parse(site, text)
            found[url] = {"title": title, "date": date, "venue": venue, "status": status}
    return urls


def fetch(page, site, names):
    base, selector = SITES[site]
    found = {}
    for word in dict.fromkeys(names):
        res = page.goto(base + quote(word), wait_until="domcontentloaded", timeout=60000)
        if res is None or not res.ok:
            raise RuntimeError(f"HTTP {res.status if res else '応答なし'}")
        if site == "TicketDive":
            page.get_by_text("の検索結果").first.wait_for(timeout=30000)
            last, stable = -1, 0
            for _ in range(30):  # 遅れて表示される分を待つ
                page.evaluate("scrollTo(0, document.body.scrollHeight)")
                page.wait_for_timeout(1000)
                n = page.locator(selector).count()
                stable = stable + 1 if n == last else 0
                last = n
                if stable >= (3 if n else 8):
                    break
            collect(page, site, selector, names, found)
        else:
            label = page.get_by_text(re.compile(r"検索結果[::]\s*[\d,]+\s*件")).first
            label.wait_for(timeout=30000)
            total = int(re.search(r"([\d,]+)\s*件", label.inner_text())[1].replace(",", ""))
            seen = set()
            for _ in range(MAX_PAGES):
                seen |= collect(page, site, selector, names, found)
                nxt = page.get_by_role("link", name="次へ", exact=True)
                if len(seen) >= total or not nxt.count():
                    break
                page.wait_for_timeout(2000)
                page.goto(urljoin(page.url, nxt.first.get_attribute("href")),
                          wait_until="domcontentloaded", timeout=60000)
            if len(seen) < total:
                raise RuntimeError(f"{total}件中{len(seen)}件しか読み取れません")
        page.wait_for_timeout(2000)
    return found


DATE = r"(\d{4})[./](\d{1,2})[./](\d{1,2})(?:\s*\([^)]{1,3}\))?\s+(\d{1,2}):(\d{2})"


def to_dt(g):
    y, mo, d, h, mi = map(int, g)
    return datetime(y, mo, d, tzinfo=JST) + timedelta(hours=h, minutes=mi)


def sale_starts(site, text):
    """詳細ページの文字から、発売開始日時と「発売前らしい表示」の有無を返す。"""
    t = unicodedata.normalize("NFKC", text)
    if site == "TIGET":
        found = re.findall(DATE + r"\s*[~〜]\s*\d{4}\.", t)
        found += re.findall(r"(?:受付|販売|予約)開始日時\s*:\s*" + DATE, t)
    else:
        if "販売情報" not in t:
            raise RuntimeError("販売情報が見つかりません")
        t = re.split(r"(?m)^\s*詳細\s*$", t.split("販売情報", 1)[1])[0]
        found = re.findall(DATE + r"\s*[~〜]", t)
    before = bool(re.search(r"(?:受付|販売|発売|申込|開始)前(?!方)", t))
    return sorted({to_dt(g) for g in found}), before


def fetch_sales(page, site, url):
    res = page.goto(url, wait_until="domcontentloaded", timeout=60000)
    if res is None or not res.ok:
        raise RuntimeError(f"HTTP {res.status if res else '応答なし'}")
    if site == "TIGET":  # 受付期間は購入画面用の隠れた部分にあるため、HTMLから読む
        text = html.unescape(re.sub(r"<[^>]+>", " ", res.text()))
    else:
        page.get_by_text("販売情報").first.wait_for(timeout=20000)
        page.wait_for_timeout(1500)
        text = page.locator("body").inner_text()
    page.wait_for_timeout(2000)
    return sale_starts(site, text)


def refresh_sales(page, site, url, e):
    """必要なイベントだけ詳細ページを見て、発売日時を更新する。"""
    t = now()
    upcoming = any(datetime.fromisoformat(x) > t for x in e.get("sales", []))
    checked = e.get("checked")
    fails = e.get("detail_fails", 0)
    due = not checked or t - datetime.fromisoformat(checked) > RECHECK
    if not (due or upcoming or e.get("unclear") or 0 < fails < FAIL_ALERT):
        return
    try:
        starts, before = fetch_sales(page, site, url)
    except Exception as x:
        print(site, url, "詳細の確認に失敗:", x, file=sys.stderr, flush=True)
        e["detail_fails"] = fails + 1
        if e["detail_fails"] >= FAIL_ALERT:
            e["checked"] = t.isoformat(timespec="minutes")
        return
    e["sales"] = [x.isoformat(timespec="minutes") for x in starts]
    e["unclear"] = before and not starts
    e["checked"] = t.isoformat(timespec="minutes")
    e["detail_fails"] = 0


def seq_id(url, start):
    return "sale-" + hashlib.sha256(f"{url} {start}".encode()).hexdigest()[:20]


def jp(iso):
    d = datetime.fromisoformat(iso)
    return f"{d.month}/{d.day}({'月火水木金土日'[d.weekday()]}) {d:%H:%M}"


def remind(cfg, site, url, e):
    """発売5分前に届くよう、ntfyのサーバーに予約する。"""
    t = now()
    minutes = cfg.get("remind_minutes", 5)
    done = e.setdefault("reminded", [])
    future = [x for x in e.get("sales", []) if datetime.fromisoformat(x) > t]
    for old in list(done):  # 発売日時が変わったら古い予約を取り消す
        if future and old not in e["sales"] and datetime.fromisoformat(old) > t:
            cancel(cfg, seq_id(url, old))
            done.remove(old)
            notify(cfg, "発売日時が変わりました", f"{e['title']}\n{jp(old)} → {jp(future[0])}", url)
    for x in future:
        at = datetime.fromisoformat(x) - timedelta(minutes=minutes)
        if x in done or at - t > SCHEDULE_AHEAD:
            continue
        soon = (at - t).total_seconds() < 15  # ntfyの予約は10秒以上先から
        notify(cfg, "まもなくチケット発売" if soon else f"{minutes}分後にチケット発売",
               f"{jp(x)} 発売({site})\n{e['title']}\n{e['date']}", url,
               priority=5, sequence_id=seq_id(url, x),
               **({} if soon else {"delay": str(int(at.timestamp()))}))
        done.append(x)
    if e.get("unclear") and not e.get("unclear_told"):
        notify(cfg, "発売日時を読み取れません", f"{e['title']}\n発売前のようです。ページで確認してください", url)
        e["unclear_told"] = True


def event_day(e):
    m = re.search(r"(\d{4})\D(\d{1,2})\D(\d{1,2})", e["date"])
    return "%04d-%02d-%02d" % tuple(map(int, m.groups())) if m else "9999"


def list_rows(cfg, state):
    today = now().strftime("%Y-%m-%d")
    rows = []
    for site in enabled(cfg):
        s = state.get(site, {})
        for url in s.get("listed", []):
            e = s["seen"][url]
            if event_day(e) >= today or re.search("他|〜|~", e["date"]):
                rows.append((event_day(e), e["title"], site, url, e))
    return sorted(rows, key=lambda r: r[:4])


def write_list(cfg, state):
    rows = list_rows(cfg, state)

    def esc(x):
        return re.sub(r"([\\`*_\[\]<>#|~])", r"\\\1", x)

    def future(e):
        return [x for x in e.get("sales", []) if datetime.fromisoformat(x) > now()]

    out = [f"# {esc(cfg['group'])} 出演イベント", "", f"全{len(rows)}件", ""]
    stopped = [x for x in SITES if x not in enabled(cfg)]
    if stopped:
        out += [f"※{'、'.join(stopped)}は監視していません", ""]
    soon = sorted((x, r) for r in rows for x in future(r[4]))
    if soon:
        out += ["## これから発売", ""]
        out += [f"- **{jp(x)}** [{esc(r[1])}]({r[3]})({r[2]})" for x, r in soon] + [""]
    month = None
    for day, title, site, url, e in rows:
        if day[:7] != month:
            month = day[:7]
            out += ["## " + (f"{month[:4]}年{int(month[5:])}月" if month != "9999" else "日付不明"), ""]
        info = " / ".join(esc(x) for x in (e["venue"], site, e.get("status", "")) if x)
        out.append(f"- **{esc(e['date'])}** [{esc(title)}]({url})  ")
        out.append("  " + info)
        if future(e):
            out[-1] += "  "
            out.append("  発売: " + "、".join(jp(x) for x in future(e)))
        elif e.get("unclear"):
            out[-1] += "  "
            out.append("  発売日時は要確認")
    text = "\n".join(out) + "\n"
    if not LIST.exists() or LIST.read_text("utf-8") != text:
        LIST.write_text(text, "utf-8")


def cancel(cfg, seq):
    req = urllib.request.Request(
        f"{cfg['ntfy_server'].rstrip('/')}/{cfg['ntfy_topic']}/{seq}", method="DELETE")
    urllib.request.urlopen(req, timeout=30).close()


def notify(cfg, title, message, url=None, **extra):
    body = {"topic": cfg["ntfy_topic"], "title": title, "message": message, **extra}
    if url:
        body["click"] = url
    req = urllib.request.Request(
        cfg["ntfy_server"], json.dumps(body).encode(),
        {"Content-Type": "application/json"},
    )
    urllib.request.urlopen(req, timeout=30).close()


def save(state):
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True), "utf-8")
    tmp.replace(STATE)


def update(cfg, state, site, found, page):
    """通知に成功したものだけを通知済みにする。"""
    s = state.setdefault(site, {})
    if "seen" not in s:  # 初回は今あるイベントを覚えるだけ
        notify(cfg, f"{site}の監視を開始", f"{cfg['group']}: 掲載中の{len(found)}件を登録しました")
        s["seen"] = found
        s["listed"] = sorted(found)
        save(state)
    else:
        if s["seen"] and not found and not s.get("empty"):
            s["empty"] = True
            notify(cfg, f"{site}: 検索結果が0件です",
                   "掲載がすべて終わったか、サイトの作りが変わった可能性があります")
        if found:
            s["empty"] = False
        for url, e in found.items():
            if url in s["seen"]:
                s["seen"][url].update(e)
                continue
            e["first"] = now().isoformat(timespec="minutes")
            refresh_sales(page, site, url, e)
            sale = [x for x in e.get("sales", []) if datetime.fromisoformat(x) > now()]
            sale = "発売: " + "、".join(map(jp, sale)) if sale else ""
            detail = "\n".join(x for x in (e["title"], e["date"], e["venue"], sale, url) if x)
            notify(cfg, f"{cfg['group']} 出演イベント({site})", detail, url)
            s["seen"][url] = e
            save(state)
        s["listed"] = sorted(found)
    for url in s["listed"]:
        e = s["seen"][url]
        refresh_sales(page, site, url, e)
        try:
            remind(cfg, site, url, e)
        finally:
            save(state)
    s["fails"] = 0


def check(cfg):
    state = json.loads(STATE.read_text("utf-8")) if STATE.exists() else {}
    ok = True
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            for site in enabled(cfg):
                page = browser.new_page(locale="ja-JP", timezone_id="Asia/Tokyo")
                try:
                    found = fetch(page, site, cfg["names"])
                    print(now().strftime("%m/%d %H:%M"), site, f"{len(found)}件", flush=True)
                    update(cfg, state, site, found, page)
                except Exception as e:
                    ok = False
                    print(site, "失敗:", e, file=sys.stderr, flush=True)
                    s = state.setdefault(site, {})
                    s["fails"] = s.get("fails", 0) + 1
                    if s["fails"] == FAIL_ALERT:
                        try:
                            notify(cfg, f"{site}を確認できません", f"{FAIL_ALERT}回連続で失敗: {str(e)[:200]}")
                        except Exception as e2:
                            print("通知も失敗:", e2, file=sys.stderr)
                finally:
                    page.close()
                    save(state)
                    write_list(cfg, state)
            try:  # 見た目用なので、失敗しても監視は成功扱い
                webpage.icon(browser, cfg)
                webpage.build(cfg, list_rows(cfg, state), now(), ok,
                              [x for x in SITES if x not in enabled(cfg)])
            except Exception as e:
                print("ページの作成に失敗:", e, file=sys.stderr, flush=True)
        finally:
            browser.close()
    return ok


def main():
    cfg = json.loads((HERE / "config.json").read_text("utf-8"))
    cfg["ntfy_topic"] = os.environ.get("NTFY_TOPIC", "").strip() or cfg["ntfy_topic"]
    if not cfg["ntfy_topic"]:
        sys.exit("ntfyのトピック名が未設定です(README参照)")
    if "--test" in sys.argv:
        notify(cfg, "テスト通知", f"{cfg['group']}の通知はここに届きます")
    elif "--once" in sys.argv:
        sys.exit(0 if check(cfg) else 1)
    else:
        while True:
            try:
                check(cfg)
            except Exception as e:
                print("失敗:", e, file=sys.stderr, flush=True)
            time.sleep(max(10, cfg["interval_minutes"]) * 60)


if __name__ == "__main__":
    main()
