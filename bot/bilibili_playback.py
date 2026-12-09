"""Resolve public Bilibili video parts and their audio through the web API."""
import re
from urllib.parse import parse_qs, urlsplit

import httpx

from .music_track import ResolutionError, Track


VIDEO = re.compile(r"/video/(BV[0-9a-zA-Z]{10}|av\d+)/?", re.I)
SITE = "https://www.bilibili.com"
HEADERS = {"Referer": SITE + "/", "User-Agent": "KleeBot/1.0"}


def supports(target):
    if target.startswith("bilisearch1:"):
        return True
    url = urlsplit(target)
    return (url.hostname == "b23.tv" or
            (url.hostname in {"bilibili.com", "www.bilibili.com", "m.bilibili.com"}
             and VIDEO.fullmatch(url.path) is not None))


def _api(client, route, **params):
    response = client.get("https://api.bilibili.com" + route, params=params)
    response.raise_for_status()
    body = response.json()
    if body.get("code") != 0:
        code = body.get("code")
        reason = {-403: "来源拒绝访问", -412: "来源暂时限制访问", -404: "视频不存在或不可用",
                  -101: "需要登录"}.get(code, "接口未返回可用结果")
        raise ResolutionError(f"B站网页接口：{reason}（{code}）。")
    return body.get("data") or {}


def _video_part(client, target):
    if target.startswith("bilisearch1:"):
        result = _api(client, "/x/web-interface/search/type", search_type="video",
                      keyword=target.split(":", 1)[1])
        for entry in result.get("result") or []:
            bvid = entry.get("bvid", "")
            if isinstance(bvid, str) and re.fullmatch(r"BV[0-9a-zA-Z]{10}", bvid):
                return bvid, 1
        raise ResolutionError("B站搜索没有返回可播放的视频。")
    url = urlsplit(target)
    if url.hostname == "b23.tv":
        if not re.fullmatch(r"/[0-9A-Za-z]+/?", url.path):
            raise ResolutionError("请提供 B站视频链接或 BV 号。")
        with client.stream("GET", "https://b23.tv" + url.path) as response:
            if not response.is_redirect:
                response.raise_for_status()
                raise ResolutionError("B站短链接未指向视频。")
            url = urlsplit(response.headers.get("Location", ""))
    match = VIDEO.fullmatch(url.path)
    if url.hostname not in {"bilibili.com", "www.bilibili.com", "m.bilibili.com"} or not match:
        raise ResolutionError("请提供 B站普通视频链接或 BV 号。")
    part = parse_qs(url.query).get("p", ["1"])[0]
    if not re.fullmatch(r"[1-9]\d{0,5}", part):
        raise ResolutionError("B站视频分 P 编号无效。")
    return match[1], int(part)


def resolve(target, requester):
    phase = "搜索" if target.startswith("bilisearch1:") else "视频信息"
    try:
        with httpx.Client(headers=HEADERS, timeout=12) as client:
            video, part = _video_part(client, target)
            phase = "视频信息"
            ids = {"aid": video[2:]} if video.lower().startswith("av") else {"bvid": video}
            info = _api(client, "/x/web-interface/view", **ids)
            pages = info.get("pages") or []
            if not 1 <= part <= len(pages):
                raise ResolutionError("B站未提供所选分 P。")
            page = pages[part - 1]
            phase = "音轨解析"
            media = _api(client, "/x/player/playurl", **ids, cid=page["cid"], fnval=16, qn=16)
            tracks = (media.get("dash") or {}).get("audio") or []
            tracks = [t for t in tracks if isinstance(t, dict) and not t.get("drm")
                      and (t.get("baseUrl") or t.get("base_url"))]
            if not tracks or media.get("is_drm"):
                raise ResolutionError("B站未提供公开的独立音轨。")
            best = max(tracks, key=lambda t: t.get("bandwidth") or 0)
            url = best.get("baseUrl") or best["base_url"]
            if urlsplit(url).scheme != "https" or not urlsplit(url).hostname:
                raise ResolutionError("B站返回了无效的音轨地址。")
            webpage = f"{SITE}/video/{info['bvid']}/" + (f"?p={part}" if part > 1 else "")
            headers = {**HEADERS, "Referer": webpage}
            title = info["title"]
            if len(pages) > 1:
                title += f" · P{part} " + page.get("part", "")
            return Track(title, webpage, url, page.get("duration"), requester,
                         headers, resolver_name="B站网页接口")
    except httpx.HTTPStatusError as error:
        if phase == "搜索" and error.response.status_code in (403, 412, 429):
            raise ResolutionError(f"B站搜索受限（HTTP {error.response.status_code}）。已知歌曲可直接点播 BV 号。") from None
        raise ResolutionError(f"B站{phase}失败（HTTP {error.response.status_code}）。") from None
    except httpx.RequestError:
        raise ResolutionError(f"B站{phase}网络连接失败或超时。") from None
    except (ValueError, TypeError, AttributeError, KeyError):
        raise ResolutionError(f"B站{phase}返回了无法识别的数据。") from None
