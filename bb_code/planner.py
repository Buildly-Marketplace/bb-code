from __future__ import annotations

import re
from pathlib import Path

from .model_router import AnthropicClient, OllamaClient, OpenAICompatibleClient
from .utils import plans_path, slugify

ModelClient = OllamaClient | OpenAICompatibleClient | AnthropicClient


MANDATORY_SECTIONS = (
    "Feature Summary",
    "Relevant Files",
    "Implementation Steps",
    "Risks",
    "Test Plan",
    "Documentation Updates",
    "Open Questions",
)

BUILDLY_RULES = (
    "Prefer Python-first solutions.",
    "Prefer Docker-first local setup.",
    "Do not recommend Makefiles.",
    "Use an ops/startup.sh pattern if relevant.",
    "Always include /devdocs updates.",
    "Keep tests minimal but useful.",
)


def build_planning_prompt(task_description: str, context_markdown: str) -> str:
    sections = "\n".join(f"## {section}\n" for section in MANDATORY_SECTIONS)
    rules = "\n".join(f"- {rule}" for rule in BUILDLY_RULES)
    return f"""You are Buildly Code, a safe local-first coding planning assistant.

Create an implementation plan only.

Hard safety constraints:
- Do not edit files.
- Do not propose autonomous execution loops.
- Do not propose background tasks, daemons, schedulers, watchers, or periodic jobs.
- Do not propose remote APIs or cloud services.
- Do not propose git operations.
- Keep the plan suitable for a simple CLI workflow.
- If a task seems to require out-of-scope behavior, call that out under Risks or Open Questions and propose the simplest safe alternative.

Task:
{task_description}

Repository context:
{context_markdown}

Mandatory output format:
- Return Markdown only.
- Use exactly these level-2 headings.
- Do not rename, combine, omit, or replace these headings.
- Put useful content under every heading.

{sections}

Buildly rules:
{rules}

Keep the plan practical, scoped, and suitable for a Python-first local development workflow.
"""


def create_plan(
    repo_root: Path,
    task_description: str,
    context_markdown: str,
    client: ModelClient,
) -> Path:
    prompt = build_planning_prompt(task_description, context_markdown)
    plan_markdown = client.generate(prompt)
    plan_markdown = normalize_plan(plan_markdown)

    target_dir = plans_path(repo_root)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = _unique_plan_path(target_dir, slugify(task_description))
    target.write_text(plan_markdown, encoding="utf-8")
    return target


def normalize_plan(markdown: str) -> str:
    cleaned = _strip_outer_markdown_fence(markdown.strip())
    for section in MANDATORY_SECTIONS:
        if not _has_section(cleaned, section):
            cleaned += f"\n\n## {section}\n\nTBD\n"
    return cleaned.rstrip() + "\n"


def _strip_outer_markdown_fence(markdown: str) -> str:
    match = re.match(r"(?s)^```(?:markdown|md)?\s*\n(.*)\n```\s*$", markdown)
    if match:
        return match.group(1).strip()

    fenced_blocks = re.findall(r"(?s)```(?:markdown|md)?\s*\n(.*?)\n```", markdown)
    for block in fenced_blocks:
        if _has_section(block, "Feature Summary"):
            return block.strip()
    return markdown


def _has_section(markdown: str, section: str) -> bool:
    escaped = re.escape(section)
    patterns = (
        rf"(?im)^#{{1,6}}\s+{escaped}\s*:?\s*$",
        rf"(?im)^\*\*{escaped}\s*:?\*\*\s*$",
        rf"(?im)^__{escaped}\s*:?__\s*$",
    )
    return any(re.search(pattern, markdown) for pattern in patterns)


def build_split_plan(
    repo_root: Path,
    task_description: str,
    context_markdown: str,
    base_url: str,
    timeout_seconds: int = 120,
) -> Path:
    """Run a split-model specialist pipeline and write the merged plan."""
    from .model_router import SpecialistClient

    speed_prompt = (
        "You are a planning assistant. Read the task and repo context. "
        "Return a short JSON object with keys: intent, primary_focus, suggested_focus_files. "
        "Keep it minimal.\n\n"
        f"Task:\n{task_description}\n\n"
        f"Repository context:\n{context_markdown}\n"
    )
    speed_text = SpecialistClient(base_url=base_url, role="speed", timeout_seconds=timeout_seconds).generate(speed_prompt)

    code_prompt = (
        "You are a coding-planning assistant. Given the task, context, and speed summary, "
        "draft a concise list of relevant files and likely implementation steps. "
        "Use bullets only, no headings.\n\n"
        f"Speed summary:\n{speed_text}\n\n"
        f"Task:\n{task_description}\n\n"
        f"Repository context:\n{context_markdown}\n"
    )
    code_text = SpecialistClient(base_url=base_url, role="code", timeout_seconds=timeout_seconds).generate(code_prompt)

    reasoning_prompt = (
        "You are a planning reviewer. Organize the code draft into a concise ordered plan outline. "
        "Return only a numbered step list.\n\n"
        f"Code draft:\n{code_text}\n\n"
        f"Speed summary:\n{speed_text}\n\n"
        f"Task:\n{task_description}\n"
    )
    reasoning_text = SpecialistClient(base_url=base_url, role="reasoning", timeout_seconds=timeout_seconds).generate(reasoning_prompt)

    deep_prompt = (
        "You are a planning reviewer. Given the ordered steps, return only risks and open questions "
        "in two bullet lists titled Risks and Open Questions.\n\n"
        f"Ordered steps:\n{reasoning_text}\n\n"
        f"Task:\n{task_description}\n"
    )
    deep_text = SpecialistClient(base_url=base_url, role="deep_reasoning", timeout_seconds=timeout_seconds).generate(deep_prompt)

    plan_markdown = _assemble_split_plan(task_description, speed_text, code_text, reasoning_text, deep_text)
    plan_markdown = normalize_plan(plan_markdown)

    target_dir = plans_path(repo_root)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = _unique_plan_path(target_dir, slugify(task_description))
    target.write_text(plan_markdown, encoding="utf-8")
    return target


def _assemble_split_plan(
    task_description: str,
    speed_text: str,
    code_text: str,
    reasoning_text: str,
    deep_text: str,
) -> str:
    implementation_steps = _fenced_bullets_to_section("Implementation Steps", reasoning_text)
    relevant_files = _fenced_bullets_to_section("Relevant Files", code_text)
    risks, open_questions = _split_risks_and_open_questions(deep_text)
    return "\n\n".join(
        [
            f"# {task_description}",
            "## Feature Summary\n" + speed_text.strip(),
            "## Relevant Files\n" + relevant_files,
            implementation_steps,
            "## Risks\n" + risks,
            "## Test Plan\nTBD",
            "## Documentation Updates\nTBD",
            "## Open Questions\n" + open_questions,
        ]
    )


def _fenced_bullets_to_section(title: str, text: str) -> str:
    lines = [line for line in text.splitlines() if line.strip()]
    bullets = []
    for line in lines:
        if line.startswith("- "):
            bullets.append(line)
        elif line.startswith(" "):
            bullets.append(line)
        elif line.strip().startswith("- "):
            bullets.append(line.strip())
        if len(bullets) >= 8:
            break
    if not bullets:
        bullets = ["TBD"]
    return f"## {title}\n" + "\n".join(bullets)


def _split_risks_and_open_questions(text: str) -> tuple[str, str]:
    risks: list[str] = []
    open_questions: list[str] = []
    current = risks
    for raw_line in text.splitlines():
        line = raw_line.rstrip("\n")
        lower = line.lower()
        if "open question" in lower:
            current = open_questions
            continue
        if "risk" in lower and line.strip().startswith("- "):
            current = risks
        stripped = line.strip()
        if stripped.startswith("- "):
            current.append(stripped)
    if not risks:
        risks = ["TBD"]
    if not open_questions:
        open_questions = ["TBD"]
    return "\n".join(risks), "\n".join(open_questions)


def _unique_plan_path(directory: Path, slug: str) -> Path:
    candidate = directory / f"{slug}.md"
    if not candidate.exists():
        return candidate

    index = 2
    while True:
        candidate = directory / f"{slug}-{index}.md"
        if not candidate.exists():
            return candidate
        index += 1
