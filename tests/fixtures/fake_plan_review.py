"""Stand-in approver CLI (claude_cli stream-json shape): emits one `result` event carrying a `plan_review`
JSON. FAKE_PLAN_REVIEW_DECISION selects APPROVE | REVISE | OWNER | GARBAGE (no structured result; default
APPROVE). FAKE_PLAN_REVIEW_DECISION_<ROLE> (role upper-cased, from the injected --fake-role flag) overrides it
for that role only, so a plan sent to one role and re-sent to another is expressible in one test."""
import json
import os
import sys

argv = sys.argv[1:]
sid = argv[argv.index("--session-id") + 1] if "--session-id" in argv else "plan-review-session"
role = argv[argv.index("--fake-role") + 1] if "--fake-role" in argv else ""
decision = os.environ.get(f"FAKE_PLAN_REVIEW_DECISION_{role.upper()}") or os.environ.get("FAKE_PLAN_REVIEW_DECISION", "APPROVE")
sys.stdin.read()
if decision == "GARBAGE":
    text = "I looked at the plan and I am not sure what to do."
else:
    findings = [] if decision != "REVISE" else [{"code": "RF-16", "message": "no, correct this"}]
    obj = {"kind": "plan_review", "schema_version": 1, "decision": decision, "findings": findings,
          "summary": f"{role} decides {decision}", "question": "is this safe to run unattended?"}
    text = "Read the plan.\n\n```json\n" + json.dumps(obj) + "\n```"
sys.stdout.write(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": text,
                            "session_id": sid, "duration_ms": 5, "modelUsage": {}, "permission_denials": []}) + "\n")
sys.stdout.flush()
