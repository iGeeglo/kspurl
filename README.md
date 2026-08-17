# 快手视频解析 - 在线工具 v2.0

> 快手商品短视频链接在线解析工具，支持分享文本和小程序链接两种格式，自动提取视频下载地址。

## 功能特性

- ✅ 支持快手分享文本解析（含短链跟踪）
- ✅ 支持小程序链接解析（base64解码）
- ✅ 自动提取多清晰度视频下载地址
- ✅ 移动端优先设计，手机电脑均可访问
- ✅ PWA支持，可添加到手机主屏幕
- ✅ CORS跨域支持，方便API调用
- ✅ 请求频率限制（30次/分钟）
- ✅ 一键复制所有下载链接
- ✅ 视频封面点击预览播放

## 部署方式

### 方式一：Render.com 一键部署（推荐，免费）

1. **注册 Render 账号**：访问 [render.com](https://render.com)，使用 GitHub 账号登录
2. **将本项目推送到 GitHub**
3. **创建 Web Service**：
   - 点击 New → Web Service
   - 连接你的 GitHub 仓库
   - 配置如下：
     - **Name**: `kuaishou-parser`
     - **Environment**: `Python 3`
     - **Build Command**: `pip install -r requirements.txt`
     - **Start Command**: `gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --timeout 120`
     - **Plan**: Free
4. **点击 Deploy**，等待部署完成
5. 部署成功后会分配一个 `*.onrender.com` 域名，直接访问即可

> 💡 免费计划每月 750 小时，个人使用完全够用。首次访问可能较慢（冷启动）。

### 方式二：Railway.app 部署

1. 访问 [railway.app](https://railway.app)，使用 GitHub 登录
2. 点击 **New Project** → **Deploy from GitHub Repo**
3. 选择本项目仓库
4. Railway 会自动检测 `requirements.txt` 并构建
5. 在 **Settings** → **Variables** 中添加：
   - `PORT` = `8080`
6. 在 **Settings** → **Networking** 中启用 **Generate Domain**
7. 等待部署完成即可访问

### 方式三：Docker 部署

```bash
# 构建镜像
docker build -t kuaishou-parser .

# 运行容器
docker run -d -p 5000:5000 --name kuaishou-parser kuaishou-parser

# 或使用 docker-compose
docker-compose up -d
```

访问 `http://your-ip:5000`

### 方式四：VPS 手动部署

```bash
# 1. 安装 Python 3.10+
sudo apt update && sudo apt install -y python3 python3-pip python3-venv

# 2. 克隆项目
git clone <your-repo-url> kuaishou-parser-online
cd kuaishou-parser-online

# 3. 创建虚拟环境
python3 -m venv venv
source venv/bin/activate

# 4. 安装依赖
pip install -r requirements.txt

# 5. 使用 systemd 管理（推荐）
# 创建 /etc/systemd/system/kuaishou-parser.service
```

**systemd 服务文件**：

```ini
[Unit]
Description=Kuaishou Parser Online
After=network.target

[Service]
User=www-data
WorkingDirectory=/opt/kuaishou-parser-online
Environment="PORT=5000"
ExecStart=/opt/kuaishou-parser-online/venv/bin/gunicorn app:app --bind 0.0.0.0:5000 --workers 2 --timeout 120
Restart=always

[Install]
WantedBy=multi-user.target
```

```bash
# 6. 启动服务
sudo systemctl daemon-reload
sudo systemctl enable kuaishou-parser
sudo systemctl start kuaishou-parser

# 7. 配置 Nginx 反向代理（可选）
sudo apt install -y nginx
```

**Nginx 配置示例**（`/etc/nginx/sites-available/kuaishou-parser`）：

```nginx
server {
    listen 80;
    server_name your-domain.com;

    location / {
        proxy_pass http://127.0.0.1:5000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

### 方式五：本地运行

```bash
# 安装依赖
pip install -r requirements.txt

# 启动（Linux/Mac）
chmod +x start.sh && ./start.sh

# 启动（Windows）
start.bat

# 或直接运行
python app.py
```

访问 `http://localhost:5000`

## API 接口

### 解析视频

```
POST /api/parse
Content-Type: application/json

{
  "link": "粘贴快手分享文本或小程序链接"
}
```

**响应示例**：

```json
{
  "ok": true,
  "photo_id": "123456789",
  "caption": "视频标题",
  "cover_url": "https://...",
  "like_count": 1234,
  "view_count": 56789,
  "downloads": [
    {
      "quality": "direct",
      "label": "默认",
      "url": "https://...",
      "width": 1080,
      "height": 1920
    }
  ]
}
```

### 健康检查

```
GET /health
```

### 版本信息

```
GET /api/version
```

## 项目结构

```
kuaishou-parser-online/
├── app.py              # Flask主应用
├── templates/
│   └── index.html      # 前端页面（移动端优先）
├── static/
│   ├── manifest.json   # PWA配置
│   └── sw.js           # Service Worker
├── requirements.txt    # Python依赖
├── Procfile            # Heroku/Render部署用
├── render.yaml         # Render蓝图
├── Dockerfile          # Docker部署
├── docker-compose.yml  # Docker Compose
├── .env.example        # 环境变量示例
├── start.sh            # Linux/Mac启动脚本
├── start.bat           # Windows启动脚本
├── .gitignore          # Git忽略配置
└── README.md           # 部署指南
```

## 注意事项

- ⚠️ 本工具仅供个人学习研究使用
- ⚠️ 请勿用于商业用途或大规模抓取
- ⚠️ 内置频率限制：每IP每分钟30次请求
- ⚠️ 免费版云平台（Render等）有冷启动延迟，首次访问可能需要等待几秒

## 技术栈

- Python 3.11 + Flask
- Gunicorn（生产环境）
- 前端原生 HTML/CSS/JS（零依赖）

## License

MIT
