from pathlib import Path
from unittest.mock import MagicMock

import pytest

from bb_code.work_items import list_issues


def test_list_issues_default_source(monkeypatch):
    monkeypatch.setattr(
        "bb_code.work_items.repository.github",
        lambda *a: pytest.fail("unexpected GitHub access"),
    )
    mock_config = MagicMock(
        return_value={"product_id": "123", "base_url": "https://example.com"}
    )
    monkeypatch.setattr("bb_code.work_items.labs.config", mock_config)

    mock_browse = MagicMock(
        return_value={
            "items": [{"product_id": "123", "id": 1, "title": "Issue 1"}],
            "next_offset": 10,
        }
    )
    monkeypatch.setattr("bb_code.work_items.labs.browse", mock_browse)

    result = list_issues(Path("/path/to/root"))

    assert result["source"] == "productlabs"
    assert result["items"] == [{"product_id": "123", "id": 1, "title": "Issue 1"}]
    assert result["next_offset"] == 10
    assert result["board_url"] == "https://example.com/backlog/board?product_filter=123"


def test_list_issues_explicit_github_source(monkeypatch):
    monkeypatch.setattr(
        "bb_code.work_items.labs.config",
        lambda *a: pytest.fail("unexpected ProductLabs access"),
    )
    mock_github = MagicMock(
        return_value=[
            {
                "number": 1,
                "title": "Issue 1",
                "url": "https://github.com/issue/1",
                "state": "open",
            }
        ]
    )
    monkeypatch.setattr("bb_code.work_items.repository.github", mock_github)

    result = list_issues(Path("/path/to/root"), source="github")

    assert result["source"] == "github"
    assert result["items"] == [
        {
            "id": 1,
            "title": "Issue 1",
            "url": "https://github.com/issue/1",
            "status": "open",
        }
    ]
    assert result["next_offset"] is None
    assert result["board_url"] is None


def test_list_issues_cross_product_rejection(monkeypatch):
    monkeypatch.setattr(
        "bb_code.work_items.repository.github",
        lambda *a: pytest.fail("unexpected GitHub access"),
    )
    mock_config = MagicMock(
        return_value={"product_id": "123", "base_url": "https://example.com"}
    )
    monkeypatch.setattr("bb_code.work_items.labs.config", mock_config)

    mock_browse = MagicMock(
        return_value={
            "items": [{"product_id": "456", "id": 1, "title": "Issue 1"}],
            "next_offset": 10,
        }
    )
    monkeypatch.setattr("bb_code.work_items.labs.browse", mock_browse)

    result = list_issues(Path("/path/to/root"))

    assert result["items"] == []


def test_list_issues_missing_product_id(monkeypatch):
    monkeypatch.setattr(
        "bb_code.work_items.repository.github",
        lambda *a: pytest.fail("unexpected GitHub access"),
    )
    mock_config = MagicMock(return_value={"base_url": "https://example.com"})
    monkeypatch.setattr("bb_code.work_items.labs.config", mock_config)

    with pytest.raises(ValueError, match="Link a ProductLabs product"):
        list_issues(Path("/path/to/root"))


def test_list_issues_github_offset_not_supported():
    with pytest.raises(ValueError, match="Offset is not supported for GitHub source."):
        list_issues(Path("/path/to/root"), offset=1, source="github")


def test_list_issues_unknown_source():
    with pytest.raises(ValueError, match="Unknown source: invalid_source"):
        list_issues(Path("/path/to/root"), source="invalid_source")


def test_explicit_comparison_does_not_match_by_title(tmp_path, monkeypatch):
    from bb_code import work_items

    url = "https://github.com/Org/project/issues/7"

    def rows(root, offset=0, source="productlabs"):
        if source == "github":
            return {
                "items": [
                    {"url": url, "title": "Same", "status": "CLOSED"},
                    {"url": url + "0", "title": "Same"},
                ]
            }
        return {
            "items": [
                {"title": "Same", "status": "Review", "github_issue_url": url.lower()},
                {"title": "Same"},
            ]
        }

    monkeypatch.setattr(work_items, "list_issues", rows)
    data = work_items.compare_github(tmp_path)
    assert data["items"][0]["status"] == "Review"
    assert data["items"][0]["github"]["status"] == "CLOSED"
    assert data["items"][1]["github"] is None
    assert [i["url"] for i in data["unmatched_github"]] == [url + "0"]


def test_productlabs_default_and_cross_product_filter(monkeypatch, tmp_path):
    from bb_code import labs, labs_client

    monkeypatch.setenv("BB_CODE_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("LABS_BASE_URL", raising=False)
    assert labs._read()["base_url"] == "https://productlabs.app"
    url = "https://github.com/Org/project.name/issues/2"
    monkeypatch.setattr(
        labs_client,
        "get_json",
        lambda *a: {
            "data": [
                {
                    "item_type": "issue",
                    "type": "defect",
                    "id": "good",
                    "product_uuid": "a",
                    "metadata": {"github_issue_url": url},
                },
                {"type": "issue", "id": "bad", "product_uuid": "b"},
            ]
        },
    )
    rows = labs_client.fetch("https://productlabs.app", "test", "issues", "a")["items"]
    assert [row["id"] for row in rows] == ["good"]
    assert rows[0]["github_issue_url"] == url


@pytest.mark.parametrize(
    "bad",
    [
        None,
        {},
        "https://github.com/Org/tool/issues/0",
        "https://github.com/Org/tool/issues/1?token=abc",
        "https://github.com/Org/tool/issues/1\n",
        "javascript:alert(1)",
        "https://github.com.evil.example/Org/project/issues/2",
    ],
)
def test_invalid_links_are_not_rendered(bad):
    from bb_code.labs_client import github_issue_link

    assert github_issue_link({"github_issue_url": bad, "metadata": "{invalid"}) is None


def test_report_linked_issue_only_after_verification(monkeypatch, tmp_path):
    from bb_code import labs, labs_client, labs_oauth, work_items
    from urllib import request
    issue = 'bababa00-1234-1234-1234-123456789abc'
    row = dict(product_uuid='p1', issue_uuid=issue, status='open')
    monkeypatch.setattr(labs, 'config', lambda root: dict(product_id='p1', base_url=labs_oauth.ISSUER))
    monkeypatch.setattr(labs_oauth, 'token', lambda: 'fixture')
    comments = []
    monkeypatch.setattr(labs_client, 'get_json', lambda base, token, path, params:
                        {'data': comments if path.endswith('/comments') else row})
    opener = MagicMock()
    monkeypatch.setattr(request, 'build_opener', lambda *args: opener)
    def resolve(passed):
        return work_items.report_tested_issue(tmp_path, summary="Tests passed", product_id='p1', issue_id=issue,
                                               expected_status='open', tests_passed=passed)
    with pytest.raises(ValueError, match='tests'):
        resolve(False)
    row['product_uuid'] = 'p2'
    with pytest.raises(ValueError, match='linked product'):
        resolve(True)
    row.update(product_uuid='p1', status='closed')
    with pytest.raises(ValueError, match='changed'):
        resolve(True)
    opener.open.assert_not_called()
    row['status'] = 'open'
    with pytest.raises(ValueError, match='confirm'):
        resolve(True)
    def update(req, timeout):
        import json
        assert req.get_method() == 'POST' and req.full_url.endswith('/issues/' + issue + '/comments')
        assert json.loads(req.data) == {'body': 'Tests passed'}
        comments.append(json.loads(req.data))
        return MagicMock()
    opener.open.side_effect = update
    assert resolve(True) == {'id': issue, 'reported': True}
    opener.open.reset_mock()
    assert resolve(True)['reported']
    opener.open.assert_not_called()
