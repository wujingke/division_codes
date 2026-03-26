from datetime import datetime, timezone

import pytest

import generate_xzqh_datasets
from xzqh_dataset import generator
from xzqh_dataset.dataset import (
    DivisionRecord,
    flatten_tree,
    normalize_code9,
    normalize_name_path,
    normalize_parent_code6,
    render_mysql_sql,
    render_pgsql_sql,
)


def test_normalize_code9_by_level():
    assert normalize_code9("11", 1) == "110000000"
    assert normalize_code9("1301", 2) == "130100000"
    assert normalize_code9("110101", 3) == "110101000"
    assert normalize_code9("110101001", 4) == "110101001"


def test_normalize_parent_code6():
    assert normalize_parent_code6("000000000000") is None
    assert normalize_parent_code6("110000000000") == "110000"
    assert normalize_parent_code6("130100000000") == "130100"
    assert normalize_parent_code6("110101000000") == "110101"


def test_normalize_name_path_adds_country_prefix():
    assert normalize_name_path("北京市/东城区/东华门街道") == "全国/北京市/东城区/东华门街道"
    assert normalize_name_path("全国/河北省/石家庄市") == "全国/河北省/石家庄市"


def test_flatten_tree_preserves_hierarchy_and_paths():
    captured_at = datetime(2026, 3, 26, 8, 0, tzinfo=timezone.utc)
    tree = {
        "code": "00",
        "name": None,
        "level": 0,
        "type": "",
        "children": [
            {
                "code": "11",
                "name": "北京市",
                "level": 1,
                "type": "直辖市",
                "children": [
                    {
                        "code": "110101",
                        "name": "东城区",
                        "level": 3,
                        "type": "市辖区",
                        "children": [],
                    }
                ],
            },
            {
                "code": "13",
                "name": "河北省",
                "level": 1,
                "type": "省",
                "children": [
                    {
                        "code": "1301",
                        "name": "石家庄市",
                        "level": 2,
                        "type": "地级市",
                        "children": [
                            {
                                "code": "130102",
                                "name": "长安区",
                                "level": 3,
                                "type": "市辖区",
                                "children": [],
                            }
                        ],
                    }
                ],
            },
        ],
    }

    rows = flatten_tree(
        tree,
        version_tag="Xzqh20251231",
        version_date="2025-12-31",
        source_url="https://dmfw.mca.gov.cn/XzqhVersionPublish.html",
        captured_at=captured_at,
    )

    assert [row.code_6 for row in rows] == ["110000", "110101", "130000", "130100", "130102"]

    beijing = rows[0]
    assert beijing.parent_code_6 is None
    assert beijing.parent_code_12 == "000000000000"
    assert beijing.name_path == "全国/北京市"

    dongcheng = rows[1]
    assert dongcheng.parent_code_6 == "110000"
    assert dongcheng.parent_name == "北京市"
    assert dongcheng.name_path == "全国/北京市/东城区"

    shijiazhuang = rows[3]
    assert shijiazhuang.parent_code_6 == "130000"
    assert shijiazhuang.parent_code_12 == "130000000000"
    assert shijiazhuang.name_path == "全国/河北省/石家庄市"


def test_output_paths_do_not_use_admin_prefix():
    paths = generate_xzqh_datasets.build_output_paths("output")

    assert paths["csv"].name == "division_codes.csv"
    assert paths["excel"].name == "division_codes.xlsx"
    assert paths["mysql"].name == "division_codes_mysql.sql"
    assert paths["pgsql"].name == "division_codes_pgsql.sql"
    assert all(not path.name.startswith("admin_") for path in paths.values())


def test_render_sql_uses_stable_schema_and_escaping():
    record = DivisionRecord(
        version_tag="Xzqh20251231",
        version_date="2025-12-31",
        name="测试'街道",
        code_9="110101001",
        code_6="110101",
        level=4,
        parent_code_12="110101000000",
        parent_code_6="110101",
        parent_name="东城区",
        name_path="全国/北京市/东城区/测试'街道",
        type_text="",
        source_url="https://dmfw.mca.gov.cn/XzqhVersionPublish.html",
        captured_at="2026-03-26T08:00:00+00:00",
    )

    mysql_sql = render_mysql_sql([record])
    pgsql_sql = render_pgsql_sql([record])

    assert "CREATE TABLE IF NOT EXISTS admin_division_codes" in mysql_sql
    assert "PRIMARY KEY (version_tag, code_9)" in mysql_sql
    assert "测试''街道" in mysql_sql
    assert "CREATE TABLE IF NOT EXISTS admin_division_codes" in pgsql_sql
    assert "CREATE INDEX IF NOT EXISTS idx_admin_division_codes_code_6" in pgsql_sql
    assert "测试''街道" in pgsql_sql


def test_fetch_tree_can_request_specific_subtree(monkeypatch):
    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"data": {"code": "11", "name": "北京市", "level": 1, "children": []}}

    class FakeSession:
        def __init__(self):
            self.calls = []

        def get(self, url, params, timeout):
            self.calls.append((url, params, timeout))
            return FakeResponse()

    session = FakeSession()
    tree = generator.fetch_tree(session, code="11", max_level=4, timeout=12)

    assert tree["code"] == "11"
    assert session.calls == [
        (
            "https://dmfw.mca.gov.cn/xzqh/getList",
            {"code": "11", "trimCode": "true", "maxLevel": 4},
            12,
        )
    ]


def test_build_fetch_plan_prefers_city_subtrees_but_keeps_municipalities_whole():
    root_tree = {
        "code": "00",
        "name": None,
        "level": 0,
        "children": [
            {
                "code": "11",
                "name": "北京市",
                "level": 1,
                "children": [
                    {"code": "110101", "name": "东城区", "level": 3, "children": []},
                ],
            },
            {
                "code": "13",
                "name": "河北省",
                "level": 1,
                "children": [
                    {"code": "1301", "name": "石家庄市", "level": 2, "children": []},
                    {"code": "139001", "name": "省直辖县级行政区划示例", "level": 3, "children": []},
                ],
            },
        ],
    }

    province_nodes, subtree_codes = generator.build_fetch_plan(root_tree)

    assert [node["code"] for node in province_nodes] == ["11", "13"]
    assert subtree_codes == ["11", "1301", "139001"]


def test_fetch_tree_rate_limit_retries_after_20_seconds(monkeypatch):
    class FakeResponse:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self.payload

    class FakeSession:
        def __init__(self, responses):
            self.responses = responses

        def get(self, *_args, **_kwargs):
            return self.responses.pop(0)

    responses = [
        FakeResponse({"status": 2, "message": "接口调用过于频繁", "data": None}),
        FakeResponse({"data": {"code": "11", "name": "北京市", "level": 1, "children": []}}),
    ]
    sleep_calls = []

    monkeypatch.setattr(generator.time, "sleep", lambda seconds: sleep_calls.append(seconds))

    tree = generator.fetch_tree(FakeSession(responses), code="11", max_level=4)

    assert tree["code"] == "11"
    assert sleep_calls == [20]


def test_fetch_tree_http_500_retries_with_backoff(monkeypatch):
    import requests

    class FakeResponse:
        def __init__(self, payload, status_error=None):
            self.payload = payload
            self.status_error = status_error

        def raise_for_status(self):
            if self.status_error:
                raise self.status_error
            return None

        def json(self):
            return self.payload

    class FakeSession:
        def __init__(self, responses):
            self.responses = responses

        def get(self, *_args, **_kwargs):
            return self.responses.pop(0)

    responses = [
        FakeResponse({}, requests.HTTPError("500 Server Error")),
        FakeResponse({"data": {"code": "4404", "name": "珠海市", "level": 2, "children": []}}),
    ]
    sleep_calls = []

    monkeypatch.setattr(generator.time, "sleep", lambda seconds: sleep_calls.append(seconds))

    tree = generator.fetch_tree(FakeSession(responses), code="4404", max_level=4)

    assert tree["code"] == "4404"
    assert sleep_calls == [2]


def test_fetch_towns_for_county_hits_rate_limit_then_waits_20_seconds(monkeypatch):
    class FakeResponse:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self.payload

    class FakeSession:
        def __init__(self, responses):
            self.responses = responses

        def post(self, *_args, **_kwargs):
            return self.responses.pop(0)

    responses = [
        FakeResponse({"status": 2, "message": "接口调用过于频繁", "data": None, "total": 0}),
        FakeResponse(
            {
                "status": 200,
                "message": "请求成功",
                "total": 2,
                "data": [
                    {
                        "name": "东城区",
                        "code": "110101000",
                        "level": 3,
                        "type": None,
                        "parentCode": "110000000000",
                        "parentName": "北京市",
                        "namePath": "全国/北京市/东城区",
                    },
                    {
                        "name": "东华门街道",
                        "code": "110101001",
                        "level": 4,
                        "type": None,
                        "parentCode": "110101000000",
                        "parentName": "东城区",
                        "namePath": "北京市/东城区/东华门街道",
                    },
                ],
            }
        ),
    ]
    sleep_calls = []

    monkeypatch.setattr(generator, "build_session", lambda: FakeSession(responses))
    monkeypatch.setattr(generator.time, "sleep", lambda seconds: sleep_calls.append(seconds))

    rows = generator.fetch_towns_for_county(
        county_code="110101",
        version_tag="Xzqh20251231",
        version_date="2025-12-31",
        captured_at="2026-03-26T08:00:00+00:00",
    )

    assert sleep_calls == [20]
    assert [row.code_9 for row in rows] == ["110101001"]
    assert rows[0].name_path == "全国/北京市/东城区/东华门街道"
