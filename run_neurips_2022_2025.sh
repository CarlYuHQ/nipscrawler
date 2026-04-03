#!/usr/bin/env bash
set -euo pipefail

# ============================================================
# NeurIPS 2022-2025 全量抓取脚本（step1 + step2）
#
# 用法：
#   bash run_neurips_2022_2025.sh
#
# 依赖：
#   - python
#   - playwright 已安装浏览器（python -m playwright install）
#
# 说明：
#   1) 先运行 step1 抓列表（list.txt）
#   2) 再运行 step2 抓 forum 详情页（forum*.html）
# ============================================================

# -----------------------------
# [可调参数] 会议与年份配置
# -----------------------------
# 会议前缀（NeurIPS / ICLR 等）
VENUE_PREFIX="NeurIPS"

# 年份列表（空格分隔）
YEARS=(2022 2023 2024 2025)

# 固定 tab 列表（你指定的四个）
TABS=(
  "tab-accept-oral"
  "tab-accept-spotlight"
  "tab-accept-poster"
  "tab-reject"
)

# -----------------------------
# [可调参数] step1 列表抓取
# -----------------------------
# 输出目录（默认当前脚本目录）
OUTPUT_DIR="."

# 每个 tab 的最大页数：
# 0 = 不限制（全量抓取，推荐）
MAX_PAGES=0

# step1 页面超时（秒）
STEP1_PAGE_TIMEOUT=60

# 是否禁用断点续跑：
# 0 = 启用断点续跑（推荐）
# 1 = 禁用断点续跑
STEP1_DISABLE_RESUME=0

# -----------------------------
# [可调参数] step2 详情抓取
# -----------------------------
# 并发任务数（建议 4~8）
MAX_CONCURRENT=6

# 全局请求并发闸门（建议与 MAX_CONCURRENT 一致）
REQUEST_PARALLEL_LIMIT=6

# 每分钟请求上限（限流保护，避免 429）
RATE_LIMIT=90

# 重试次数
RETRY_TIMES=5

# 指数退避最大等待秒数
MAX_RETRY_DELAY=45

# step2 页面超时（秒）
STEP2_PAGE_TIMEOUT=60

# 是否禁用代理：
# 1 = 禁用代理（本地网络）
# 0 = 启用代理（从 OPENREVIEW_PROXY 环境变量读取）
DISABLE_PROXY=1

# 仅用于测试：每个类别最多抓取 N 条
# 0 = 不限制（全量抓取，推荐）
MAX_TASKS=0

# -----------------------------
# [可调参数] 日志目录
# -----------------------------
LOG_DIR="./logs_neurips_2022_2025"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

mkdir -p "$LOG_DIR"

echo "============================================================"
echo "开始执行 NeurIPS 2022-2025 全量抓取"
echo "脚本目录: $SCRIPT_DIR"
echo "日志目录: $LOG_DIR"
echo "============================================================"

# 组装逗号分隔的 years 和 tabs
YEARS_CSV="$(IFS=,; echo "${YEARS[*]}")"
TABS_CSV="$(IFS=,; echo "${TABS[*]}")"

echo "[1/2] step1: 抓取列表页（list.txt）"
STEP1_CMD=(
  python "./step1.py"
  --output-dir "$OUTPUT_DIR"
  --venue-prefix "$VENUE_PREFIX"
  --years "$YEARS_CSV"
  --tabs "$TABS_CSV"
  --max-pages "$MAX_PAGES"
  --page-timeout "$STEP1_PAGE_TIMEOUT"
)

if [[ "$STEP1_DISABLE_RESUME" -eq 1 ]]; then
  STEP1_CMD+=(--disable-resume)
fi

echo "执行命令: ${STEP1_CMD[*]}"
"${STEP1_CMD[@]}" 2>&1 | tee "$LOG_DIR/step1_list_crawl.log"

echo "[2/2] step2: 抓取 forum 详情页（forum*.html）"
for y in "${YEARS[@]}"; do
  for t in "${TABS[@]}"; do
    DIRPATH="./${VENUE_PREFIX}${y}-${t}"
    MISSING_FILE="${DIRPATH}/list.txt"
    CATEGORY_LOG="$LOG_DIR/step2_${VENUE_PREFIX}${y}_${t}.log"

    if [[ ! -f "$MISSING_FILE" ]]; then
      echo "[SKIP] list.txt 不存在: $MISSING_FILE" | tee -a "$CATEGORY_LOG"
      continue
    fi

    echo "------------------------------------------------------------"
    echo "[RUN ] ${DIRPATH}"
    echo "日志: ${CATEGORY_LOG}"

    STEP2_CMD=(
      python "./step2_use proxy.py"
      --dirpath "$DIRPATH"
      --missing_file "$MISSING_FILE"
      --max-concurrent "$MAX_CONCURRENT"
      --request-parallel-limit "$REQUEST_PARALLEL_LIMIT"
      --rate-limit "$RATE_LIMIT"
      --retry-times "$RETRY_TIMES"
      --max-retry-delay "$MAX_RETRY_DELAY"
      --page-timeout "$STEP2_PAGE_TIMEOUT"
      --max-tasks "$MAX_TASKS"
    )

    if [[ "$DISABLE_PROXY" -eq 1 ]]; then
      STEP2_CMD+=(--disable-proxy)
    fi

    echo "执行命令: ${STEP2_CMD[*]}" | tee -a "$CATEGORY_LOG"
    "${STEP2_CMD[@]}" 2>&1 | tee -a "$CATEGORY_LOG"
  done
done

echo "============================================================"
echo "全部完成。请查看日志目录: $LOG_DIR"
echo "============================================================"

