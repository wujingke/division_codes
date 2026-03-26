from __future__ import annotations

import argparse
from pathlib import Path

from xzqh_dataset.generator import (
    DEFAULT_VERSION_DATE,
    DEFAULT_VERSION_TAG,
    DEFAULT_WORKERS,
    OUTPUT_BASENAME,
    build_dataset,
    write_csv,
    write_excel,
    write_metadata,
    write_sql,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="抓取民政部行政区划代码并生成多种数据集")
    parser.add_argument("--output-dir", default="output", help="输出目录")
    parser.add_argument("--version-tag", default=DEFAULT_VERSION_TAG, help="版本标识")
    parser.add_argument("--version-date", default=DEFAULT_VERSION_DATE, help="版本日期")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS, help="并发抓取线程数，默认 1 以避免接口限流")
    return parser.parse_args()


def build_output_paths(output_dir: str | Path) -> dict[str, Path]:
    base = Path(output_dir)
    return {
        "csv": base / "csv" / f"{OUTPUT_BASENAME}.csv",
        "excel": base / "excel" / f"{OUTPUT_BASENAME}.xlsx",
        "mysql": base / "sql" / f"{OUTPUT_BASENAME}_mysql.sql",
        "pgsql": base / "sql" / f"{OUTPUT_BASENAME}_pgsql.sql",
        "meta": base / "meta" / "summary.json",
    }


def main() -> None:
    args = parse_args()
    output_dir = Path(args.output_dir)
    paths = build_output_paths(output_dir)
    records, metadata = build_dataset(
        version_tag=args.version_tag,
        version_date=args.version_date,
        workers=args.workers,
    )

    write_csv(records, paths["csv"])
    write_excel(records, metadata, paths["excel"])
    write_sql(records, output_dir / "sql")
    write_metadata(metadata, paths["meta"])

    print(f"记录数: {len(records)}")
    print(f"CSV: {paths['csv']}")
    print(f"Excel: {paths['excel']}")
    print(f"Meta: {paths['meta']}")


if __name__ == "__main__":
    main()
