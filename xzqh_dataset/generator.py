from __future__ import annotations

import csv
import json
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import requests
from openpyxl import Workbook

from .dataset import (
    DivisionRecord,
    SOURCE_PAGE_URL,
    flatten_tree,
    normalize_name_path,
    render_mysql_sql,
    render_pgsql_sql,
)

BASE_URL = "https://dmfw.mca.gov.cn"
TREE_ENDPOINT = f"{BASE_URL}/xzqh/getList"
CODE_LIST_ENDPOINT = f"{BASE_URL}/xzqh/getCodeList"
DEFAULT_VERSION_TAG = "Xzqh20251231"
DEFAULT_VERSION_DATE = "2025-12-31"
DEFAULT_WORKERS = 1
OUTPUT_BASENAME = "division_codes"
RATE_LIMIT_STATUS = 2
RATE_LIMIT_BACKOFF_SECONDS = 20
CSV_HEADERS = [
    "version_tag",
    "version_date",
    "name",
    "code_9",
    "code_6",
    "level",
    "parent_code_12",
    "parent_code_6",
    "parent_name",
    "name_path",
    "type_text",
    "source_url",
    "captured_at",
]


def build_session() -> requests.Session:
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": "Mozilla/5.0 (compatible; xzqh-dataset/1.0)",
            "Referer": SOURCE_PAGE_URL,
        }
    )
    return session


def fetch_tree(
    session: requests.Session,
    code: str = "0",
    max_level: int = 3,
    timeout: int = 60,
    retries: int = 5,
) -> dict[str, object]:
    params = {"code": code, "trimCode": "true", "maxLevel": max_level}
    for attempt in range(1, retries + 1):
        try:
            response = session.get(TREE_ENDPOINT, params=params, timeout=timeout)
            response.raise_for_status()
            payload = response.json()
            status = int(payload.get("status", 200))
            if status == RATE_LIMIT_STATUS:
                raise RuntimeError("行政区划树接口调用过于频繁")
            data = payload.get("data")
            if data is None:
                raise RuntimeError(f"行政区划树接口返回空数据: {payload}")
            return data
        except Exception as exc:
            if attempt == retries:
                raise
            wait_seconds = RATE_LIMIT_BACKOFF_SECONDS if "过于频繁" in str(exc) else min(2**attempt, 8)
            time.sleep(wait_seconds)
    raise RuntimeError("行政区划树接口重试后仍失败")


def _town_records_from_payload(
    payload: dict[str, object],
    version_tag: str,
    version_date: str,
    captured_at: str,
) -> list[DivisionRecord]:
    rows: list[DivisionRecord] = []
    for item in payload.get("data", []) or []:
        if int(item.get("level", 0)) != 4:
            continue
        code_9 = str(item.get("code", ""))[:9]
        parent_code_12 = str(item.get("parentCode") or "")
        rows.append(
            DivisionRecord(
                version_tag=version_tag,
                version_date=version_date,
                name=str(item.get("name") or ""),
                code_9=code_9,
                code_6=code_9[:6],
                level=4,
                parent_code_12=parent_code_12,
                parent_code_6=parent_code_12[:6] if parent_code_12 and parent_code_12 != "000000000000" else None,
                parent_name=str(item.get("parentName") or ""),
                name_path=normalize_name_path(str(item.get("namePath") or "")),
                type_text=str(item.get("type") or ""),
                source_url=SOURCE_PAGE_URL,
                captured_at=captured_at,
            )
        )
    return rows


def fetch_towns_for_county(
    county_code: str,
    version_tag: str,
    version_date: str,
    captured_at: str,
    timeout: int = 30,
    page_size: int = 500,
    retries: int = 5,
    session: requests.Session | None = None,
) -> list[DivisionRecord]:
    current_session = session or build_session()
    params = {
        "parentCode": "",
        "placeCode": county_code,
        "title": "",
        "tableName": version_tag,
        "type": "",
        "pageNum": 1,
        "pageSize": page_size,
    }
    for attempt in range(1, retries + 1):
        try:
            response = current_session.post(CODE_LIST_ENDPOINT, data=params, timeout=timeout)
            response.raise_for_status()
            payload = response.json()
            status = int(payload.get("status", 500))
            if status == RATE_LIMIT_STATUS:
                raise RuntimeError("接口调用过于频繁")
            if status != 200:
                raise RuntimeError(f"接口返回异常: {payload}")
            rows = _town_records_from_payload(payload, version_tag, version_date, captured_at)
            total = int(payload.get("total", len(payload.get("data", []))))
            if total <= len(payload.get("data", [])):
                return rows

            extra_rows: list[DivisionRecord] = []
            total_pages = (total + page_size - 1) // page_size
            for page_num in range(2, total_pages + 1):
                params["pageNum"] = page_num
                next_response = current_session.post(CODE_LIST_ENDPOINT, data=params, timeout=timeout)
                next_response.raise_for_status()
                next_payload = next_response.json()
                next_status = int(next_payload.get("status", 500))
                if next_status == RATE_LIMIT_STATUS:
                    raise RuntimeError("接口调用过于频繁")
                if next_status != 200:
                    raise RuntimeError(f"接口返回异常: {next_payload}")
                extra_rows.extend(
                    _town_records_from_payload(next_payload, version_tag, version_date, captured_at)
                )
            return rows + extra_rows
        except Exception as exc:
            if attempt == retries:
                raise
            wait_seconds = RATE_LIMIT_BACKOFF_SECONDS if "过于频繁" in str(exc) else min(2**attempt, 8)
            time.sleep(wait_seconds)
    return []


def build_fetch_plan(root_tree: dict[str, object]) -> tuple[list[dict[str, object]], list[str]]:
    province_nodes = list(root_tree.get("children", []) or [])
    subtree_codes: list[str] = []
    for province in province_nodes:
        children = list(province.get("children", []) or [])
        has_city_level = any(int(child.get("level", 0)) == 2 for child in children)
        if has_city_level:
            for child in children:
                if int(child.get("level", 0)) in (2, 3):
                    subtree_codes.append(str(child.get("code")))
        else:
            subtree_codes.append(str(province.get("code")))
    return province_nodes, subtree_codes


def build_dataset(
    version_tag: str = DEFAULT_VERSION_TAG,
    version_date: str = DEFAULT_VERSION_DATE,
    workers: int = DEFAULT_WORKERS,
) -> tuple[list[DivisionRecord], dict[str, object]]:
    del workers
    session = build_session()
    captured_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    root_tree = fetch_tree(session, code="0", max_level=3)
    province_nodes, subtree_codes = build_fetch_plan(root_tree)

    province_tree = {"code": "00", "name": None, "level": 0, "children": []}
    for node in province_nodes:
        province_tree["children"].append(
            {
                "code": node.get("code"),
                "name": node.get("name"),
                "level": node.get("level"),
                "type": node.get("type"),
                "children": [],
            }
        )

    all_rows = flatten_tree(
        province_tree,
        version_tag=version_tag,
        version_date=version_date,
        captured_at=captured_at,
    )

    total_targets = len(subtree_codes)
    print(f"开始抓取子树，共 {total_targets} 个目标节点", flush=True)
    for index, subtree_code in enumerate(subtree_codes, start=1):
        subtree = fetch_tree(session, code=subtree_code, max_level=4)
        all_rows.extend(
            flatten_tree(
                subtree,
                version_tag=version_tag,
                version_date=version_date,
                captured_at=captured_at,
            )
        )
        print(f"已完成 {index}/{total_targets} 个目标节点：{subtree_code}", flush=True)

    deduped: dict[tuple[str, str], DivisionRecord] = {}
    for row in all_rows:
        key = (row.version_tag, row.code_9)
        existing = deduped.get(key)
        if existing is None:
            deduped[key] = row
            continue
        if not existing.type_text and row.type_text:
            existing.type_text = row.type_text
        if existing.level == row.level and len(row.name_path) > len(existing.name_path):
            existing.name_path = row.name_path
        if existing.parent_name in (None, "") and row.parent_name:
            existing.parent_name = row.parent_name
        if existing.parent_code_6 in (None, "") and row.parent_code_6:
            existing.parent_code_6 = row.parent_code_6
        if existing.parent_code_12 == "000000000000" and row.parent_code_12 != "000000000000":
            existing.parent_code_12 = row.parent_code_12

    all_rows = sorted(deduped.values(), key=lambda item: (item.code_9, item.level, item.name))
    level_counter = Counter(item.level for item in all_rows)
    metadata = {
        "source_url": SOURCE_PAGE_URL,
        "version_tag": version_tag,
        "version_date": version_date,
        "captured_at": captured_at,
        "province_count": level_counter.get(1, 0),
        "city_count": level_counter.get(2, 0),
        "county_count": level_counter.get(3, 0),
        "town_count": level_counter.get(4, 0),
        "total_count": len(all_rows),
    }
    return all_rows, metadata


def write_csv(records: list[DivisionRecord], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_HEADERS)
        writer.writeheader()
        for record in records:
            writer.writerow(asdict(record))


def write_excel(records: list[DivisionRecord], metadata: dict[str, object], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "admin_division_codes"
    sheet.append(CSV_HEADERS)
    for record in records:
        sheet.append([getattr(record, column) for column in CSV_HEADERS])

    meta_sheet = workbook.create_sheet("meta")
    meta_sheet.append(["key", "value"])
    for key, value in metadata.items():
        if isinstance(value, (dict, list)):
            meta_sheet.append([key, json.dumps(value, ensure_ascii=False)])
        else:
            meta_sheet.append([key, value])

    workbook.save(path)


def write_sql(records: list[DivisionRecord], output_dir: Path) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    mysql_path = output_dir / f"{OUTPUT_BASENAME}_mysql.sql"
    pgsql_path = output_dir / f"{OUTPUT_BASENAME}_pgsql.sql"
    mysql_path.write_text(render_mysql_sql(records), encoding="utf-8")
    pgsql_path.write_text(render_pgsql_sql(records), encoding="utf-8")
    return {"mysql": mysql_path, "pgsql": pgsql_path}


def write_metadata(metadata: dict[str, object], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
