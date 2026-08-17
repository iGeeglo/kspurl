"""
快手商品短视频链接解析工具 v2.0 (Online)
---------------------------------------------
支持两种链接格式：
1. 分享文本（含 v.kuaishou.com / vmlink.com 短链）
2. 小程序链接（#小程序://快手短视频/<base64>）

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
    handlers=[logging.StreamHandler()]  # stdout
)
logger = logging.getLogger(__name__)

VERSION = '2.0.0'

# ========================= 配置 =========================
HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
    'Referer': 'https://www.kuaishou.com/',
}
TIMEOUT = 15

# GraphQL API 端点（快手 Web 端）
GRAPHQL_URLS = [
    'https://www.kuaishou.com/graphql',
    'https://c.kuaishou.com/graphql',
]

# photoId 提取正则
PHOTO_ID_PATTERNS = [
    re.compile(r'photoId=(\d+)'),
    re.compile(r'photo/([\w]+)'),
    re.compile(r'/short-video/([\w\-]+)'),
    re.compile(r'objectId=([\w\-]+)'),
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
        self.requests = {}  # ip -> [timestamps]
        self.lock = threading.Lock()

    def is_allowed(self, ip):
        now = time.time()
        with self.lock:
            if ip not in self.requests:
                self.requests[ip] = []
            # 清理过期记录
            self.requests[ip] = [t for t in self.requests[ip] if now - t < self.window]
            if len(self.requests[ip]) >= self.max_requests:
                return False
            self.requests[ip].append(now)
            return True

    def cleanup(self):
        """定期清理过期数据"""
        while True:
            time.sleep(300)
            now = time.time()
            with self.lock:
                expired = [ip for ip, ts in self.requests.items()
                           if all(now - t >= self.window for t in ts)]
                for ip in expired:
                    del self.requests[ip]

rate_limiter = RateLimiter(max_requests=30, window_seconds=60)
# 启动清理线程
cleanup_thread = threading.Thread(target=rate_limiter.cleanup, daemon=True)
cleanup_thread.start()


# ========================= 工具函数 =========================
def _session():
    s = req.Session()
    s.headers.update(HEADERS)
    try:
        s.get('https://www.kuaishou.com/', timeout=8)
    except Exception as e:
        logger.warning('init cookie failed: %s', e)
    return s


def extract_short_link(text):
    """从分享文本中提取短链 URL"""
    patterns = [
        r'https?://v\.kuaishou\.com/[\w\-]+',
        r'https?://vmlink\.com/[\w\-]+',
        r'https?://kuaishou\.com/[\w\-/]+',
        r'https?://www\.iesdouyin\.com/[\w\-/]+',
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


def resolve_short_link(session, short_url, max_hops=6):
    """跟踪短链重定向，获取最终落地 URL，并从 URL 中提取 photoId"""
    url = short_url
    visited = set()
    for _ in range(max_hops):
        if url in visited:
            break
        visited.add(url)
        try:
            resp = session.head(url, allow_redirects=False, timeout=TIMEOUT)
        except req.exceptions.RequestException:
            try:
                resp = session.get(url, allow_redirects=False, timeout=TIMEOUT, stream=True)
            except Exception as e:
                logger.warning('resolve failed at %s: %s', url, e)
                return url, None
        if resp.status_code in (301, 302, 303, 307, 308):
            loc = resp.headers.get('Location')
            if not loc:
                break
            url = loc if loc.startswith('http') else req.compat.urljoin(url, loc)
        else:
            break
    photo_id = None
    for pat in PHOTO_ID_PATTERNS:
        m = pat.search(url)
        if m:
            photo_id = m.group(1)
            break
    return url, photo_id


def query_video_info(session, photo_id):
    """通过 GraphQL 查询视频详情"""
    query = '''
    query visionVideoDetail($photoId: String, $type: String, $page: String, $webPageArea: String) {
      visionVideoDetail(photoId: $photoId, type: $type, page: $page, webPageArea: $webPageArea) {
        status
        photo {
          id
          duration
          caption
          likeCount
          viewCount
          commentCount
          timestamp
          animatedCoverUrl
          photoUrl
          videoUrl
          manifest {
            mediaType
            businessType
            version
            adaptationSet {
              id
              representation {
                name
                url
                backupUrl
                backupUrls
                height
                width
                qualityType
                qualityLabel
              }
            }
          }
        }
      }
    }
    '''
    variables = {'photoId': str(photo_id), 'page': 'detail', 'isLongVideo': False}
    last_err = None
    for gql_url in GRAPHQL_URLS:
        try:
            resp = session.post(
                gql_url,
                json={'operationName': 'visionVideoDetail', 'query': query, 'variables': variables},
                headers={**HEADERS, 'Content-Type': 'application/json', 'Origin': 'https://www.kuaishou.com'},
                timeout=TIMEOUT,
            )
            if resp.status_code != 200:
                last_err = f'HTTP {resp.status_code}'
                continue
            data = resp.json()
            vd = (data.get('data') or {}).get('visionVideoDetail') or {}
            if vd.get('status') != 'success' or not vd.get('photo'):
                last_err = 'video not found'
                continue
            return vd
        except Exception as e:
            last_err = str(e)
    return {'error': last_err or 'query failed'}


def extract_download_urls(vd):
    """从 visionVideoDetail 结果中提取可用的下载 URL 列表"""
    photo = vd.get('photo') or {}
    urls = []
    seen = set()

    vu = photo.get('videoUrl')
    if vu and vu not in seen:
        urls.append({'quality': 'direct', 'label': '默认', 'url': vu, 'width': 0, 'height': 0})
        seen.add(vu)

    manifest = photo.get('manifest') or {}
    for aset in manifest.get('adaptationSet') or []:
        for rep in aset.get('representation') or []:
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

    # 分支 1：小程序链接
    if '#小程序://' in raw or '#小程序:／' in raw:
        info['format'] = 'mini_program'
        code = extract_mini_program_code(raw)
        if not code:
            return {**info, 'ok': False, 'error': '未提取到小程序链接 code'}
        decoded = decode_base64_link(code)
        info['decoded_url'] = decoded
        if decoded and ('kuaishou.com' in decoded or 'v.kuaishou.com' in decoded):
            info['final_url'], info['photo_id'] = resolve_short_link(session, decoded)
        elif decoded:
            for pat in PHOTO_ID_PATTERNS:
                m = pat.search(decoded)
                if m:
                    info['photo_id'] = m.group(1)
                    info['final_url'] = decoded
                    break
    # 分支 2：分享文本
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
            if pid and not info['photo_id']:
                info['photo_id'] = pid

    if not info['photo_id']:
        return {**info, 'ok': False, 'error': '未能解析出 photoId，请确认链接格式正确'}

    vd = query_video_info(session, info['photo_id'])
    if 'error' in vd:
        return {**info, 'ok': False, 'error': f'视频详情查询失败：{vd["error"]}'}

    photo = vd.get('photo') or {}
    downloads = extract_download_urls(vd)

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
        'cover_url': photo.get('animatedCoverUrl') or photo.get('photoUrl'),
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

    # 频率限制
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
