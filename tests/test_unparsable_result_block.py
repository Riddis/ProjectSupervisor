import pytest
from supervisor._vendor import contract as c
from supervisor.adapters.claude_cli import ClaudeCliAdapter


# One fenced block of the right shape with a single bracket removed near the end,
# so it is a plausible delivery object that json.loads still refuses.
BROKEN_FENCE = (
    "Here is my result.\n"
    "```json\n"
    "{\"kind\": \"delivery\", \"schema_version\": 1, \"status\": \"COMPLETE\",\n"
    " \"artifacts\": [\"a.md\"], \"tests\": [], \"notes\": \"done\", \"decisions\": []\n"
    "```\n"
)
# The exact message json.loads raises for the candidate above (line 2, the end of the object,
# where a closing '}' was expected instead of end of input).
BROKEN_FENCE_MESSAGE = "Expecting ',' delimiter: line 2 column 70 (char 133)"


def test_a_broken_fenced_block_is_named_not_counted_as_zero():
    with pytest.raises(ValueError) as exc:
        c.result_object(BROKEN_FENCE, "delivery")
    message = str(exc.value)
    assert "found" in message.lower() and "could not be parsed" in message.lower()
    assert BROKEN_FENCE_MESSAGE in message


def test_an_answer_with_no_fenced_block_still_reports_zero():
    with pytest.raises(ValueError) as exc:
        c.result_object("nothing here", "delivery")
    assert "found 0" in str(exc.value)


def test_a_non_json_fenced_block_with_no_result_block_still_reports_zero():
    # An ordinary code fence that was never meant to hold a result object (no leading '{') must
    # not be mistaken for a broken delivery block merely because it also fails json.loads.
    text = "Here is the patch.\n```python\nx = {1\nprint(x)\n```\n"
    with pytest.raises(ValueError) as exc:
        c.result_object(text, "delivery")
    assert "found 0" in str(exc.value)
    assert "could not be parsed" not in str(exc.value)


def test_two_identical_blocks_still_pass():
    good = '```json\n{"kind": "delivery", "schema_version": 1, "status": "COMPLETE"}\n```'
    repeated = good + "\n" + good
    assert c.result_object(repeated, "delivery")["status"] == "COMPLETE"


def test_two_different_blocks_of_one_kind_are_still_ambiguous():
    first = '```json\n{"kind": "delivery", "schema_version": 1, "status": "COMPLETE"}\n```'
    second = '```json\n{"kind": "delivery", "schema_version": 1, "status": "PARTIAL"}\n```'
    with pytest.raises(ValueError) as exc:
        c.result_object(first + "\n" + second, "delivery")
    assert "found 2" in str(exc.value)


def test_a_bare_object_is_still_accepted():
    bare = 'answer {"kind": "delivery", "schema_version": 1, "status": "BLOCKED"} end'
    assert c.result_object(bare, "delivery")["status"] == "BLOCKED"


def test_the_quoted_message_stays_within_the_follow_up_prompt_s_budget():
    # Many broken JSON-looking fences ahead of the one that actually matters must not crowd the
    # real diagnosis out of the follow-up prompt's 600-character truncation.
    noise = "\n".join(f'```json\n{{"attempt": {i}\n```' for i in range(20))
    text = noise + "\n" + BROKEN_FENCE
    with pytest.raises(ValueError) as exc:
        c.result_object(text, "delivery")
    message = str(exc.value)
    assert len(message) < 600
    assert BROKEN_FENCE_MESSAGE in message


def test_follow_up_prompt_quotes_the_unparsable_block_sentence(tmp_path, monkeypatch):
    spec = {"run_dir": tmp_path, "result_kind": "delivery", "root": str(tmp_path)}
    try:
        c.result_object(BROKEN_FENCE, "delivery")
        error_text = ""
    except ValueError as exc:
        error_text = str(exc)
    adapter = ClaudeCliAdapter()
    monkeypatch.setattr(adapter, "command", lambda s: ["python", "-c", "pass"])
    monkeypatch.setattr(adapter, "env", lambda s: {})
    import subprocess
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: None)
    adapter.follow_up(spec, "a-session-id", error_text)
    prompt_text = (tmp_path / "followup_prompt.md").read_text(encoding="utf-8")
    assert "could not be parsed" in prompt_text
    assert BROKEN_FENCE_MESSAGE in prompt_text
