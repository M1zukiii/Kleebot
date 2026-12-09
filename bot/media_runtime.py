"""Enable locally installed YouTube JS support without remote script downloads."""
import os
import shutil


def media_options(options):
    result = {'socket_timeout':12, 'retries':1, 'extractor_retries':0, **options}
    runtime = (os.getenv('YTDLP_JS_RUNTIME') or 'auto').strip().lower()
    path = (os.getenv('YTDLP_JS_RUNTIME_PATH') or '').strip()
    if runtime not in {'auto','deno','node','none'}:
        raise ValueError('YTDLP_JS_RUNTIME must be auto, deno, node or none')
    if path and runtime == 'auto':
        raise ValueError('Set YTDLP_JS_RUNTIME to node or deno when configuring its path')
    if runtime == 'auto':
        runtime = next((name for name in ('deno','node') if shutil.which(name)), 'none')
    result['js_runtimes'] = {} if runtime == 'none' else {runtime: {'path':path} if path else {}}
    # EJS comes from the installed matching yt-dlp[default] package.
    result['remote_components'] = set()
    return result


def source_error_message(error, *, bilibili=False):
    text = str(error).lower()
    if bilibili and ('412' in text or '请求被拦截' in text):
        return 'B站暂时拒绝了搜索或读取请求（HTTP 412），没有加入播放队列。请稍后再试，或提供具体 BV 视频链接。'
    if any(value in text for value in ('private video', 'video unavailable', 'not available in your country', 'geo restricted', 'members-only', 'age-restricted', 'sign in to confirm your age')):
        return '该视频因私密、地区或访问限制无法播放，没有加入播放队列。请换一个公开可播放的版本。'
    if any(value in text for value in ('sign in to confirm', 'not a bot', 'captcha', 'confirm you’re not a bot', "confirm you're not a bot")):
        return 'YouTube 要求登录或验证当前网络，搜歌未完成，没有加入播放队列。请管理者检查部署网络及合法登录配置；重复换歌名无法解决。'
    if any(value in text for value in ('javascript runtime', 'js runtime', 'challenge solving', 'n challenge', 'signature solving', 'yt-dlp-ejs', 'nsig extraction', 'signature extraction')):
        return 'YouTube 解析组件或 JavaScript 运行环境未就绪，没有加入播放队列。请更新音乐依赖并检查 Node 22+ 或 Deno 2.3+。'
    if '429' in text or 'too many requests' in text:
        return '音乐来源暂时限制了请求频率，没有加入播放队列。请稍后重试。'
    if any(value in text for value in ('timed out', 'timeout', 'temporary failure in name resolution', 'name or service not known', 'getaddrinfo failed', 'certificate verify failed', 'unable to connect')):
        return '连接音乐来源失败或超时，没有加入播放队列。请管理者检查部署网络、DNS与证书。'
    if '403' in text or 'forbidden' in text:
        if bilibili:
            return 'B站音频来源拒绝访问（HTTP 403），本次没有加入队列。请查看新诊断；这是来源访问失败，不是语音音量问题。'
        return '音乐来源拒绝访问（HTTP 403），没有加入播放队列。请管理者查看诊断并检查解析依赖与来源访问限制。'
    return '音乐来源暂时无法解析，没有加入播放队列。具体原因已记录，请管理者用诊断编号查看。'
