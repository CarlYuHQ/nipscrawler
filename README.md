# nipscrawler

OpenReview 抓取工具，面向 NeurIPS（当前已适配 2022-2025）两阶段流程：

- `step1.py`：抓取会议分组列表页，生成每个类别目录下的 `list.txt` 与分页 HTML。
- `step2_use proxy.py`：根据 `list.txt` 下载每篇论文的 forum 详情页（`forum{id}.html`）。

## 环境准备

```bash
pip install -r requirement.txt
python -m playwright install
```

## 常用命令

### 1) 全量抓取列表（四年 x 四类）

```bash
python step1.py --output-dir . --years 2022,2023,2024,2025 --tabs tab-accept-oral,tab-accept-spotlight,tab-accept-poster,tab-reject --disable-resume --page-timeout 60
```

说明：`step1.py` 已对 2022 的 tab 命名差异做映射（例如 `accepted-papers`）。

### 2) 全量下载 forum 详情页

```bash
python "step2_use proxy.py" --venue-prefix NeurIPS --years 2022,2023,2024,2025 --max-concurrent 6 --request-parallel-limit 6 --rate-limit 90 --retry-times 5 --max-retry-delay 45 --page-timeout 60 --max-tasks 0 --disable-proxy
```

### 3) 生成统计文件

```bash
python generate_neurips_stats.py
```

输出：`neurips_2022_2025_stats.md`

## 断点续跑

- `step1.py`：每个类别目录会写 `checkpoint.json`（除非使用 `--disable-resume`）。
- `step2_use proxy.py`：已存在的 `forum{id}.html` 会自动跳过，因此可随时中断并重跑。

## 注意事项

- 抓取量大时建议保守并发（如 `--max-concurrent 4~8`）并开启 `--rate-limit`。
- 如果使用代理，请通过环境变量 `OPENREVIEW_PROXY` 传入，不要硬编码凭据。

