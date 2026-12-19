# 下歌器 · 歌单链接 → 320k MP3

一个单文件 Python CLI：给一个歌单链接（Spotify / QQ音乐 / YouTube）或一份本地 CSV 清单，再给一个输出目录，它就自动搜索音源、下载音频、用 ffmpeg 转成 **320 kbps MP3**（内嵌封面与 title/artist 标签）。

> ⚠️ **合规提示**：本项目只应被用来下载你有权获取、备份或使用的内容，请遵守你所在地区的著作权法以及 Spotify、QQ 音乐、YouTube 的服务条款。解析歌单只读取公开页面数据；音频实际来自 YouTube 搜索并由 yt-dlp 下载，平台可能随时调整接口或限制访问。因使用本项目产生的任何纠纷或损失由使用者自行承担。

## 功能

- 解析 **Spotify** 公开歌单（embed 页面，公开接口最多 100 首）、**QQ音乐**歌单（短链 / 完整链 / 纯数字 ID）、**YouTube** 播放列表，或本地 **CSV** 清单
- 用 yt-dlp 搜索音源，按「**时长偏差 + 标题命中 + 黑名单关键词**」打分，自动避开翻唱、现场、伴奏、纯音乐等版本
- 繁体歌名自动转简体再搜一轮（装了 `opencc` 才生效，可选）
- 每首用 ffmpeg 转 320 kbps / 44.1 kHz MP3，嵌入封面和 `title` / `artist` 标签
- **断点续传**：目标目录里已有且大于 200 KB 的文件直接跳过，重跑同一条命令即可续传
- 失败的曲目写入输出目录的 `_失败清单.csv`，重跑同一命令即重试
- 并发数、代理、`--dry-run`、`--limit` 均可配置

## 安装依赖

- Python 3.10+（开发测试用 3.14）
- **ffmpeg**：在 `PATH` 里，或用环境变量 `FFMPEG_BIN` 指定可执行文件完整路径
- Python 包：

```bash
pip install -r requirements.txt
# 可选：pip install opencc-python-reimplemented
```

## 用法

```bash
python song.py "<歌单链接或CSV文件>" "<输出目录>" [选项]
```

示例：

```bash
# QQ音乐歌单
python song.py "https://c6.y.qq.com/base/fcgi-bin/u?__=xxxx" "D:/Music/new"

# Spotify 歌单（通常需要代理）
python song.py "https://open.spotify.com/playlist/xxxxxxxx" "D:/Music/spot" --proxy=http://127.0.0.1:7890

# 先看曲目、不下载
python song.py "<链接>" "D:/out" --dry-run

# 试跑前 3 首
python song.py "<链接>" "D:/out" --limit=3 --proxy=http://127.0.0.1:7890

# 本地清单
python song.py examples/example.csv "D:/Music/mine"
```

## 参数

| 参数 | 说明 |
|---|---|
| `<歌单链接>` | Spotify 歌单 / QQ音乐 歌单（短链、完整链、纯数字 ID）/ YouTube 播放列表 / `.csv` 清单文件 |
| `<输出目录>` | 不存在会自动创建 |
| `--proxy=URL` | 代理，如 `http://127.0.0.1:7890`（YouTube、Spotify 一般需要） |
| `--limit=N` | 只处理前 N 首 |
| `--workers=N` | 并发数，默认 4 |
| `--dry-run` | 只解析并打印曲目，不下载 |

## CSV 清单格式

UTF-8（带不带 BOM 都行）的三列表头，列名大小写均可；`DurationSec` 填 0 也能跑，只是匹配时少了时长约束：

```csv
Title,Artist,DurationSec
晴天,周杰伦,269
Faded,Alan Walker,212
```

`examples/example.csv` 有一个可直接用的样例。

## 环境变量

| 变量 | 作用 |
|---|---|
| `FFMPEG_BIN` | ffmpeg 可执行文件路径（不设则用 `PATH` 里的 `ffmpeg`） |
| `SONG_PROXY` | 默认代理；不设时依次回退到 `HTTPS_PROXY` / `HTTP_PROXY` |

## 限制

- Spotify 公开接口只给前 100 首；要更多请用 QQ 音乐歌单（不截断）或 CSV
- 音源搜索依赖 YouTube，YouTube 播放列表解析依赖 `yt-dlp`（未在本项目内实测）
- 繁体转简体只影响搜索关键词，不会改文件名
- 结论取决于搜索命中：冷门曲目、同名歌曲较多时可能匹配失败，失败项会自动进 `_失败清单.csv`
- 平台接口随时可能变化；Spotify 解析依赖其页面里的 `__NEXT_DATA__`

## 许可

MIT，见 [LICENSE](LICENSE)。
