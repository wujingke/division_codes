from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Iterable

SOURCE_PAGE_URL = "https://dmfw.mca.gov.cn/XzqhVersionPublish.html"
TABLE_NAME = "admin_division_codes"
COLUMNS = [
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


@dataclass(slots=True)
class DivisionRecord:
    version_tag: str
    version_date: str
    name: str
    code_9: str
    code_6: str
    level: int
    parent_code_12: str
    parent_code_6: str | None
    parent_name: str | None
    name_path: str
    type_text: str
    source_url: str
    captured_at: str

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


def normalize_code9(raw_code: str, level: int) -> str:
    if level == 1:
        return f"{raw_code[:2]}0000000"
    if level == 2:
        return f"{raw_code[:4]}00000"
    if level == 3:
        return f"{raw_code[:6]}000"
    if level == 4:
        return raw_code[:9]
    raise ValueError(f"不支持的层级: {level}")


def normalize_parent_code6(parent_code_12: str | None) -> str | None:
    if not parent_code_12 or parent_code_12 == "000000000000":
        return None
    return parent_code_12[:6]


def normalize_name_path(name_path: str) -> str:
    if not name_path:
        return "全国"
    if name_path == "全国" or name_path.startswith("全国/"):
        return name_path
    return f"全国/{name_path}"


def _parent_code12(parent_code_9: str | None) -> str:
    if not parent_code_9:
        return "000000000000"
    return f"{parent_code_9}000"


def flatten_tree(
    tree: dict[str, object],
    version_tag: str,
    version_date: str,
    source_url: str = SOURCE_PAGE_URL,
    captured_at: datetime | str | None = None,
) -> list[DivisionRecord]:
    if isinstance(captured_at, datetime):
        captured_at_value = captured_at.isoformat()
    elif isinstance(captured_at, str):
        captured_at_value = captured_at
    else:
        captured_at_value = datetime.utcnow().replace(microsecond=0).isoformat()

    rows: list[DivisionRecord] = []

    def walk(node: dict[str, object], parent: DivisionRecord | None, path_parts: list[str]) -> None:
        level = int(node.get("level", 0))
        if level == 0:
            for child in node.get("children", []) or []:
                walk(child, None, [])
            return

        raw_code = str(node.get("code", ""))
        name = str(node.get("name", ""))
        current_path = [*path_parts, name]
        code_9 = normalize_code9(raw_code, level)
        record = DivisionRecord(
            version_tag=version_tag,
            version_date=version_date,
            name=name,
            code_9=code_9,
            code_6=code_9[:6],
            level=level,
            parent_code_12=_parent_code12(parent.code_9 if parent else None),
            parent_code_6=parent.code_6 if parent else None,
            parent_name=parent.name if parent else None,
            name_path=normalize_name_path("/".join(current_path)),
            type_text=str(node.get("type") or ""),
            source_url=source_url,
            captured_at=captured_at_value,
        )
        rows.append(record)
        for child in node.get("children", []) or []:
            walk(child, record, current_path)

    walk(tree, None, [])
    rows.sort(key=lambda item: (item.code_9, item.level, item.name))
    return rows


def _sql_literal(value: object) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, int):
        return str(value)
    text = str(value).replace("'", "''")
    return f"'{text}'"


def _render_insert_rows(records: Iterable[DivisionRecord], batch_size: int = 500) -> str:
    rows = list(records)
    if not rows:
        return ""

    column_sql = ", ".join(COLUMNS)
    chunks: list[str] = []
    for start in range(0, len(rows), batch_size):
        batch = rows[start : start + batch_size]
        values = []
        for record in batch:
            payload = record.as_dict()
            ordered = ", ".join(_sql_literal(payload[column]) for column in COLUMNS)
            values.append(f"({ordered})")
        chunks.append(
            f"INSERT INTO {TABLE_NAME} ({column_sql}) VALUES\n" + ",\n".join(values) + ";"
        )
    return "\n\n".join(chunks)


def render_mysql_sql(records: Iterable[DivisionRecord]) -> str:
    header = f"""DROP TABLE IF EXISTS {TABLE_NAME};
CREATE TABLE IF NOT EXISTS {TABLE_NAME} (
    version_tag VARCHAR(32) NOT NULL,
    version_date DATE NOT NULL,
    name VARCHAR(128) NOT NULL,
    code_9 CHAR(9) NOT NULL,
    code_6 CHAR(6) NOT NULL,
    level TINYINT NOT NULL,
    parent_code_12 CHAR(12) NOT NULL,
    parent_code_6 CHAR(6) NULL,
    parent_name VARCHAR(128) NULL,
    name_path VARCHAR(512) NOT NULL,
    type_text VARCHAR(64) NOT NULL DEFAULT '',
    source_url VARCHAR(255) NOT NULL,
    captured_at VARCHAR(40) NOT NULL,
    PRIMARY KEY (version_tag, code_9),
    KEY idx_admin_division_codes_code_6 (code_6),
    KEY idx_admin_division_codes_parent_code_6 (parent_code_6),
    KEY idx_admin_division_codes_level (level)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

"""
    return header + _render_insert_rows(records) + "\n"


def render_pgsql_sql(records: Iterable[DivisionRecord]) -> str:
    header = f"""DROP TABLE IF EXISTS {TABLE_NAME};
CREATE TABLE IF NOT EXISTS {TABLE_NAME} (
    version_tag VARCHAR(32) NOT NULL,
    version_date DATE NOT NULL,
    name VARCHAR(128) NOT NULL,
    code_9 CHAR(9) NOT NULL,
    code_6 CHAR(6) NOT NULL,
    level SMALLINT NOT NULL,
    parent_code_12 CHAR(12) NOT NULL,
    parent_code_6 CHAR(6) NULL,
    parent_name VARCHAR(128) NULL,
    name_path VARCHAR(512) NOT NULL,
    type_text VARCHAR(64) NOT NULL DEFAULT '',
    source_url VARCHAR(255) NOT NULL,
    captured_at VARCHAR(40) NOT NULL,
    PRIMARY KEY (version_tag, code_9)
);
CREATE INDEX IF NOT EXISTS idx_admin_division_codes_code_6 ON {TABLE_NAME} (code_6);
CREATE INDEX IF NOT EXISTS idx_admin_division_codes_parent_code_6 ON {TABLE_NAME} (parent_code_6);
CREATE INDEX IF NOT EXISTS idx_admin_division_codes_level ON {TABLE_NAME} (level);

"""
    return header + _render_insert_rows(records) + "\n"
