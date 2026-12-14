from copy import deepcopy
from bb_code.review_flow import answer_prompt, configure_review, incomplete_answer, is_review
from bb_code.agent_results import classify_tools


def test_read_only_questions_vs_implementation():
    assert is_review("How much of the code is reused from previous versions?")
    assert is_review("Review this project")
    assert is_review("Did you set up an admin account?")
    assert not is_review("Review this project and fix the problems")
    assert not is_review("Can you implement login?")


def test_inspection_miss_is_warning_but_permission_or_test_failure_is_not():
    miss = {"tool":"read", "state":{"status":"error", "input":{"filePath":"modern/settings.py"}, "error":"Error: File not found: modern/settings.py"}}
    result = classify_tools([miss], inspection=True)
    assert result["status"] == "completed" and result["tool_errors"] == 0
    assert len(result["inspection_warnings"]) == 1
    assert classify_tools([miss])["status"] == "needs_review"
    denied=deepcopy(miss);denied["state"]["error"]="Permission denied"
    assert classify_tools([denied], inspection=True)["status"] == "needs_review"
    failed_test={"tool":"bash","state":{"status":"completed","input":{"command":"pytest"},"metadata":{"exit":1}}}
    assert classify_tools([failed_test], inspection=True)["status"] == "needs_review"
    unavailable = {"tool":"bash", "state":{"status":"error", "input":{"tool":"bash", "command":"git diff"}, "error":"Model tried to call unavailable tool 'bash'. Available tools: read, glob, grep."}}
    assert classify_tools([unavailable], inspection=True)["status"] == "completed"
    assert classify_tools([unavailable])["status"] == "needs_review"


def test_review_has_bounded_read_only_and_separate_answer_agent():
    config={"agent":{"bb-code":{"prompt":"Inspect"}}}
    configure_review(config)
    assert config["agent"]["bb-code"]["steps"] == 6
    assert config["permission"]["*"] == "deny"
    assert config["permission"]["read"] == "allow"
    assert config["agent"]["bb-answer"]["steps"] == 2
    assert config["agent"]["bb-answer"]["permission"] == {"*":"deny"}
    prompt=answer_prompt("How much reuse?", "Verified handoff", [], "modern/config/settings.py")
    assert "Do not invent a percentage" in prompt
    assert "modern/config/settings.py" in prompt
    assert incomplete_answer("Let me continue exploring by examining more files:")
    assert incomplete_answer("")
    assert not incomplete_answer("The modern runtime is a rewrite; legacy files remain for reference. An exact similarity percentage was not measured.")


def test_unmeasured_reuse_percentage_contradiction():
    from bb_code.review_flow import contradictory_reuse_percentage
    assert contradictory_reuse_percentage("How much code is reused?", "No measured code reuse. Approximately <5% is reused. Exact percentage requires line-level comparison.")
    assert not contradictory_reuse_percentage("How much code is reused?", "It is a fresh implementation; the reuse percentage is unknown.")
    assert not contradictory_reuse_percentage("How much code is reused?", "The comparison measured 5% identical lines.")


def test_inspection_rebases_original_and_historical_source_paths():
    from bb_code.review_flow import inspection_context
    text = inspection_context("Original: /repo\nRead /repo/modern/models.py\nPrevious /repo/.bb/agent-runs/old/worktree/modern/views.py", "/repo", "/isolated")
    assert "/repo" not in text
    assert "/isolated/modern/models.py" in text
    assert "/isolated/modern/views.py" in text
    nested = inspection_context("/repo/modern/a.py\n/repo/.bb/agent-runs/new/worktree/modern/b.py", "/repo", "/repo/.bb/agent-runs/new/worktree")
    assert "worktree/.bb" not in nested
