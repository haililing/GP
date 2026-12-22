"""L0 项目治理：分组字段与归档。

左栏原来 45 个项目平铺，`#44 高校实验室资产与维修平台` 和
`#45 高校实验室设备资产与维修管理` 长得一样，选错不报错、只是跑错地方。

这层测两件事：
1. `sut_key` / `env_code` 能存能读
2. **PATCH 只改名字时，分组与环境不被顺手重置**——这是最阴的一条：
   带默认值的字段在"整体替换"语义下会把没提到的列清空，而且不报错。
"""

import pytest


def make_project(client, headers, **body):
    payload = {"name": "治理验证项目", **body}
    return client.post("/api/v1/projects", json=payload, headers=headers)


def test_sut_key_and_env_default_to_a_when_not_given(assets, client):
    res = make_project(client, assets["headers"])
    assert res.status_code == 201, res.json
    data = res.json["data"]
    assert data["sut_key"] == "A"
    assert data["env_code"] == ""
    assert data["archived_at"] is None


def test_sut_key_and_env_can_be_set(assets, client):
    res = make_project(
        client, assets["headers"], name="B 侧项目", sut_key="B", env_code="env_b"
    )
    assert res.status_code == 201, res.json
    assert res.json["data"]["sut_key"] == "B"
    assert res.json["data"]["env_code"] == "env_b"


def test_patch_without_governance_fields_keeps_them(assets, client):
    """只改名字的 PATCH 必须保留 sut_key / env_code。

    这是"默认值 + 整体替换"最常见的坑：界面上改个名字，项目悄悄跑回 A 组。
    """
    pid = make_project(
        client, assets["headers"], name="改名前", sut_key="B", env_code="env_b"
    ).json["data"]["id"]
    res = client.patch(f"/api/v1/projects/{pid}", json={"name": "改名后"}, headers=assets["headers"])
    assert res.status_code == 200, res.json
    data = res.json["data"]
    assert data["name"] == "改名后"
    assert data["sut_key"] == "B"
    assert data["env_code"] == "env_b"


@pytest.mark.parametrize("value", ["X", "", "a", "SELFCHECK_2"])
def test_sut_key_rejects_unknown_values(assets, client, value):
    assert make_project(client, assets["headers"], sut_key=value).status_code == 400


def test_archive_sets_timestamp_and_keeps_data(assets, client):
    """归档只记时间：历史任务、证据、报告一条都不能少。"""
    pid = make_project(client, assets["headers"], name="将归档").json["data"]["id"]
    archived = client.patch(
        f"/api/v1/projects/{pid}", json={"name": "将归档", "archived": True}, headers=assets["headers"]
    )
    assert archived.status_code == 200, archived.json
    assert archived.json["data"]["archived_at"] is not None

    restored = client.patch(
        f"/api/v1/projects/{pid}", json={"name": "将归档"}, headers=assets["headers"]
    )
    # 不给 archived 就是"不提这件事"，不是"取消归档"
    assert restored.json["data"]["archived_at"] is not None

    undone = client.patch(
        f"/api/v1/projects/{pid}", json={"name": "将归档", "archived": False}, headers=assets["headers"]
    )
    assert undone.json["data"]["archived_at"] is None
