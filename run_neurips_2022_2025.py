#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
NeurIPS 2022-2025 批量抓取入口（Python版，无需bash）

流程：
1) 调用 step1.py 抓列表 list.txt
2) 调用 step2_use proxy.py 抓 forum 详情页

示例：
  python run_neurips_2022_2025.py
  python run_neurips_2022_2025.py --years 2022,2023 --max-concurrent 4 --rate-limit 60
  python run_neurips_2022_2025.py --only-step1
  python run_neurips_2022_2025.py --only-step2 --disable-proxy
"""

import argparse
import os
import subprocess
import sys
from datetime import datetime


def parse_csv(text):
    return [x.strip() for x in text.split(",") if x.strip()]


def ensure_dir(path):
    if not os.path.exists(path):
        os.makedirs(path, exist_ok=True)


def stream_run(cmd, log_path):
    """
    执行命令并将输出同时写入终端和日志文件。
    返回进程退出码。
    """
    ensure_dir(os.path.dirname(log_path))
    with open(log_path, "a", encoding="utf-8") as log_f:
        log_f.write(f"\n\n===== {datetime.now().isoformat()} =====\n")
        log_f.write("CMD: " + " ".join(cmd) + "\n\n")
        log_f.flush()

        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

        assert process.stdout is not None
        for line in process.stdout:
            print(line, end="")
            log_f.write(line)
        process.wait()
        log_f.write(f"\n[EXIT CODE] {process.returncode}\n")
        return process.returncode


def build_step1_cmd(args, script_dir):
    step1 = os.path.join(script_dir, "step1.py")
    cmd = [
        sys.executable,
        step1,
        "--output-dir",
        args.output_dir,
        "--venue-prefix",
        args.venue_prefix,
        "--years",
        args.years,
        "--tabs",
        args.tabs,
        "--max-pages",
        str(args.max_pages),
        "--page-timeout",
        str(args.step1_page_timeout),
    ]
    if args.step1_disable_resume:
        cmd.append("--disable-resume")
    return cmd


def build_step2_cmd(args, script_dir, dirpath, list_path):
    step2 = os.path.join(script_dir, "step2_use proxy.py")
    cmd = [
        sys.executable,
        step2,
        "--dirpath",
        dirpath,
        "--missing_file",
        list_path,
        "--max-concurrent",
        str(args.max_concurrent),
        "--request-parallel-limit",
        str(args.request_parallel_limit),
        "--rate-limit",
        str(args.rate_limit),
        "--retry-times",
        str(args.retry_times),
        "--max-retry-delay",
        str(args.max_retry_delay),
        "--page-timeout",
        str(args.step2_page_timeout),
        "--max-tasks",
        str(args.max_tasks),
    ]
    if args.disable_proxy:
        cmd.append("--disable-proxy")
    return cmd


def main():
    parser = argparse.ArgumentParser(description="NeurIPS 2022-2025 批量抓取（Python版）")

    # 会议与分类参数
    parser.add_argument("--venue-prefix", default="NeurIPS", help="会议前缀，如 NeurIPS")
    parser.add_argument("--years", default="2022,2023,2024,2025", help="年份列表，逗号分隔")
    parser.add_argument(
        "--tabs",
        default="tab-accept-oral,tab-accept-spotlight,tab-accept-poster,tab-reject",
        help="Tab列表，逗号分隔",
    )

    # step1 参数
    parser.add_argument("--output-dir", default=".", help="step1 输出目录")
    parser.add_argument("--max-pages", type=int, default=0, help="step1每tab最大页数，0表示全量")
    parser.add_argument("--step1-page-timeout", type=int, default=60, help="step1页面超时(秒)")
    parser.add_argument("--step1-disable-resume", action="store_true", help="step1禁用断点续跑")

    # step2 参数
    parser.add_argument("--max-concurrent", type=int, default=6, help="step2任务并发")
    parser.add_argument("--request-parallel-limit", type=int, default=6, help="step2全局请求并发闸门")
    parser.add_argument("--rate-limit", type=float, default=90, help="step2每分钟请求上限，<=0表示不限速")
    parser.add_argument("--retry-times", type=int, default=5, help="step2重试次数")
    parser.add_argument("--max-retry-delay", type=float, default=45, help="step2指数退避最大秒数")
    parser.add_argument("--step2-page-timeout", type=int, default=60, help="step2页面超时(秒)")
    parser.add_argument("--max-tasks", type=int, default=0, help="step2每个类别最多任务数，0表示全量")
    parser.add_argument("--disable-proxy", action="store_true", help="step2禁用代理（走本地网络）")

    # 运行控制参数
    parser.add_argument("--only-step1", action="store_true", help="仅执行step1")
    parser.add_argument("--only-step2", action="store_true", help="仅执行step2")
    parser.add_argument("--continue-on-error", action="store_true", help="某个类别失败后继续后续类别")
    parser.add_argument("--log-dir", default="./logs_neurips_2022_2025", help="日志目录")
    args = parser.parse_args()

    if args.only_step1 and args.only_step2:
        print("参数冲突：--only-step1 与 --only-step2 不能同时设置")
        return 2

    script_dir = os.path.dirname(os.path.abspath(__file__))
    os.chdir(script_dir)
    ensure_dir(args.log_dir)

    years = parse_csv(args.years)
    tabs = parse_csv(args.tabs)
    if not years or not tabs:
        print("years 或 tabs 为空，请检查参数")
        return 2

    print("=" * 60)
    print("NeurIPS 批量抓取启动（Python版）")
    print("脚本目录:", script_dir)
    print("日志目录:", os.path.abspath(args.log_dir))
    print("=" * 60)

    # Step1
    if not args.only_step2:
        step1_cmd = build_step1_cmd(args, script_dir)
        step1_log = os.path.join(args.log_dir, "step1_list_crawl.log")
        print("\n[1/2] 执行 step1 列表抓取")
        print("CMD:", " ".join(step1_cmd))
        code = stream_run(step1_cmd, step1_log)
        if code != 0:
            print(f"step1 失败，退出码={code}")
            return code

    # Step2
    if not args.only_step1:
        print("\n[2/2] 执行 step2 forum详情抓取")
        for year in years:
            for tab in tabs:
                dirpath = os.path.join(args.output_dir, f"{args.venue_prefix}{year}-{tab}")
                list_path = os.path.join(dirpath, "list.txt")
                safe_tab = tab.replace("/", "_")
                category_log = os.path.join(args.log_dir, f"step2_{args.venue_prefix}{year}_{safe_tab}.log")

                if not os.path.exists(list_path):
                    msg = f"[SKIP] list 不存在: {list_path}"
                    print(msg)
                    with open(category_log, "a", encoding="utf-8") as f:
                        f.write(msg + "\n")
                    continue

                step2_cmd = build_step2_cmd(args, script_dir, dirpath, list_path)
                print("\n" + "-" * 60)
                print(f"[RUN] {args.venue_prefix}{year}-{tab}")
                print("CMD:", " ".join(step2_cmd))
                code = stream_run(step2_cmd, category_log)
                if code != 0:
                    print(f"[FAIL] {args.venue_prefix}{year}-{tab} 退出码={code}")
                    if not args.continue_on_error:
                        return code

    print("\n全部流程执行完成。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

