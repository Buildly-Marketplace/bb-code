from bb_code.agent_results import classify_tools


def command(command, exit_code, cwd=""):
    return {"tool":"bash", "state":{"status":"completed", "input":{"command":command,"cwd":cwd},
                                     "metadata":{"exit":exit_code}}}


def test_red_green_test_run_recovers_failure():
    result = classify_tools([command("pytest -q", 1), command("pytest -q", 0)])
    assert result["status"] == "completed"
    assert result["historical_tool_errors"] == result["recovered_tool_errors"] == 1
    assert result["tool_errors"] == 0
    assert result["command_results"] == [{"command":"pytest -q", "exit":0, "working_directory":""}]


def test_unrelated_success_cannot_hide_failed_tests():
    result = classify_tools([command("pytest -q", 1), command("git status", 0)])
    assert result["status"] == "needs_review"
    assert result["tool_errors"] == 1


def test_success_in_another_directory_does_not_recover_failure():
    assert classify_tools([command("pytest", 1, "api"), command("pytest", 0, "ui")])["status"] == "needs_review"


def test_new_failure_after_success_needs_review():
    assert classify_tools([command("pytest", 0), command("pytest", 1)])["status"] == "needs_review"


def test_malformed_tool_call_recovers_when_corrected():
    bad = {"tool":"invalid", "state":{"status":"completed", "input":{"tool":"edit"}}}
    fixed = {"tool":"edit", "state":{"status":"completed", "input":{"filePath":"main.py"}}}
    assert classify_tools([bad, fixed])["status"] == "completed"
    assert classify_tools([bad])["status"] == "needs_review"


def test_unknown_command_exit_is_not_claimed_successful():
    assert classify_tools([command("pytest", None)])["status"] == "needs_review"


def test_failure_on_other_file_remains_visible():
    def edit(path, status): return {"tool":"edit", "state":{"status":status, "input":{"filePath":path}}}
    result = classify_tools([edit("a.py","error"),edit("b.py","completed")])
    assert result["status"] == "needs_review"
    assert classify_tools([edit("a.py","error"),edit("a.py","completed")])["status"] == "completed"


def test_repeated_failures_are_not_reported_as_recovered():
    result = classify_tools([command("pytest", 1), command("pytest", 1)])
    assert result["recovered_tool_errors"] == 0
    assert result["historical_tool_errors"] == 2


def test_detects_only_standalone_tool_requests():
    from bb_code.agent_results import unexecuted_calls

    example = '```json\n[{"name":"read","arguments":{"filePath":"calculator.py"}}]\n```'
    assert unexecuted_calls(example)
    assert not unexecuted_calls("Tool example " + example)
    assert not unexecuted_calls('{"name":"read","status":"done"}')
    assert not unexecuted_calls('[]')
