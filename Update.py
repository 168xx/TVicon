#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
工具：下载指定 URL 的 ZIP 文件，解压到本仓库的对应目录
- 支持多个源（配置列表）
- 支持 include 白名单：只解压指定目录下的文件，并提升到目标目录
- 自动剥离 ZIP 内唯一顶层目录
- 排除 .github 目录
- 覆盖已存在的目标目录
"""

import os
import sys
import time
import shutil
import zipfile
import tempfile
from pathlib import Path
from urllib.request import urlopen, Request
from urllib.error import URLError, HTTPError


# ========== 配置区 ==========
REPO_ROOT = Path(__file__).resolve().parent

# 默认配置（可被环境变量覆盖：SOURCES_JSON）
DEFAULT_SOURCES = [
    {
        "name": "CCSH-IPTV",
        "url": "https://github.com/CCSH/IPTV/archive/refs/heads/main.zip",
        "target": "logo",
        "include": ["logo"],
        "exclude": [".github"],
    },
    {
        "name": "myTVlogo",
        "url": "https://github.com/mytv-android/myTVlogo/archive/refs/heads/main.zip",
        "target": "logo",
        "include": ["img"],
        "exclude": [".github"],
    },
]


def load_sources():
    """支持通过环境变量 SOURCES_JSON 覆盖默认配置。"""
    raw = os.environ.get("SOURCES_JSON")
    if not raw:
        return DEFAULT_SOURCES
    import json
    data = json.loads(raw)
    if not isinstance(data, list):
        raise ValueError("SOURCES_JSON 必须是数组")
    return data


# ========== 工具函数 ==========
def download_file(url: str, dest: Path, timeout: int = 60) -> None:
    """下载文件到指定路径，带进度提示。"""
    print(f"  [下载] {url}")
    headers = {"User-Agent": "Mozilla/5.0 (zip-fetcher)"}
    req = Request(url, headers=headers)
    try:
        with urlopen(req, timeout=timeout) as resp:
            total = resp.headers.get("Content-Length")
            total = int(total) if total and total.isdigit() else None
            downloaded = 0
            chunk_size = 64 * 1024
            with open(dest, "wb") as f:
                while True:
                    chunk = resp.read(chunk_size)
                    if not chunk:
                        break
                    f.write(chunk)
                    downloaded += len(chunk)
                    if total:
                        pct = downloaded * 100 / total
                        sys.stdout.write(
                            f"\r  进度: {pct:6.2f}%  ({downloaded}/{total} 字节)"
                        )
                        sys.stdout.flush()
            print()
    except HTTPError as e:
        raise RuntimeError(f"HTTP 错误: {e.code} {e.reason}") from e
    except URLError as e:
        raise RuntimeError(f"网络错误: {e.reason}") from e


def _strip_top_level(names, strip_prefix):
    """剥离 ZIP 内唯一顶层目录，返回相对路径。"""
    rel = (
        names[len(strip_prefix):]
        if strip_prefix and names.startswith(strip_prefix)
        else names
    )
    return rel


def extract_zip(zip_path: Path, target_root: Path, exclude_dirs: set, include_dirs: set) -> None:
    """
    解压 zip 到 target_root。
    - 若 zip 内只有一个顶层目录，则将其内容提升到 target_root 下。
    - 若提供 include_dirs（白名单），则只解压这些目录下的文件，
      并将该目录本身剥离，使其内容直接落到 target_root 下。
    - 排除 exclude_dirs 中指定的目录（任意层级匹配）。
    """
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = zf.namelist()
        if not names:
            raise RuntimeError("ZIP 文件为空")

        # 判断是否所有条目都在同一个顶层目录下
        top_levels = {n.split("/", 1)[0] for n in names if n.strip()}
        strip_prefix = None
        if len(top_levels) == 1:
            candidate = next(iter(top_levels))
            if all(n.startswith(candidate + "/") for n in names if n.strip()):
                strip_prefix = candidate + "/"

        target_root.mkdir(parents=True, exist_ok=True)
        matched = 0

        for info in zf.infolist():
            name = info.filename
            if not name.strip():
                continue

            # 先剥离顶层目录
            rel = _strip_top_level(name, strip_prefix)
            if not rel:
                continue

            parts = Path(rel).parts

            # 排除目录检查
            if any(part in exclude_dirs for part in parts):
                continue

            # include 白名单过滤
            if include_dirs:
                # 找到第一个匹配的 include 目录
                include_idx = None
                for i, part in enumerate(parts):
                    if part in include_dirs:
                        include_idx = i
                        break
                if include_idx is None:
                    continue
                # 剥离到 include 目录之后：include 目录内容直接落到 target_root
                sub_parts = parts[include_idx + 1:]
                if not sub_parts:
                    # 就是 include 目录本身，跳过（目录会在写入文件时自动创建）
                    continue
                rel_final = Path(*sub_parts)
            else:
                rel_final = Path(rel)

            dest = target_root / rel_final
            if info.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, open(dest, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                try:
                    ts = time.mktime(info.date_time + (0, 0, -1))
                    os.utime(dest, (ts, ts))
                except Exception:
                    pass
                matched += 1

        if include_dirs and matched == 0:
            print(f"  [警告] include={include_dirs} 未匹配到任何文件")


def process_source(src: dict) -> None:
    """处理单个源：下载 → 校验 → 解压。"""
    name = src.get("name") or src["target"]
    url = src["url"]
    target_dir = REPO_ROOT / src["target"]
    exclude_dirs = set(src.get("exclude") or [])
    include_dirs = set(src.get("include") or [])

    print("=" * 60)
    print(f"[任务] {name}")
    print(f"  URL     : {url}")
    print(f"  目标目录: {target_dir}")
    print(f"  包含目录: {', '.join(sorted(include_dirs)) or '全部'}")
    print(f"  排除目录: {', '.join(sorted(exclude_dirs)) or '无'}")

    # 清理旧目录（仅当该源负责全部内容时；多源共享同一 target 时需注意）
    # 这里改为：若目标目录不存在则创建；多源共享 target 时保留已有文件，
    # 由 include 内容合并。若希望每次全量覆盖，可改为 rmtree。
    target_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="zip_fetch_") as tmp:
        zip_path = Path(tmp) / "download.zip"
        download_file(url, zip_path)

        if not zipfile.is_zipfile(zip_path):
            raise RuntimeError("下载的文件不是有效的 ZIP 压缩包")

        size = zip_path.stat().st_size
        print(f"  [校验] ZIP 大小: {size} 字节")
        print(f"  [解压] -> {target_dir}")
        extract_zip(zip_path, target_dir, exclude_dirs, include_dirs)

    print(f"  [完成] {name}")


def main() -> int:
    sources = load_sources()
    print(f"仓库根目录: {REPO_ROOT}")
    print(f"任务数量  : {len(sources)}")

    # 两个源共享同一目标目录 logo：先清空一次，避免残留旧文件
    shared_targets = {s["target"] for s in sources}
    for t in shared_targets:
        d = REPO_ROOT / t
        if d.exists():
            print(f"[清理] 删除已存在目录: {d}")
            shutil.rmtree(d)

    failed = []
    for src in sources:
        try:
            process_source(src)
        except Exception as e:
            print(f"[错误] {src.get('name') or src.get('target')}: {e}",
                  file=sys.stderr)
            failed.append((src.get("name") or src.get("target"), str(e)))

    print("=" * 60)
    if failed:
        print("[失败列表]")
        for name, err in failed:
            print(f"  - {name}: {err}")
        return 1

    print("[全部完成]")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n[中断] 用户取消", file=sys.stderr)
        sys.exit(130)
    except Exception as e:
        print(f"\n[错误] {e}", file=sys.stderr)
        sys.exit(1)