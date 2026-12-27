import json
from pathlib import Path

from tests.conftest import auth_headers


def block_payload(**overrides):
    return {
        "name": "Safe Median Fill",
        "description": "Fill numeric missing values with column medians.",
        "code": "output_df = df.fillna(df.median(numeric_only=True))",
        "category": "Data Cleaning",
        "tags": ["pandas", "cleaning"],
        "author_name": "Block Author",
        **overrides,
    }


def test_public_blocks_are_shared_and_owner_managed(client, tmp_storage):
    store, _ = tmp_storage
    owner = auth_headers("python-block-owner")
    other_user = auth_headers("python-block-consumer")

    created = client.post("/api/community/blocks", json=block_payload(), headers=owner)
    assert created.status_code == 201
    draft = created.json()
    assert draft["published"] is False
    assert "owner_uid" not in draft
    assert client.get("/api/community/blocks", headers=other_user).json() == []
    assert client.get(f"/api/community/blocks/{draft['id']}", headers=other_user).status_code == 404

    published = client.post(
        f"/api/community/blocks/{draft['id']}/publish",
        json={"published": True},
        headers=owner,
    )
    assert published.status_code == 200
    assert published.json()["published"] is True

    public_list = client.get(
        "/api/community/blocks",
        params={"search": "median", "category": "Data Cleaning"},
        headers=other_user,
    )
    assert public_list.status_code == 200
    assert len(public_list.json()) == 1
    assert "code" not in public_list.json()[0]

    details = client.get(f"/api/community/blocks/{draft['id']}", headers=other_user)
    assert details.status_code == 200
    assert details.json()["code"] == block_payload()["code"]
    assert details.json()["author_name"] == "Block Author"

    use_result = client.post(f"/api/community/blocks/{draft['id']}/use", headers=other_user)
    assert use_result.status_code == 200
    assert use_result.json()["use_count"] == 1
    assert client.put(
        f"/api/community/blocks/{draft['id']}",
        json=block_payload(name="Unauthorized edit"),
        headers=other_user,
    ).status_code == 403

    update = client.put(
        f"/api/community/blocks/{draft['id']}",
        json=block_payload(code="output_df = df.dropna()"),
        headers=owner,
    )
    assert update.status_code == 200
    assert update.json()["version"] == 2

    report = client.post(
        f"/api/community/blocks/{draft['id']}/report",
        json={"reason": "This code needs moderator review."},
        headers=other_user,
    )
    assert report.status_code == 201
    report_file = Path(store.base_dir) / "community_blocks" / f"{draft['id']}.reports.jsonl"
    with report_file.open(encoding="utf-8") as source:
        assert json.loads(source.readline())["reporter_uid"] == "python-block-consumer"

    unpublished = client.post(
        f"/api/community/blocks/{draft['id']}/publish",
        json={"published": False},
        headers=owner,
    )
    assert unpublished.status_code == 200
    assert client.get("/api/community/blocks", headers=other_user).json() == []


def test_invalid_or_unsafe_code_cannot_be_published(client):
    response = client.post(
        "/api/community/blocks",
        json=block_payload(code="import socket\nsocket.socket()"),
        headers=auth_headers("python-block-author"),
    )
    assert response.status_code == 400
    assert response.json()["detail"]["error"] == "Python code validation failed"
