"""
快手商品短视频链接解析工具 v3.0 (Online)
---------------------------------------------
解析方案：移动端页面 SSR 数据提取

支持链接格式：
1. 分享文本（含 v.kuaishou.com / vmlink.com 短链）
2. 小程序链接（#小程序://快手短视频/<code>）

云端部署版：支持环境变量配置、CORS、频率限制、健康检查
"""
import os
import re
import json
import time
import base64
import logging
import threading
from urllib.parse import urlparse, parse_qs, unquote
from flask import Flask, request, jsonify, render_template
import requests as req

app = Flask(__name__)
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[logging.StreamHandler()]
)
logger = logging.getLogger(__name__)

VERSION = '3.0.0'

# ========================= 配置 =========================
MOBILE_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    'Accept-Language': 'zh-CN,zh;q=0.9',
}
TIMEOUT = 15

# photoId 提取正则
PHOTO_ID_PATTERNS = [
    re.compile(r'photoId=(\w+)'),
    re.compile(r'/short-video/(\w+)'),
    re.compile(r'/fw/photo/(\w+)'),
    re.compile(r'photo/(\w+)'),
    re.compile(r'objectId=(\w+)'),
]

# ========================= CORS 支持 =========================
@app.after_request
def add_cors_headers(response):
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['Access-Control-Allow-Methods'] = 'GET, POST, OPTIONS'
    response.headers['Access-Control-Allow-Headers'] = 'Content-Type, Authorization'
    return response

# ========================= 简单频率限制 =========================
class RateLimiter:
    """基于内存的简单请求频率限制（按IP）"""
    def __init__(self, max_requests=30, window_seconds=60):
        self.max_requests = max_requests
        self.window = window_seconds
        self.requests = {}
        self.lock = threading.Lock()

    def is_allowed(self, ip):
        now = time.time()
        with self.lock:
            if ip not in self.requests:
                self.requests[ip] = []
            self.requests[ip] = [t for t in self.requests[ip] if now - t < self.window]
            if len(self.requests[ip]) >= self.max_requests:
                return False
            self.requests[ip].append(now)
            return True

    def cleanup(self):
        while True:
            time.sleep(300)
            now = time.time()
            with self.lock:
                expired = [ip for ip, ts in self.requests.items()
                           if all(now - t >= self.window for t in ts)]
                for ip in expired:
                    del self.requests[ip]

rate_limiter = RateLimiter(max_requests=30, window_seconds=60)
cleanup_thread = threading.Thread(target=rate_limiter.cleanup, daemon=True)
cleanup_thread.start()


# ========================= 工具函数 =========================
def _session():
    """创建移动端请求会话"""
    s = req.Session()
    s.headers.update(MOBILE_HEADERS)
    return s


def extract_short_link(text):
    """从分享文本中提取短链 URL"""
    patterns = [
        r'https?://v\.kuaishou\.com/[\w\-]+',
        r'https?://vmlink\.com/[\w\-]+',
        r'https?://www\.kuaishou\.com/short-video/[\w\-]+',
        r'https?://v\.chenzhongtech\.com/fw/photo/[\w\-]+',
        r'https?://[\w\-]*\.kuaishou\.com/[\w\-/]+',
    ]
    for p in patterns:
        m = re.search(p, text)
        if m:
            return m.group(0)
    return None


def extract_mini_program_code(text):
    """提取 #小程序://.../<code> 中的 code"""
    m = re.search(r'#小程序://[^\s]+?/([\w+/=]+)', text)
    return m.group(1) if m else None


def decode_base64_link(code):
    """尝试多种 base64 解码方式"""
    pad = 4 - len(code) % 4
    if pad != 4:
        code_padded = code + '=' * pad
    else:
        code_padded = code
    try:
        decoded = base64.b64decode(code_padded).decode('utf-8', errors='ignore')
        return decoded.strip()
    except Exception:
        return None


def resolve_short_link(session, short_url, max_hops=8):
    """跟踪短链重定向，获取最终落地 URL，并从 URL 中提取 photoId"""
    url = short_url
    visited = set()
    for hop in range(max_hops):
        if url in visited:
            break
        visited.add(url)
        try:
            resp = session.head(url, allow_redirects=False, timeout=TIMEOUT)
        except req.exceptions.RequestException:
            try:
                resp = session.get(url, allow_redirects=False, timeout=TIMEOUT, stream=True)
            except Exception as e:
                logger.warning('resolve failed at hop %d %s: %s', hop, url, e)
                return url, None
        if resp.status_code in (301, 302, 303, 307, 308):
            loc = resp.headers.get('Location')
            if not loc:
                break
            url = loc if loc.startswith('http') else req.compat.urljoin(url, loc)
            logger.info('redirect hop %d -> %s', hop, url[:120])
        else:
            break
    photo_id = None
    for pat in PHOTO_ID_PATTERNS:
        m = pat.search(url)
        if m:
            photo_id = m.group(1)
            break
    return url, photo_id


def _extract_video_data_from_html(html_text):
    """从移动端页面 HTML 中提取视频数据 JSON 块"""
    # 查找包含 caption 的 JSON 数据块
    caption_idx = html_text.find('"caption"')
    if caption_idx < 0:
        logger.warning('caption field not found in HTML')
        return None

    # 向前查找起始花括号
    start = caption_idx
    depth = 0
    while start > 0:
        if html_text[start] == '}':
            depth += 1
        elif html_text[start] == '{':
            if depth == 0:
                break
            depth -= 1
        start -= 1

    if start <= 0:
        logger.warning('could not find opening brace')
        return None

    # 向后查找匹配的结束花括号
    end = start
    depth = 0
    in_string = False
    escape = False
    for i in range(start, min(start + 200000, len(html_text))):
        c = html_text[i]
        if escape:
            escape = False
            continue
        if c == '\\' and in_string:
            escape = True
            continue
        if c == '"' and not escape:
            in_string = not in_string
            continue
        if in_string:
            continue
        if c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                end = i + 1
                break

    if depth != 0:
        logger.warning('brace matching failed')
        return None

    blob = html_text[start:end]
    try:
        return json.loads(blob)
    except json.JSONDecodeError as e:
        logger.warning('JSON parse error: %s', e)
        return None


def query_video_info(session, photo_id):
    """通过移动端页面 SSR 数据提取视频详情"""
    video_url = f'https://www.kuaishou.com/short-video/{photo_id}'
    logger.info('fetching video page (mobile): %s', video_url)

    try:
        resp = session.get(video_url, timeout=TIMEOUT)
    except req.exceptions.RequestException as e:
        return {'error': f'页面请求失败: {e}'}

    if resp.status_code != 200:
        return {'error': f'HTTP {resp.status_code}'}

    html_text = resp.text

    # 从 HTML 中提取视频数据
    data = _extract_video_data_from_html(html_text)
    if data:
        return {'photo': data, 'author': {}}

    return {'error': '无法从页面中提取视频数据'}


def extract_download_urls(vd):
    """从解析结果中提取可用的下载 URL 列表"""
    photo = vd.get('photo') or {}
    urls = []
    seen = set()

    # 1. mainMvUrls 中的下载链接
    main_mv_urls = photo.get('mainMvUrls') or []
    for i, mv_url in enumerate(main_mv_urls):
        if isinstance(mv_url, dict):
            u = mv_url.get('url')
            if u and u not in seen:
                urls.append({
                    'quality': f'main_{i}',
                    'label': f'主链接{i+1}',
                    'url': u,
                    'width': mv_url.get('width', 0),
                    'height': mv_url.get('height', 0),
                })
                seen.add(u)

    # 2. manifest 中的 adaptationSet
    manifest = photo.get('manifest') or {}
    adaptation_sets = manifest.get('adaptationSet') or []

    for aset in adaptation_sets:
        if isinstance(aset, dict):
            representations = aset.get('representation') or []
            for rep in representations:
                if isinstance(rep, dict):
                    u = rep.get('url')
                    if u and u not in seen:
                        urls.append({
                            'quality': rep.get('qualityType') or rep.get('qualityLabel') or 'unknown',
                            'label': rep.get('qualityLabel') or rep.get('name') or 'unknown',
                            'url': u,
                            'width': rep.get('width') or 0,
                            'height': rep.get('height') or 0,
                            'backup': rep.get('backupUrls') or [],
                        })
                        seen.add(u)

    return urls


# ========================= 主解析流程 =========================
def parse_link(raw):
    raw = (raw or '').strip()
    if not raw:
        return {'ok': False, 'error': '输入为空'}

    session = _session()
    info = {
        'input_raw': raw,
        'format': None,
        'final_url': None,
        'photo_id': None,
    }

    # ===== 分支 1：小程序链接 =====
    if '#小程序://' in raw or '#小程序:／' in raw:
        info['format'] = 'mini_program'
        code = extract_mini_program_code(raw)
        if not code:
            return {**info, 'ok': False, 'error': '未提取到小程序链接 code'}
        decoded = decode_base64_link(code)
        info['decoded_url'] = decoded

        if decoded:
            if 'photo/' in decoded or 'short-video/' in decoded:
                for pat in PHOTO_ID_PATTERNS:
                    m = pat.search(decoded)
                    if m:
                        info['photo_id'] = m.group(1)
                        info['final_url'] = decoded
                        break

            if not info['photo_id'] and ('kuaishou.com' in decoded or 'v.kuaishou.com' in decoded):
                info['final_url'], info['photo_id'] = resolve_short_link(session, decoded)

            if not info['photo_id']:
                for pat in PHOTO_ID_PATTERNS:
                    m = pat.search(decoded)
                    if m:
                        info['photo_id'] = m.group(1)
                        info['final_url'] = decoded
                        break

            if not info['photo_id']:
                info['photo_id'] = code
                info['decoded_note'] = 'base64解码失败，尝试直接使用code作为photoId'
    # ===== 分支 2：分享文本 =====
    else:
        info['format'] = 'share_text'
        for pat in PHOTO_ID_PATTERNS:
            m = pat.search(raw)
            if m:
                info['photo_id'] = m.group(1)
                break
        short = extract_short_link(raw)
        if short:
            info['short_url'] = short
            final_url, pid = resolve_short_link(session, short)
            info['final_url'] = final_url
            if pid:
                info['photo_id'] = pid

    if not info['photo_id']:
        return {**info, 'ok': False, 'error': '未能解析出 photoId，请确认链接格式正确'}

    # 查询视频详情（移动端 SSR 提取）
    vd = query_video_info(session, info['photo_id'])

    if 'error' in vd:
        return {**info, 'ok': False, 'error': f'视频详情查询失败：{vd["error"]}'}

    photo = vd.get('photo') or {}
    author = vd.get('author') or {}
    downloads = extract_download_urls(vd)

    # 提取封面 URL
    cover_url = None
    cover_urls = photo.get('coverUrls') or []
    if cover_urls and isinstance(cover_urls[0], dict):
        cover_url = cover_urls[0].get('url')

    # 确保至少有一个下载链接
    if not downloads:
        return {
            **info,
            'ok': False,
            'error': '未能提取到视频下载链接，页面结构可能已变化',
        }

    return {
        'ok': True,
        'input_raw': raw,
        'format': info['format'],
        'final_url': info['final_url'],
        'photo_id': info['photo_id'],
        'caption': photo.get('caption'),
        'duration_ms': photo.get('duration'),
        'like_count': photo.get('likeCount'),
        'view_count': photo.get('viewCount'),
        'comment_count': photo.get('commentCount'),
        'timestamp': photo.get('timestamp'),
        'cover_url': cover_url,
        'author_name': author.get('name'),
        'author_avatar': author.get('headerUrl'),
        'downloads': downloads,
    }


# ========================= Flask 路由 =========================
@app.route('/')
def index():
    return render_template('index.html')


@app.route('/api/parse', methods=['POST', 'OPTIONS'])
def api_parse():
    if request.method == 'OPTIONS':
        return jsonify({}), 204

    client_ip = request.headers.get('X-Forwarded-For', request.remote_addr) or 'unknown'
    if not rate_limiter.is_allowed(client_ip):
        return jsonify({'ok': False, 'error': '请求过于频繁，请稍后再试'}), 429

    data = request.get_json(silent=True) or {}
    raw = data.get('link', '')
    try:
        result = parse_link(raw)
        return jsonify(result)
    except Exception as e:
        logger.exception('parse error')
        return jsonify({'ok': False, 'error': f'解析异常：{e}'}), 500


@app.route('/health')
def health():
    return jsonify({'status': 'ok', 'version': VERSION})


@app.route('/api/version')
def api_version():
    return jsonify({
        'version': VERSION,
        'name': '快手商品短视频链接解析工具',
        'edition': 'online',
    })


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    logger.info(f'快手视频解析工具 v{VERSION} 启动中...')
    logger.info(f'访问地址: http://0.0.0.0:{port}')
    app.run(host='0.0.0.0', port=port, debug=False)
