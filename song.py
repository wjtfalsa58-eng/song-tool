#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""下歌器：给一个歌单链接 + 一个输出目录，自动下成 320k MP3。

用法:
    python song.py <歌单链接或清单文件> <输出目录> [选项]

支持的链接:
    Spotify 歌单     https://open.spotify.com/playlist/xxxx      （公开接口上限 100 首）
    QQ音乐歌单       https://c6.y.qq.com/base/fcgi-bin/u?__=xxx   或纯数字 ID
    YouTube 播放列表 https://www.youtube.com/playlist?list=xxx
    本地清单        一个 .csv 文件（列: Title,Artist,DurationSec；只有歌名也行）

选项:
    --proxy=http://127.0.0.1:7890   走代理（YouTube/Spotify 需要）
    --limit=20                      只下前 N 首（试跑用）
    --workers=4                     并发数，默认 4
    --dry-run                       只解析歌单、打印曲目，不下载

例:
    python song.py "https://c6.y.qq.com/base/fcgi-bin/u?__=xxxx" "D:\\Music\\playlist"
"""
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

import yt_dlp

# ---------------- 环境 ----------------
HERE = os.path.dirname(os.path.abspath(__file__))
TMP = os.path.join(HERE, "dl")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/157.0.0.0 Safari/537.36")
PROXY = (os.environ.get("SONG_PROXY") or os.environ.get("HTTPS_PROXY")
         or os.environ.get("HTTP_PROXY") or "").strip()

FFMPEG = os.environ.get("FFMPEG_BIN") or shutil.which("ffmpeg")
if FFMPEG and not os.path.exists(FFMPEG):
    FFMPEG = None

try:
    from opencc import OpenCC
    _cc = OpenCC("t2s")

    def to_simple(s):
        return _cc.convert(s or "")
except Exception:  # noqa: BLE001
    to_simple = lambda s: s  # noqa: E731

BAD_WORDS = ["cover", "翻唱", "karaoke", "伴奏", "instrumental", "remix", "live", "现场",
             "钢琴", "dj", "8d", "reaction", "mashup", "slowed", "nightcore",
             "纯音乐", "教学", "吉他", "演唱會", "演唱会"]

OUT = ""
_lock = threading.Lock()


# ---------------- 小工具 ----------------
def http_get(url, referer=None, timeout=30):
    handlers = []
    if PROXY:
        handlers.append(urllib.request.ProxyHandler({"http": PROXY, "https": PROXY}))
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    if referer:
        req.add_header("Referer", referer)
    with opener.open(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def sanitize(name):
    name = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", name).strip()
    name = re.sub(r"\s+", " ", name)
    return name[:120] or "unknown"


def norm(s):
    return re.sub(r"[\s\-_()（）\[\]【】,，.。'\"!！?？&]", "", (s or "")).lower()


# ---------------- 歌单解析 ----------------
def from_spotify(link):
    m = re.search(r"/playlist/([A-Za-z0-9]+)", link)
    if not m:
        raise SystemExit("解析不出 Spotify 歌单 ID")
    html = http_get(f"https://open.spotify.com/embed/playlist/{m.group(1)}")
    m2 = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', html, re.S)
    if not m2:
        raise SystemExit("Spotify 页面结构变了（找不到 __NEXT_DATA__）")
    entity = json.loads(m2.group(1))["props"]["pageProps"]["state"]["data"]["entity"]
    rows = [{"title": t.get("title") or "", "artist": t.get("subtitle") or "",
             "dur": round((t.get("duration") or 0) / 1000)}
            for t in entity.get("trackList", [])]
    print(f"Spotify 歌单《{entity.get('name')}》取到 {len(rows)} 首（公开接口最多 100 首）")
    if len(rows) >= 100:
        print("  提示: 达到 100 首上限，后面的曲目需要换 QQ音乐歌单或手工补清单")
    return rows


def from_qq(link):
    sid = link.strip()
    if not sid.isdigit():
        m = re.search(r"[?&]id=(\d+)", link)
        if m:
            sid = m.group(1)
        else:
            opener = urllib.request.build_opener(_NoRedirect)
            url = link
            found = ""
            for _ in range(6):
                req = urllib.request.Request(url, headers={"User-Agent": UA})
                try:
                    with opener.open(req, timeout=30) as r:
                        url = r.geturl()
                        break
                except urllib.error.HTTPError as e:
                    loc = e.headers.get("Location") or ""
                    m = re.search(r"[?&]id=(\d+)", loc)
                    if m:
                        found = m.group(1)
                        break
                    if not loc:
                        break
                    url = urllib.parse.urljoin(url, loc)
                    m = re.search(r"[?&]id=(\d+)", url)
                    if m:
                        found = m.group(1)
                        break
            sid = found or re.sub(r"\D", "", url.rstrip("/").split("/")[-1])
    if not sid:
        raise SystemExit("解析不出 QQ音乐 歌单 ID")
    api = ("https://c.y.qq.com/qzone/fcg-bin/fcg_ucc_getcdinfo_byids_cp.fcg"
           "?type=1&json=1&utf8=1&onlysong=0&new_format=1"
           f"&disstid={sid}&format=json&g_tk=5381&loginUin=0&hostUin=0"
           "&inCharset=utf8&outCharset=utf-8&notice=0&platform=yqq.json&needNewCode=0")
    cds = (json.loads(http_get(api, referer="https://y.qq.com/")).get("cdlist") or [])
    if not cds:
        raise SystemExit(f"QQ音乐没返回歌单（id={sid}），可能已删除或私密")
    cd = cds[0]
    rows = [{"title": s.get("name") or "",
             "artist": "/".join(x.get("name", "") for x in (s.get("singer") or [])),
             "dur": s.get("interval") or 0}
            for s in cd.get("songlist", [])]
    print(f"QQ音乐歌单《{cd.get('dissname')}》取到 {len(rows)} 首")
    return rows


def from_youtube(link):
    opts = {"quiet": True, "no_warnings": True, "extract_flat": True,
            "skip_download": True, "socket_timeout": 40}
    if PROXY:
        opts["proxy"] = PROXY
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(link, download=False)
    rows = []
    for e in info.get("entries") or []:
        if not e:
            continue
        title = e.get("title") or ""
        artist = e.get("uploader") or ""
        if " - " in title:
            artist, title = [x.strip() for x in title.split(" - ", 1)]
        rows.append({"title": title, "artist": artist, "dur": e.get("duration") or 0})
    print(f"YouTube 播放列表《{info.get('title')}》取到 {len(rows)} 首")
    return rows


def from_csv(path):
    rows = []
    with open(path, encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            rows.append({"title": (r.get("Title") or r.get("title") or "").strip(),
                         "artist": (r.get("Artist") or r.get("artist") or "").strip(),
                         "dur": int(r.get("DurationSec") or r.get("dur") or 0)})
    print(f"本地清单 {os.path.basename(path)} 共 {len(rows)} 首")
    return rows


def extract(source):
    low = source.lower()
    if os.path.isfile(source):
        return from_csv(source)
    if "spotify.com" in low:
        return from_spotify(source)
    if "y.qq.com" in low or "qq.com" in low or source.strip().isdigit():
        return from_qq(source)
    if "youtube.com" in low or "youtu.be" in low:
        return from_youtube(source)
    raise SystemExit("看不懂这个链接。支持: Spotify / QQ音乐 / YouTube 播放列表，或一个 CSV 清单文件")


# ---------------- 匹配与下载 ----------------
def rank(entries, title, artist, target):
    want_title, want_art = norm(title), norm(artist)
    use_dur = bool(target and target > 0)
    scored = []
    for e in entries:
        if not e:
            continue
        dur = e.get("duration") or 0
        name = e.get("title") or ""
        if dur <= 0:
            continue
        delta = abs(dur - target) if use_dur else 0
        score = max(0.0, 100.0 - delta * 3) if use_dur else 0.0
        nt = norm(name)
        if want_title and want_title in nt:
            score += 60
        elif want_title and want_title[:3] and want_title[:3] in nt:
            score += 15
        if want_art and want_art in nt:
            score += 25
        low = name.lower()
        for w in BAD_WORDS:
            if w in low:
                score -= 45
        if use_dur and delta > 60:
            score -= 40
        if not use_dur and (dur < 60 or dur > 900):
            score -= 30
        scored.append((score, delta, e))
    if not scored:
        return []
    scored.sort(key=lambda x: -x[0])
    return [(e, d) for _s, d, e in scored]


def search(query, title, artist, target):
    opts = {"quiet": True, "no_warnings": True, "skip_download": True,
            "extract_flat": "in_playlist", "socket_timeout": 20, "noprogress": True}
    if PROXY:
        opts["proxy"] = PROXY
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch8:{query}", download=False)
    return rank(info.get("entries") or [], title, artist, target)


def fetch(video_id, title, artist, target_name):
    os.makedirs(TMP, exist_ok=True)
    base = os.path.join(TMP, video_id)
    opts = {"format": "bestaudio/best", "outtmpl": base + ".%(ext)s",
            "quiet": True, "no_warnings": True, "noprogress": True,
            "writethumbnail": True, "socket_timeout": 30, "retries": 3,
            "concurrent_fragment_downloads": 4}
    if PROXY:
        opts["proxy"] = PROXY
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=True)

    audio = cover = None
    for f in os.listdir(TMP):
        if not f.startswith(video_id):
            continue
        p = os.path.join(TMP, f)
        if f.lower().endswith((".mp3", ".m4a", ".webm", ".opus", ".ogg", ".aac", ".wav")):
            audio = p
        elif f.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
            cover = p
    if not audio:
        raise RuntimeError("没拿到音频")

    out = os.path.join(OUT, target_name + ".mp3")
    cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", audio]
    if cover:
        cmd += ["-i", cover, "-map", "0:a", "-map", "1:v", "-c:v", "mjpeg",
                "-disposition:v", "attached_pic", "-id3v2_version", "3"]
    cmd += ["-c:a", "libmp3lame", "-b:a", "320k", "-ar", "44100",
            "-metadata", f"title={title}", "-metadata", f"artist={artist}",
            "-metadata", "album=Music Playlist", out]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg 转码失败: {(r.stderr or '')[:200]}")
    for f in list(os.listdir(TMP)):
        if f.startswith(video_id):
            try:
                os.remove(os.path.join(TMP, f))
            except OSError:
                pass
    return out


def process(track, idx):
    title, artist = track["title"], track["artist"]
    target = track["dur"]
    name = sanitize(f"{artist} - {title}" if artist else title)
    final = os.path.join(OUT, name + ".mp3")
    rec = {"index": idx, "title": title, "artist": artist}

    if os.path.exists(final) and os.path.getsize(final) > 200_000:
        return dict(rec, status="skip")

    st, sa = to_simple(title), to_simple(artist)
    queries = [f"{artist} {title}", f"{sa} {st}", f"{st} {sa}", f"{st} 歌", f"{sa} {st} 完整版"]
    cands = []
    for q in queries:
        if len(cands) >= 4:
            break
        try:
            got = search(q, title, artist, target)
        except Exception as exc:  # noqa: BLE001
            rec["last_err"] = str(exc)[:160]
            continue
        for e, delta in got[:2]:
            vid = e.get("id")
            if vid and all(vid != c[0].get("id") for c in cands):
                cands.append((e, delta))

    if not cands:
        return dict(rec, status="fail", error=rec.get("last_err", "搜不到候选"))

    err = ""
    for e, delta in cands[:4]:
        try:
            t0 = time.time()
            fetch(e.get("id"), title, artist, name)
            return dict(rec, status="ok", delta=delta, secs=round(time.time() - t0, 1))
        except Exception as exc:  # noqa: BLE001
            err = str(exc)[:200]
    return dict(rec, status="fail", error=err or "候选全部不可用")


# ---------------- 主流程 ----------------
def preflight():
    handlers = []
    if PROXY:
        handlers.append(urllib.request.ProxyHandler({"http": PROXY, "https": PROXY}))
    opener = urllib.request.build_opener(*handlers)
    err = ""
    for url in ("https://www.youtube.com/generate_204", "https://www.youtube.com/"):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with opener.open(req, timeout=12) as r:
                r.read(64)
            return True, ""
        except Exception as exc:  # noqa: BLE001
            err = f"{type(exc).__name__}: {exc}"
    return False, err


def main():
    global OUT, PROXY
    args = [a for a in sys.argv[1:]]
    opts = {}
    for a in list(args):
        if a.startswith("--"):
            k, _, v = a[2:].partition("=")
            opts[k] = v or "1"
            args.remove(a)

    if len(args) < 2:
        print(__doc__)
        raise SystemExit(2)

    source, OUT = args[0], args[1]
    if opts.get("proxy"):
        PROXY = opts["proxy"]
    limit = int(opts.get("limit") or 0)
    workers = int(opts.get("workers") or 4)
    dry = bool(opts.get("dry-run"))

    print(f"输出目录: {OUT}")
    print(f"代理: {PROXY or '未设置'}")
    tracks = extract(source)
    if limit:
        tracks = tracks[:limit]
        print(f"限制前 {limit} 首")
    if not tracks:
        raise SystemExit("歌单是空的")

    if dry:
        for i, t in enumerate(tracks, 1):
            print(f"{i:>3}. {t['artist']} - {t['title']}  ({t['dur']}s)")
        print(f"\n共 {len(tracks)} 首（--dry-run，未下载）")
        return

    if not FFMPEG:
        raise SystemExit("找不到 ffmpeg，请装好并设置环境变量 FFMPEG_BIN")

    ok, err = preflight()
    if not ok:
        print(f"\n【YouTube 连不上】{err}")
        print("  请先开代理，然后加 --proxy=http://127.0.0.1:7890 重跑")
        raise SystemExit(3)

    os.makedirs(OUT, exist_ok=True)
    os.makedirs(TMP, exist_ok=True)
    print(f"开始下载 {len(tracks)} 首，并发 {workers}\n")

    stat = {"ok": 0, "skip": 0, "fail": 0}
    failures = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(process, t, i): t for i, t in enumerate(tracks, 1)}
        for fut in as_completed(futs):
            r = fut.result()
            stat[r["status"]] = stat.get(r["status"], 0) + 1
            if r["status"] == "ok":
                print(f"[{r['index']:>3}/{len(tracks)}] OK   {r['title']}  (偏差{r.get('delta')}s)")
            elif r["status"] == "fail":
                failures.append(r)
                print(f"[{r['index']:>3}/{len(tracks)}] FAIL {r['title']}  <- {r.get('error')}")

    print(f"\n完成: 成功 {stat['ok']} / 跳过 {stat['skip']} / 失败 {stat['fail']}")
    print(f"目录: {OUT}")
    if failures:
        rep = os.path.join(OUT, "_失败清单.csv")
        with open(rep, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["序号", "歌名", "歌手", "原因"])
            for r in failures:
                w.writerow([r["index"], r["title"], r["artist"], r.get("error")])
        print(f"失败清单已写入: {rep}（重跑同一条命令即可重试）")


if __name__ == "__main__":
    main()
