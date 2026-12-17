"""One on-demand work queue. ProductLabs owns issue state."""

from pathlib import Path
from urllib.parse import urlencode

from . import labs, repository


def list_issues(root: Path, offset: int = 0, source: str = "productlabs") -> dict:
    if source == "productlabs":
        cfg = labs.config(root)
        product_id = cfg.get("product_id")
        base_url = cfg["base_url"]

        if not product_id:
            raise ValueError("Link a ProductLabs product to this folder first.")

        response = labs.browse(
            root,
            {"kind": "issues", "product_id": product_id, "offset": offset, "limit": 25},
        )
        items = response.get("items", [])

        # Reject cross-product rows
        filtered_items = [
            item for item in items if item.get("product_id") == product_id
        ]

        next_offset = response.get("next_offset")
        board_url = (
            base_url + "/backlog/board?" + urlencode({"product_filter": product_id})
        )

        return {
            "source": source,
            "items": filtered_items,
            "next_offset": next_offset,
            "board_url": board_url,
        }

    if source == "github":
        if offset != 0:
            raise ValueError("Offset is not supported for GitHub source.")

        issues = repository.github(
            root,
            "issue",
            "list",
            "--state",
            "all",
            "--limit",
            "25",
            "--json",
            "number,title,url,state",
        )
        items = [
            {
                "id": issue["number"],
                "title": issue["title"],
                "url": issue["url"],
                "status": issue["state"],
            }
            for issue in issues
        ]

        return {
            "source": source,
            "items": items,
            "next_offset": None,
            "board_url": None,  # No board URL for GitHub
        }

    raise ValueError(f"Unknown source: {source}")


def compare_github(root: Path, offset: int = 0) -> dict:
    """Compare explicit links on this page only. Never infer or change state."""
    page = list_issues(root, offset)
    developer = list_issues(root, source="github")
    linked = {item["url"].casefold(): item for item in developer["items"]}
    for row in page["items"]:
        match = linked.get((row.get("github_issue_url") or "").casefold())
        row["github"] = match
    seen = {row["github"]["url"] for row in page["items"] if row["github"]}
    page["unmatched_github"] = [
        item for item in developer["items"] if item["url"] not in seen
    ]
    return page


def report_tested_issue(root: Path, *, product_id: str, issue_id: str,
                         expected_status: str, tests_passed: bool, summary: str) -> dict:
    """Explicit operator action. Never called by an agent or on run completion."""
    import json
    from uuid import UUID
    from urllib.request import Request, build_opener
    from urllib.error import HTTPError
    from . import labs_client, labs_oauth

    if not summary.strip() or len(summary) > 10000:
        raise ValueError('Provide a short test report.')
    if tests_passed is not True:
        raise ValueError('Verify the implementation and tests before reporting.')
    cfg = labs.config(root)
    if not product_id or cfg['product_id'] != product_id or cfg['base_url'] not in labs_client.HOSTED:
        raise ValueError('Select the linked ProductLabs project first.')
    if expected_status.lower() not in {'open', 'in_progress', 'new', 'todo', 'backlog'}:
        raise ValueError('Select an active issue.')
    key = str(UUID(issue_id))
    token = labs_oauth.token()
    if not token:
        raise ValueError('Sign in with Buildly first.')

    def read():
        item = labs_client.get_json(cfg['base_url'], token, 'backlog/' + key, {})['data']
        if (item.get('product_uuid') != product_id or
                (item.get('issue_uuid') or item.get('uuid')) != key):
            raise ValueError('Issue does not match the linked product.')
        return item

    if read().get('status') != expected_status:
        raise ValueError('Issue has changed. Refresh it before updating.')
    path = 'issues/' + key + '/comments'

    def confirmed():
        comments = labs_client.get_json(cfg['base_url'], token, path, {})['data']
        return any(row.get('body') == summary for row in comments)

    result = {'id': key, 'reported': True}
    if confirmed():
        return result
    request = Request(cfg['base_url'] + '/api/v1/' + path, method='POST',
                      data=json.dumps({'body': summary}).encode(),
                      headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
    try:
        with build_opener(labs_client.NoRedirect()).open(request, timeout=12):
            pass
    except HTTPError as exc:
        raise ValueError(f'ProductLabs rejected the update (HTTP {exc.code}).') from None
    except OSError:
        raise ValueError('Update outcome unknown. Refresh the issue before retrying.') from None
    if not confirmed():
        raise ValueError('ProductLabs did not confirm the report.')
    return result
