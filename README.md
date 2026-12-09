# 视频审核工具 · video-review-tool

一个**零外部依赖**（Python 3.10+ 标准库 + 原生 ES Modules）、专为创作者与 **AI 辅助剪辑工作流** 打造的高性能局域网 / 远程 **大屏视频审阅 & 封面审阅工作台**。

> A zero-dependency local/LAN **Cinema Video & Cover Review Studio** built with Python 3 stdlib and native ES Modules — featuring dedicated `/` Video Studio & `/covers` Cover Studio pages, sub-10ms cold startup via pure-Python MP4/image header probing + persistent disk cache, **Figma-style spatial pixel pins**, and one-click AI-ready feedback export.

---

## 核心特性 / Features

- **双独立全屏工作室页面（互不干扰，大屏优先）**
  - **🎬 视频审阅台 (`/`)**：类 Frame.io 三栏定高大屏布局（可按 `[` / `]` 一键折叠左右侧栏进入影院全屏），视频画布占据核心视野，右侧并排实时批注，底部单行精准控制条（逐帧 `±1帧`、倍速、同时间戳 A/B 版本对比、按需 `1080p` 硬件代理）。
  - **🖼️ 封面审阅台 (`/covers`)**：独立 Figma 风格封面工作台。左侧展示各项目封面缩略图画廊，中间为柔和点阵画布（白底封面轮廓清晰可见，支持 `适应 / 100% / 150%` 缩放），直接点击封面任意像素即可落点标注。
- **Figma 风格画面像素打点（Spatial Pin Annotations）**
  - 按 `C` 或点击「📍 画面打点」暂停并点击画面任意位置，自动按 `object-fit: contain` 真实渲染区域换算 **原片精确像素坐标 `@(px_x, px_y)`**、百分比 `[x%, y%]` 与九宫格区域（如 `右上`、`左下`）。
  - 批注列表与画布图钉双向联动，一键复制结构化反馈直接发给 AI（支持 HTTPS 与局域网 HTTP iPad Safari）：
    ```text
    视频审片反馈（2026-12_iPad-mini-8_Unboxing / 正式交付 · demo_4K60.mp4 · 3840×2160）：
    1. [00:53.8] @(2849, 400) [74.2%, 18.5% · 右上] 右边这个参数条底边去掉，只保留代号、长度条和数值
    ```
    ```text
    封面审阅反馈（2026-12_iPad-mini-8_Unboxing / 正式 4:3 · cover_4x3.jpg · 1600×1200）：
    1. @(810, 168) [50.6%, 14.0% · 顶部居中] 主标题字重再粗一点，整体下移 20px
    ```
- **极速性能架构**
  - **纯 Python MP4 (`moov/mvhd/tkhd`) + PNG/JPEG/WebP/GIF 文件头瞬时探测（<0.2ms）** + 磁盘持久化缓存 (`media_meta_cache.json`) + 后台异步 `ffprobe` 补全帧率，彻底告别冷启动阻塞。
  - **内存快照缓存 + ETag / `304 Not Modified` + `gzip` 压缩**，项目列表与静态资源毫秒级响应。
  - **HTTP/1.1 `206 Partial Content` 字节流（512 KiB 缓冲）** + 前端零 DOM 重建的 `timeupdate` 图钉显隐切换，4K60 审片零卡顿。
- **清晰的模块化架构（零打包构建步骤）**
  - 后端按职责拆分为 `server/{config,media,notes,proxy,scanner,http_utils,app}.py`。
  - 前端按职责拆分为 `static/css/{tokens,layout,canvas,components}.css` 与原生 ES Modules `static/js/{api,a11y,pin-canvas,comments-panel,video-view,cover-view,main}.js`。

---

## 快速开始 / Quick Start

需要 **Python 3.10+**（可选安装 `ffmpeg` / `ffprobe` 以支持精准帧率补全和 1080p 代理转码）。

```bash
# 直接指定视频项目根目录启动
python3 review_server.py --root /path/to/your/projects --port 8765

# 或使用配置文件启动
cp config.example.json config.json
python3 review_server.py --config ./config.json
```

启动后访问：
- 视频大屏审阅：`http://<your-mac>.local:8765/`
- 独立封面审阅：`http://<your-mac>.local:8765/covers`

---

## 快捷键 / Keyboard Shortcuts

- `Space`：播放 / 暂停（视频页）
- `←` / `→`：后退 / 前进 1 秒（`Shift` 为 5 秒）
- `C`：开启 / 关闭「📍 画面打点」模式
- `M`：锁定当前时间点并聚焦批注输入框
- `[` / `]`：折叠或展开左侧目录栏 / 右侧批注栏（进入大屏影院视野）
- `R`：重新扫描目录
- `Cmd/Ctrl + Enter`：快捷提交批注
- `Esc`：关闭图钉预览卡 / 清除选点 / 退出打点模式

---

## 项目目录结构 / Architecture

```text
video-review-tool/
├── review_server.py               # 精简 CLI 启动入口
├── server/
│   ├── config.py                  # 配置加载 (CLI > Env > JSON) 与缓存局域网 IP 探测
│   ├── media.py                   # 纯标准库图片/MP4 头部探测、磁盘缓存与后台 ffprobe
│   ├── notes.py                   # 线程安全多文件 review_notes.json 存储与坐标校验
│   ├── proxy.py                   # 异步 1080p 硬件/软件代理管理
│   ├── scanner.py                 # 带 TTL、ETag 与瞬时失效机制的项目/封面扫描器
│   ├── http_utils.py              # 路径沙箱、206 Range 流式传输、ETag/304 与 gzip
│   └── app.py                     # ReviewApp 与 REST / SPA 路由分发
├── static/
│   ├── index.html                 # 语义化双页工作台入口
│   ├── css/                       # tokens / layout / canvas / components
│   └── js/                        # 原生 ES Modules（零构建依赖）
├── scripts/install_launchagent.sh # macOS 开机自启部署脚本
└── tests/                         # 单元 + 集成测试 (stdlib unittest)
```

---

## 运行测试 / Tests

```bash
python3 -m unittest discover -s tests -v
```

---

## License

[MIT](./LICENSE)
