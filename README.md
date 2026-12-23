<div align="center">
  <img src="assets/app.png" width="112" alt="CLIP WorkTime Studio icon">
  <h1>CLIP 工时统计 · Clip WorkTime Studio</h1>
  <p>只读解析 Clip Studio Paint <code>.clip</code> 项目，统计每个文件、文件夹的累计有效工作时间。</p>
  <p>
    <a href="https://github.com/xia0414/clip-worktime-stats/actions/workflows/tests.yml"><img alt="Tests" src="https://github.com/xia0414/clip-worktime-stats/actions/workflows/tests.yml/badge.svg"></a>
    <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue.svg"></a>
    <img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-3776AB.svg">
  </p>
</div>

## 功能

- 递归扫描指定文件夹内所有 `.clip` 文件（扩展名不区分大小写）。
- 从每个 `.clip` 内嵌 SQLite 数据库读取 `Canvas.CanvasWorkTime`，单位为毫秒。
- 汇总 **累计工作时间、文件总数、已记录/未记录/失败数量、平均时间、最长单文件**。
- **文件明细**：文件名、所在文件夹、累计工时（`时:分:秒.毫秒`）、最后修改时间、读取状态；支持搜索、列排序、双击定位。
- **文件夹汇总**：按 `.clip` 所在子文件夹统计文件数、有效记录、累计工时、平均工时和占比。
- **时间图表（独立页面）**：按 Windows 文件创建时间归类，用自适应缩放的柱状图展示工时。可选择 **按年统计**（每个柱为一整年）或 **按月统计**（选择年份后显示该年 1–12 月），两种模式都只统计对应周期；点击柱子可过滤为该年/该月，悬停显示精确工时、文件数、平均工时和占比。
- 一键导出 UTF-8（带 BOM）CSV，可直接使用 Excel 打开。
- 扫描在后台线程执行，界面保持响应。
- 单个坏文件不会中断整批统计：非原生 `.clip`、截断或损坏文件会单独标记原因。
- **完全离线、只读**：不会修改、保存或上传任何 `.clip` 文件。

## 原理

`.clip` 是 CELSYS 的私有容器格式，没有公开的官方二进制规范。本项目只读取其中保存的工时元数据：

```text
CSFCHUNK 容器
├── CHNKHead
├── CHNKExta ...（图层等外部数据）
├── CHNKSQLi → 内嵌 SQLite 数据库
│   └── Canvas 表
│       └── CanvasWorkTime   ← 每个画布的累计工作时间（毫秒）
└── CHNKFoot
```

实现上只顺序读取外层区块头，定位 `CHNKSQLi` 后在内存中反序列化 SQLite 并执行只读查询，不需要把数据库解压到磁盘，也不会读取或解码图层像素。

### 统计口径与限制

- Clip Studio Paint **Ver.2.1.0 起**在画布信息中记录工作时间，并将其保存在 `.clip` 中。
- 计时在软件处于后台、长时间无操作、或正在编辑其他画布时暂停，因此它表示 CSP 统计的**累计有效用图时间**，不是文件创建到最后保存的自然时间跨度，也不等同于每一笔的落笔时长。
- 一个文件若包含多个画布记录，会累加所有画布的 `CanvasWorkTime`。
- 数值为 `0` 属于“已记录，0 小时”；`NULL` 或没有记录属于“未记录”，不计入总工时，但仍计入文件总数。
- 复制 `.clip` 会继承原文件的工作时间；CSP 4.1+ 可通过“清除画布工作时间”重置。结果反映的是文件当前保存的累计值。
- 时间图表的时间口径是文件系统的**创建时间**（本地时区），不是最后修改时间。复制文件通常会产生新的创建时间；同磁盘移动通常保留原创建时间。每个文件只归入其创建年份或月份一次，因此各年合计与逐月合计一致；缺少有效创建时间的记录不进入图表。
- 该项目是第三方开源工具，与 CELSYS / Clip Studio Paint 官方无关。

## 快速开始

### 直接运行源码

需要 Python 3.12+（Windows 官方 Python 自带 Tk 和 SQLite）：

```powershell
python main.py
```

程序启动后：

1. 点击 **选择…**，选择包含 `.clip` 的文件夹（会选择所有子文件夹）。
2. 点击 **开始统计**（或按 `F5`）；也可以在路径框直接输入/粘贴路径后按回车。
3. 打开 **时间图表**：在“按年统计 / 按月统计”间切换，按月模式下可选择年份，点击柱子筛选单个年/月。
4. 在“文件明细”中搜索、排序，在“文件夹汇总”中查看占比，点击 **导出 CSV…**（或 `Ctrl+E`）保存明细（含创建时间列）。

也可以把初始文件夹作为参数传入：

```powershell
python main.py "D:\MyArt\2026"
```

### 命令行版本

```powershell
python -m clip_worktime "D:\MyArt\2026"
python -m clip_worktime "D:\MyArt\2026" --csv ".\worktime.csv"
```

不带文件夹参数时，命令行会提示用法并退出。可通过环境变量 `CLIP_WORKTIME_FOLDER` 设置本地默认文件夹。

### 自行打包 Windows 单文件程序

```powershell
python -m pip install pyinstaller pillow
python make_icon.py
pyinstaller --noconfirm --clean --onefile --windowed `
  --name "CLIP工时统计" --icon "assets\app.ico" `
  --add-data "assets;assets" --version-file "version_info.txt" main.py
```

图形版和命令行版入口分别是 `main.py` 和 `cli_entry.py`。发布包未签名，Windows SmartScreen 首次运行可能要求确认“仍要运行”。

## 测试

```powershell
python -W error::ResourceWarning -m unittest discover -s tests -v
```

测试会生成临时合成 `.clip`（外层 CSFCHUNK + 内嵌 SQLite）并覆盖：单值、多画布累加、`NULL`、零值、负数、截断、坏文件、大小写扩展名、递归扫描、汇总、CSV 导出、原始文件只读性，以及创建时间的按年/按月分组、跨年隔离和异常记录处理。GitHub Actions 会在 Windows 和 Ubuntu 的 Python 3.12 上运行这些测试。

## 项目结构

```text
clip_worktime/
├── core.py       # 只读容器解析、工作时间内嵌数据库查询、汇总、CSV 导出
├── gui.py        # Tkinter 桌面界面（明细、文件夹汇总、时间图表）
├── charts.py     # Canvas 交互式柱状图：自适应坐标轴、悬停提示、点击选中
├── cli.py        # 命令行界面
├── __main__.py   # python -m clip_worktime 入口
assets/           # 应用图标
tests/            # 标准库 unittest 测试
main.py           # 图形界面入口（带参数时为命令行）
cli_entry.py      # PyInstaller 命令行入口
make_icon.py      # Pillow 图标生成脚本
version_info.txt  # Windows 可执行文件版本信息
```

## English

A small, read-only Windows/Linux Python tool for CLIP STUDIO PAINT `.clip` projects. It walks the `CSFCHUNK` container, extracts the embedded SQLite metadata in memory, reads `Canvas.CanvasWorkTime` (milliseconds), and presents per-file and per-folder accumulated work time in a Tkinter GUI or CLI, with CSV export. Version 1.1 adds an interactive bar-chart page that groups work time by file creation year or by month within a selected year, with click-to-filter and hover details. It never writes to your artwork files and collects no telemetry. Licensed under MIT.

## License

[MIT](LICENSE)
