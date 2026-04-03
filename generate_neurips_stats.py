#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生成 NeurIPS 2022-2025 统计 Markdown 文件。

默认行为：
- 扫描当前脚本目录下形如 NeurIPS2025-tab-accept-oral 的目录
- 统计 list.txt 行数、唯一 forum id 数、forum*.html 数
- 输出到 neurips_2022_2025_stats.md
"""

import argparse
import json
import os
import re
from collections import defaultdict


def parse_forum_id(url: str) -> str:
    if "/forum?id=" in url:
        return url.split("/forum?id=")[-1].strip()
    return ""


def stat_one_category(base_dir: str, folder: str):
    year_match = re.match(r"^NeurIPS(202[2-5])-tab-", folder)
    if not year_match:
        return None

    year = year_match.group(1)
    category = folder.split(f"NeurIPS{year}-", 1)[1]
    folder_path = os.path.join(base_dir, folder)
    list_path = os.path.join(folder_path, "list.txt")

    list_lines = 0
    ids = []
    if os.path.exists(list_path):
        with open(list_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                list_lines += 1
                try:
                    data = json.loads(line)
                except Exception:
                    continue

                if isinstance(data, list) and len(data) >= 2 and isinstance(data[1], list):
                    for u in data[1]:
                        if isinstance(u, str):
                            fid = parse_forum_id(u)
                            if fid:
                                ids.append(fid)
                                break

    unique_papers = len(set(ids))
    forum_html = 0
    if os.path.isdir(folder_path):
        for name in os.listdir(folder_path):
            if name.startswith("forum") and name.endswith(".html"):
                forum_html += 1

    return year, category, list_lines, unique_papers, forum_html


def build_markdown(rows):
    md = []
    md.append("# NeurIPS 2022-2025 抓取统计")
    md.append("")
    md.append("| year | category | list_lines | unique_papers | forum_html |")
    md.append("| --- | --- | ---: | ---: | ---: |")
    for y, c, l, u, f in rows:
        md.append(f"| {y} | {c} | {l} | {u} | {f} |")

    yearly = defaultdict(lambda: [0, 0, 0])
    for y, _, l, u, f in rows:
        yearly[y][0] += l
        yearly[y][1] += u
        yearly[y][2] += f

    md.append("")
    md.append("| year | total_list_lines | total_unique_papers | total_forum_html |")
    md.append("| --- | ---: | ---: | ---: |")
    for y in sorted(yearly.keys()):
        l, u, f = yearly[y]
        md.append(f"| {y} | {l} | {u} | {f} |")
    md.append("")
    return "\n".join(md)


def main():
    parser = argparse.ArgumentParser(description="生成 NeurIPS 2022-2025 抓取统计 Markdown")
    parser.add_argument(
        "--base-dir",
        default=os.path.dirname(os.path.abspath(__file__)),
        help="待统计根目录（默认当前脚本目录）",
    )
    parser.add_argument(
        "--output",
        default="neurips_2022_2025_stats.md",
        help="输出 Markdown 文件名或绝对路径",
    )
    args = parser.parse_args()

    base_dir = os.path.abspath(args.base_dir)
    output_path = args.output if os.path.isabs(args.output) else os.path.join(base_dir, args.output)

    rows = []
    for folder in sorted(os.listdir(base_dir)):
        if not os.path.isdir(os.path.join(base_dir, folder)):
            continue
        stat = stat_one_category(base_dir, folder)
        if stat:
            rows.append(stat)

    content = build_markdown(rows)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(content)

    print(f"saved: {output_path}")
    print(f"categories: {len(rows)}")


if __name__ == "__main__":
    main()

