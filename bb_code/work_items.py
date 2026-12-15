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
