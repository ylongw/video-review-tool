# 视频审核工具 · video-review-tool

一个零外部依赖（仅需 Python 3 标准库）的本地 / 局域网 **视频与封面审阅工具**，专为自媒体创作者和 **AI 辅助剪辑工作流** 设计。

支持在 Mac、iPad、iPhone 等多设备免下载流畅审片，内置 **Figma 风格画面像素打点标注** 与 **封面审阅画布**，一键复制带精确像素坐标与时间码的结构化反馈，直接交给 AI 或剪辑师精准定位修改。

> A zero-dependency local/LAN **Video & Cover Review Server** built with Python 3 stdlib — featuring HTTP 206 byte-range scrubbing for macOS/iPadOS Safari, **Figma-style spatial pixel pin annotations** on both video frames and cover images, and one-click AI-ready feedback export.

---

## 核心特性 / Features

- **Figma 风格画面像素打点（Spatial Pin Annotations）**
  - 在视频中开启「📍 画面打点」（快捷键 `C`）并暂停，点击画面任意位置即可落下带编号的图钉（`#1`, `#2`, ...），自动换算并锁定 **原片真实像素坐标 `@(px_x, px_y)`**、百分比坐标 `[x%, y%]` 与 9 宫格方位标签（如 `右上`、`左下`），自动适配 `object-fit: contain` 黑边与不同屏幕尺寸。
  - 点击列表中的任意批注可自动跳转时间点并高亮对应图钉；点击/悬停画布图钉可弹出批注预览卡。
- **封面审阅画布（Cover Image Review）**
  - 自动发现项目中的封面图（`release/`、`covers/`、`covers/v1/`、`output/cover*` 或平铺图片），自动读取真实分辨率与画幅（`4:3`、`3:4`、`16:9` 等），自动跳过 `covers/assets/` 等原始素材。
  - 封面模式下无需切换开关，点击封面任意位置即可直接落点批注并支持 `1:1 放大检视`。
- **一键复制 AI 友好的结构化修改单**
  - 兼容 HTTPS 与局域网 HTTP（含 iPadOS Safari 剪贴板回退弹窗），输出精确时间码 + 像素坐标，AI 可直接读取坐标进行精准画面修改：
    ```text
    视频审片反馈（2026-12_iPad-mini-8_Unboxing / 正式交付 · demo_4K60.mp4 · 3840×2160）：
    1. [00:53.8] @(2849, 400) [74.2%, 18.5% · 右上] 右边这个参数条底边去掉，只保留代号、长度条和数值
    2. [01:09.7] @(420, 1080) [10.9%, 50.0% · 左侧居中] 这里出现的 APP 列在左边并依次打勾
    ```
    ```text
    封面审阅反馈（2026-12_iPad-mini-8_Unboxing / 正式 4:3 · cover_4x3.jpg · 1600×1200）：
    1. @(810, 168) [50.6%, 14.0% · 顶部居中] 主标题字重再粗一点，整体下移 20px
    ```
- **局域网与远程多设备流畅审片**
  - 完整实现 HTTP/1.1 `206 Partial Content` 字节范围流式传输，4K60 视频在 iPad / iPhone Safari 秒开拖拽。
  - 内置版本快速切换（保持当前播放时间点做 A/B 对比）、逐帧步进（`-1帧` / `+1帧`）、`0.5x–2x` 倍速、按需 `1080p` 硬件加速代理（macOS 自动使用 `h264_videotoolbox`，其他平台回退 `libx264`）。
- **零依赖 & 持久化 JSON 存储**
  - 批注直接保存在媒体同级目录的 `review_notes.json` 中，按文件名隔离存储，兼容旧版单视频 `review_notes.json`，无数据库依赖，方便随项目目录归档或给 AI Agent 直接读取。

---

## 快速开始 / Quick Start

需要 **Python 3.10+**（可选安装 `ffmpeg` / `ffprobe` 以支持视频元信息读取和 1080p 代理转码）。

### 1. 直接指定目录启动

```bash
python3 review_server.py --root /path/to/your/projects --port 8765
```

启动后终端会打印本机局域网 Bonjour 地址（如 `http://your-mac.local:8765`）与局域网 IP / Tailscale 地址，在同一 Wi-Fi 下的 iPad、iPhone 或电脑浏览器直接打开即可使用。

### 2. 使用配置文件启动

```bash
cp config.example.json config.json
# 编辑 config.json 中的 projects_root / port / auth_token
python3 review_server.py --config ./config.json
```

支持的 CLI 参数与环境变量：

| CLI 参数 | 环境变量 | 说明 | 默认值 |
| --- | --- | --- | --- |
| `--config` | `REVIEW_CONFIG` | JSON 配置文件路径 | `./config.json`（若存在） |
| `--root` | `REVIEW_PROJECTS_ROOT` | 项目根目录 | 当前工作目录 |
| `--host` | `REVIEW_HOST` | 监听地址 | `0.0.0.0` |
| `--port` | `REVIEW_PORT` | 监听端口 | `8765` |
| `--cache-dir` | `REVIEW_CACHE_DIR` | 1080p 代理缓存目录 | `./.proxy_cache` |
| `--token` | `REVIEW_AUTH_TOKEN` | 可选访问令牌（远程暴露建议设置） | 空（不鉴权） |

---

## 支持的目录结构 / Project Layout

支持两种目录组织方式，开箱即用：

1. **标准多版本项目目录**（推荐）：
   ```text
   projects_root/
   └── 2026-12_My_Video_Project/
       ├── release/          # 正式成片 (.mp4/.mov) 与正式封面 (.jpg/.png/.webp)
       ├── edit/
       │   ├── v1/           # 版本成片、可选 qc/ 拼板、edl.md、report.md、review_notes.json
       │   └── v2/
       ├── covers/           # 封面图或 covers/v1/、covers/v2/（自动忽略 covers/assets/）
       └── output/           # 可选输出目录
   ```
2. **平铺目录**：将视频和封面图片直接放在 `--root` 或任意一级子目录内即可自动发现。

---

## 快捷键 / Keyboard Shortcuts

- `Space`：播放 / 暂停（视频模式）
- `←` / `→`：后退 / 前进 1 秒（按住 `Shift` 为 5 秒）
- `C`：开启 / 关闭「📍 画面打点」模式
- `M`：锁定当前时间点并聚焦批注输入框
- `Cmd/Ctrl + Enter`：在输入框内快捷提交批注
- `Esc`：关闭图钉预览卡 / 清除当前选点 / 退出打点模式

---

## macOS 后台常驻部署 & 远程审片

### 开机自启（LaunchAgent）

```bash
chmod +x scripts/install_launchagent.sh
./scripts/install_launchagent.sh --config /path/to/config.json
```

### 外网远程审片（推荐 Tailscale）

1. 在主机与 iPad / iPhone 上安装 [Tailscale](https://tailscale.com/) 并登录同一账号。
2. 审片台右上角「跨设备地址」会自动识别并展示 `100.x.x.x` 组网地址。
3. 远程访问建议配置 `auth_token`（通过 `?token=...` 或 `Authorization: Bearer ...` 鉴权）。

---

## 运行测试 / Tests

```bash
python3 -m unittest discover -s tests -v
```

---

## License

[MIT](./LICENSE)
