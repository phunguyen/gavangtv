"""GavangTV live-stream crawler.

One JSON call gives the whole schedule plus each BLV's stream URLs:

    GET https://gavangtv-api.adviceme.io/api/v1/matches?webType=gavang
    -> {"code": "0000", "data": {<slug>: {homeTeam, awayTeam, competition,
        matchTime (unix s), matchStatus, anchorAppointmentVoList: [
            {nickName, streamUrls: [".m3u8", ".flv"]}]}}}
"""
import hashlib
import io
import json
import os
import shutil
import ssl
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

VN = timezone(timedelta(hours=7))  # match times are displayed in VN time

API = os.environ.get("GAVANGTV_API", "https://gavangtv-api.adviceme.io/api/v1/matches?webType=gavang")
REFERER = os.environ.get("GAVANGTV_REF", "")  # optional: only sent/written if set
OUTPUT_DIR = Path(os.environ.get("GAVANGTV_OUT", "output"))
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
# tvg-logo has room for ONE image, so "single" shows only the host team's logo.
# "vs" composites host+guest into one "A vs B" PNG (needs Pillow), hosted under
# BASE/logos/<day>/ so IPTV apps can point tvg-logo at it.
LOGO_MODE = os.environ.get("GAVANGTV_LOGO", "single")  # single | vs
BASE = os.environ.get("GAVANGTV_BASE", "https://phunguyen.github.io/gavangtv").rstrip("/")
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
# GAVANGTV_INSECURE=1 forces TLS verify off. Otherwise we verify, but fall back
# to unverified automatically if a corporate MITM proxy breaks the cert chain
# (the data is public JSON, so integrity isn't security-critical here).
_INSECURE = os.environ.get("GAVANGTV_INSECURE") == "1"
_CTX = ssl._create_unverified_context() if _INSECURE else None


def _urlopen(req):
    global _INSECURE, _CTX
    try:
        return urllib.request.urlopen(req, timeout=30, context=_CTX)
    except urllib.error.URLError as e:
        if not _INSECURE and "CERTIFICATE_VERIFY_FAILED" in str(e.reason):
            print("⚠️  TLS verify thất bại (proxy MITM?) — thử lại không verify")
            _INSECURE = True
            _CTX = ssl._create_unverified_context()
            return urllib.request.urlopen(req, timeout=30, context=_CTX)
        raise


def fetch_json(url):
    headers = {"User-Agent": UA, "Accept": "application/json"}
    if REFERER:
        headers["Referer"] = REFERER
    return json.loads(_urlopen(urllib.request.Request(url, headers=headers)).read())


def fetch_matches():
    """title -> {"meta": {...}, "rooms": [{"blv", "url"}]}, ordered by kickoff.

    Matches with no .m3u8 stream are skipped. `defaultLink` is a shared
    placeholder video, not the match, so it is ignored.
    """
    d = fetch_json(API)
    if d.get("code") != "0000" or not isinstance(d.get("data"), dict):
        raise ValueError(f"unexpected response: code={d.get('code')!r} msg={d.get('message')!r}")
    out = {}
    for m in sorted(d["data"].values(), key=lambda m: m.get("matchTime") or 0):
        home, away = m.get("homeTeam") or {}, m.get("awayTeam") or {}
        rooms = []
        for a in m.get("anchorAppointmentVoList") or []:
            url = next((u for u in a.get("streamUrls") or [] if ".m3u8" in u), None)
            if url:
                rooms.append({"blv": (a.get("nickName") or "").strip(), "url": url})
        if not rooms:
            continue
        meta = {
            "league": ((m.get("competition") or {}).get("name") or "").strip(),
            "host": (home.get("name") or "").strip(),
            "guest": (away.get("name") or "").strip(),
            "hostIcon": home.get("logo") or "",
            "guestIcon": away.get("logo") or "",
            "time": m.get("matchTime") or 0,
            "status": m.get("matchStatus") or "",
        }
        out[m.get("slug") or m.get("matchId")] = {"meta": meta, "rooms": rooms}
    return out


def fmt_time(sec):
    return datetime.fromtimestamp(sec, VN).strftime("%H:%M %d/%m") if sec else ""


def _pillow_ok():
    """vs mode needs Pillow; fall back to single (with a note) if it's missing."""
    try:
        import PIL  # noqa: F401
        return True
    except ImportError:
        print("⚠️  GAVANGTV_LOGO=vs nhưng thiếu Pillow — dùng logo 1 đội. "
              "Cài: pip install Pillow")
        return False


def _download(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    return _urlopen(req).read()


def vs_logo(title, host_url, guest_url, day_dir):
    """Composite host+guest logos side by side into one PNG in day_dir.

    Returns the filename (idempotent per title) or None on any failure so the
    caller falls back to the single host logo.
    """
    from PIL import Image  # only needed in "vs" mode; keeps single mode stdlib-only
    name = hashlib.md5(title.encode()).hexdigest()[:12] + ".png"
    path = day_dir / name
    if path.exists():
        return name
    try:
        imgs = [Image.open(io.BytesIO(_download(u))).convert("RGBA")
                for u in (host_url, guest_url)]
    except Exception as e:
        print(f"⚠️  logo {title!r}: {e.__class__.__name__}")
        return None
    H, gap = 120, 24
    scaled = [im.resize((max(1, round(im.width * H / im.height)), H)) for im in imgs]
    canvas = Image.new("RGBA", (sum(im.width for im in scaled) + gap, H), (0, 0, 0, 0))
    x = 0
    for im in scaled:
        canvas.paste(im, (x, 0), im)
        x += im.width + gap
    canvas.save(path)
    return name


def clean_old_logos(logos_root, keep_day):
    """Drop logo folders from previous days (keep only keep_day's)."""
    if not logos_root.exists():
        return
    for d in logos_root.iterdir():
        if d.is_dir() and d.name != keep_day:
            shutil.rmtree(d, ignore_errors=True)


def run():
    print(f"🔌 API = {API}")
    try:
        matches = fetch_matches()
    except urllib.error.HTTPError as e:
        print(f"❌ API → HTTP {e.code}. Body: {e.read().decode('utf-8', 'replace')[:300]!r}")
        return False
    except Exception as e:
        print(f"❌ Không lấy được danh sách trận: {e.__class__.__name__}: {e}")
        return False  # API down/blocked → keep last good m3u, fail so we get alerted

    n_streams = sum(len(v["rooms"]) for v in matches.values())
    export(matches, n_streams)
    return True


def export(matches, n_streams):
    ts = datetime.now().strftime("%Y%m%d_%H%M")
    (OUTPUT_DIR / f"matches_{ts}.json").write_text(
        json.dumps(matches, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # " - " in team names (region suffixes like "Santos Fc - SP") makes VLC split
    # the title into Artist/Title — use en-dash everywhere in display text.
    def safe(s):
        return (s or "").replace(" - ", " – ")

    day = datetime.now(VN).strftime("%Y%m%d")
    day_dir = None
    if LOGO_MODE == "vs" and _pillow_ok():
        logos_root = OUTPUT_DIR / "logos"
        clean_old_logos(logos_root, day)  # drop past days' composites
        day_dir = logos_root / day
        day_dir.mkdir(parents=True, exist_ok=True)

    m3u = OUTPUT_DIR / "all.m3u"
    with m3u.open("w", encoding="utf-8") as f:
        f.write("#EXTM3U\n")
        for title, info in matches.items():
            meta = info["meta"]
            league = meta["league"] or "Live"
            teams = f'{meta["host"]} vs {meta["guest"]}'
            t = fmt_time(meta["time"])
            logo = meta["hostIcon"]
            if day_dir is not None and meta["hostIcon"] and meta["guestIcon"]:
                fn = vs_logo(title, meta["hostIcon"], meta["guestIcon"], day_dir)
                if fn:
                    logo = f"{BASE}/logos/{day}/{fn}"
            teams = safe(teams)
            head = f"{t} {teams}".strip()  # "10:05 22/07 Toluca vs Pumas"
            # VLC only shows the Title line (ignores group-title/tvg-name), so put
            # the full match info there. group-title=league + logo still help IPTV
            # apps (TiviMate/OTT Navigator) show league folders + logo.
            logo_attr = f' tvg-logo="{logo}"' if logo else ""
            for r in info["rooms"]:
                blv = safe(r["blv"])
                name = f"{head} · {blv}" if blv else head
                f.write(f'#EXTINF:-1 tvg-name="{teams}"{logo_attr} group-title="{safe(league)}",{name}\n')
                # pull hosts check Referer/UA; VLC & friends honor these hints
                if REFERER:
                    f.write(f"#EXTVLCOPT:http-referrer={REFERER}\n")
                f.write(f"#EXTVLCOPT:http-user-agent={UA}\n")
                f.write(f"{r['url']}\n")

    print(f"📺 M3U: {m3u}  ({len(matches)} trận, {n_streams} luồng)")

    rows = []
    for title, info in matches.items():
        meta = info["meta"]
        ico = lambda u: f'<img src="{u}" width="18" style="vertical-align:middle">' if u else ""
        head = (f'{ico(meta["hostIcon"])} <b>{meta["host"]} vs {meta["guest"]}</b> '
                f'{ico(meta["guestIcon"])} <small>{meta["league"]} · {fmt_time(meta["time"])}</small>')
        links = " · ".join(f'<a href="{r["url"]}">{r["blv"] or "stream"}</a>' for r in info["rooms"])
        rows.append(f"<li>{head}<br><small>{links}</small></li>")
    updated = datetime.now(VN).strftime("%Y-%m-%d %H:%M")
    (OUTPUT_DIR / "index.html").write_text(
        f"""<!doctype html><meta charset="utf-8">
<title>GavangTV M3U</title>
<style>body{{font-family:system-ui,sans-serif;max-width:820px;margin:2rem auto;padding:0 1rem}}
li{{margin:.7rem 0}}a{{color:#0a58ca;text-decoration:none}}img{{border-radius:3px}}</style>
<h1>📺 GavangTV M3U</h1>
<p>Cập nhật: {updated} (VN) · {len(matches)} trận · {n_streams} luồng</p>
<p><b>Playlist:</b> <a href="all.m3u">all.m3u</a> — mở trong VLC / OTT Navigator / IINA.</p>
<ol>{''.join(rows) or '<li>Chưa có trận nào đang live.</li>'}</ol>""",
        encoding="utf-8",
    )


if __name__ == "__main__":
    import sys
    sys.exit(0 if run() else 1)
