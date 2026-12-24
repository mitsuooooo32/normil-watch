"""一覧のWebページ(site/index.html)とアイコンを作る。watch.py から呼ばれる。"""
import re
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path

SITE = Path(__file__).resolve().parent / "site"
WD = "月火水木金土日"
LINK = re.compile(r"https://(ticketdive\.com/event/|tiget\.net/events/)[^\s\"'<>]+$")

CSS = """
:root{--bg:#eef1f6;--card:#fff;--ink:#161b2e;--sub:#5d667d;--line:#d5dbe7;--key:#2f45d8;--keyink:#fff;--sat:#1f63c7;--sun:#c9304f;--soft:#e3e7fb}
@media(prefers-color-scheme:dark){:root{--bg:#0f1220;--card:#1a1f33;--ink:#eef0f8;--sub:#a2abc4;--line:#333b57;--key:#93a3ff;--keyink:#0f1220;--sat:#84b4ff;--sun:#ff8fa5;--soft:#272e4d}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 -apple-system,"Hiragino Sans","Noto Sans JP",sans-serif;-webkit-text-size-adjust:100%}
main{max-width:680px;margin:auto;padding:calc(20px + env(safe-area-inset-top)) 16px calc(40px + env(safe-area-inset-bottom))}
h1{font-size:30px;line-height:1.2;margin:0;letter-spacing:.01em}
.meta{margin:4px 0 0;color:var(--sub);font-size:14px}
.warn{margin:12px 0 0;padding:10px 12px;border-radius:8px;background:var(--soft);font-size:14px}
.sale{margin:20px 0 0;padding:16px;border-radius:14px;background:var(--key);color:var(--keyink)}
.sale h2{margin:0 0 4px;font-size:16px}
.sale a{display:block;padding:10px 0;color:inherit;text-decoration:none;border-top:1px solid color-mix(in srgb,currentColor 30%,transparent)}
.sale h2+a{border-top:0}
.sale b{display:block;font-size:20px;font-variant-numeric:tabular-nums}
.sale .left{font-size:14px;font-weight:400;margin-left:8px}
.filters{display:flex;gap:8px;margin:20px 0 0}
.filters button{font:inherit;font-size:15px;min-height:44px;padding:0 16px;border:1px solid var(--line);border-radius:22px;background:var(--card);color:var(--ink)}
.filters button[aria-pressed=true]{background:var(--ink);color:var(--bg);border-color:var(--ink)}
:focus-visible{outline:3px solid var(--key);outline-offset:2px}
.month>h2{font-size:18px;margin:28px 0 10px}
.ev{display:grid;grid-template-columns:76px 1fr;margin:0 0 10px;background:var(--card);border-radius:12px;color:inherit;text-decoration:none;overflow:hidden}
.day{display:flex;flex-direction:column;align-items:center;justify-content:center;padding:12px 4px;border-right:2px dashed var(--line);font-size:14px;color:var(--sub)}
.day b{font-size:30px;line-height:1.1;color:var(--ink);font-variant-numeric:tabular-nums}
.sat,.sat b{color:var(--sat)}.sun,.sun b{color:var(--sun)}
.body{padding:12px 14px;min-width:0}
.body h3{margin:0;font-size:16px;line-height:1.45;overflow-wrap:anywhere;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
.body p{margin:4px 0 0;color:var(--sub);font-size:14px;overflow-wrap:anywhere}
.tags{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}
.tags span{font-size:13px;line-height:1;padding:5px 8px;border-radius:6px;background:var(--soft)}
.tags .new{background:var(--key);color:var(--keyink)}
.end{opacity:.62}
.empty{margin:28px 0;color:var(--sub)}
[hidden]{display:none!important}
"""

JS = """
const now=()=>Date.now(),$=(s,r=document)=>[...r.querySelectorAll(s)];let mode='all';
const today=()=>new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Tokyo'}).format(new Date());
function draw(){
  $('.sale a').forEach(a=>{const m=Math.ceil((a.dataset.at*1000-now())/6e4);a.hidden=m<=0;
    a.querySelector('.left').textContent=m>=2880?`あと${Math.floor(m/1440)}日`:m>=60?`あと${Math.floor(m/60)}時間${m%60}分`:`あと${m}分`});
  $('.sale').forEach(s=>s.hidden=!$('a',s).some(a=>!a.hidden));
  $('.ev').forEach(e=>{const d=e.dataset;e.hidden=(d.day<today()&&!d.multi)||(mode=='open'&&!d.open)||(mode=='week'&&!d.week)});
  $('.month').forEach(m=>m.hidden=!$('.ev',m).some(e=>!e.hidden));
  document.querySelector('.empty').hidden=$('.ev').some(e=>!e.hidden)}
$('.filters button').forEach(b=>b.onclick=()=>{mode=b.dataset.mode;$('.filters button').forEach(x=>x.setAttribute('aria-pressed',x==b));draw()});
draw();setInterval(draw,3e4);
document.addEventListener('visibilitychange',()=>{if(!document.hidden){if(now()-loaded>6e5)location.reload();else draw()}});const loaded=now();
"""


def short(d):
    return f"{d.month}/{d.day}({WD[d.weekday()]}) {d:%H:%M}"


def build(cfg, rows, now, ok, stopped):
    """rows: [(YYYY-MM-DD, 題名, サイト, URL, イベント)] 日付順"""
    h = lambda x: escape(str(x), quote=True)
    rows = [r for r in rows if LINK.match(r[3])]
    sales = sorted(
        ((datetime.fromisoformat(x), r) for r in rows for x in r[4].get("sales", [])
         if datetime.fromisoformat(x) > now), key=lambda v: (v[0], v[1][3]))
    out = []
    if sales:
        out.append('<section class="sale"><h2>これから発売</h2>')
        for at, r in sales:
            out.append(f'<a href="{h(r[3])}" data-at="{int(at.timestamp())}"><b>{short(at)}<span class="left"></span></b>{h(r[1])}</a>')
        out.append("</section>")
    out.append('<div class="filters"><button data-mode="all" aria-pressed="true">すべて</button>'
               '<button data-mode="open" aria-pressed="false">受付中</button>'
               '<button data-mode="week" aria-pressed="false">土日</button></div>')
    month = None
    for day, title, site, url, e in rows:
        d = None if day == "9999" else date.fromisoformat(day)
        if day[:7] != month:
            if month is not None:
                out.append("</section>")
            month = day[:7]
            out.append(f'<section class="month"><h2>{f"{d.year}年{d.month}月" if d else "日付不明"}</h2>')
        status = e.get("status", "")
        end = "終了" in status
        multi = bool(re.search("他|〜|~", e["date"]))
        cls = {5: " sat", 6: " sun"}.get(d.weekday(), "") if d else ""
        tags = []
        if e.get("first") and now - datetime.fromisoformat(e["first"]) < timedelta(days=3):
            tags.append('<span class="new">新着</span>')
        future = [datetime.fromisoformat(x) for x in e.get("sales", []) if datetime.fromisoformat(x) > now]
        tags += [f"<span>{short(x)} 発売</span>" for x in future]
        if e.get("unclear"):
            tags.append("<span>発売日時は要確認</span>")
        if status:
            tags.append(f"<span>{h(status)}</span>")
        out.append(
            f'<a class="ev{" end" if end else ""}" href="{h(url)}" data-day="{day}"'
            f'{"" if end or "前" in status or e.get("unclear") else " data-open=1"}{" data-multi=1" if multi else ""}{" data-week=1" if cls else ""}>'
            f'<div class="day{cls}"><b>{d.day if d else "?"}</b>{WD[d.weekday()] + "曜" if d else ""}{"<br>ほか" if multi else ""}</div>'
            f'<div class="body"><h3>{h(title)}</h3><p>{h(" / ".join(x for x in (e["venue"], site) if x))}</p>'
            + (f'<div class="tags">{"".join(tags)}</div>' if tags else "") + "</div></a>")
    if month is not None:
        out.append("</section>")
    note = "" if ok else '<p class="warn">直近の確認に失敗しました。前回までの内容を表示しています。</p>'
    skip = f"。{h('、'.join(stopped))}は含みません" if stopped else ""
    name = h(cfg["group"])
    page = f"""<!DOCTYPE html>
<html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>{name} 出演イベント</title><meta name="robots" content="noindex,nofollow"><meta name="referrer" content="no-referrer">
<meta name="apple-mobile-web-app-title" content="{name}"><link rel="apple-touch-icon" href="icon.png"><link rel="icon" href="icon.png">
<style>{CSS}</style></head><body><main>
<h1>{name} 出演イベント</h1><p class="meta">{short(now)} 更新{skip}</p>{note}
{chr(10).join(out)}
<p class="empty" hidden>表示するイベントがありません</p>
</main><script>{JS}</script></body></html>"""
    SITE.mkdir(exist_ok=True)
    (SITE / "index.html").write_text(page, "utf-8")


def icon(browser, cfg):
    SITE.mkdir(exist_ok=True)
    page = browser.new_page(viewport={"width": 180, "height": 180})
    page.set_content(
        '<body style="margin:0;background:#2f45d8;color:#fff;font:800 104px/180px Helvetica,Arial,sans-serif;text-align:center">'
        + escape(cfg["group"][:1]))
    page.screenshot(path=str(SITE / "icon.png"))
    page.close()
