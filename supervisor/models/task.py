"""Task contract and delivery records."""
from __future__ import annotations

from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field, field_validator


class TaskStatus(str, Enum):
    NOT_STARTED = "NOT_STARTED"
    READY = "READY"
    IN_PROGRESS = "IN_PROGRESS"
    WAITING_FOR_REVIEW = "WAITING_FOR_REVIEW"
    WAITING_FOR_HUMAN = "WAITING_FOR_HUMAN"
    BLOCKED = "BLOCKED"
    COMPLETE = "COMPLETE"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


TERMINAL = {TaskStatus.COMPLETE, TaskStatus.CANCELLED}

# Manual/loop transitions (advance() handles delivery-driven ones separately).
ALLOWED = {
    TaskStatus.NOT_STARTED: {TaskStatus.READY, TaskStatus.IN_PROGRESS, TaskStatus.CANCELLED, TaskStatus.BLOCKED},
    TaskStatus.READY: {TaskStatus.IN_PROGRESS, TaskStatus.BLOCKED, TaskStatus.CANCELLED, TaskStatus.NOT_STARTED},
    TaskStatus.IN_PROGRESS: {TaskStatus.WAITING_FOR_REVIEW, TaskStatus.WAITING_FOR_HUMAN, TaskStatus.BLOCKED,
                             TaskStatus.FAILED, TaskStatus.CANCELLED, TaskStatus.COMPLETE},
    TaskStatus.WAITING_FOR_REVIEW: {TaskStatus.IN_PROGRESS, TaskStatus.WAITING_FOR_HUMAN, TaskStatus.BLOCKED,
                                    TaskStatus.FAILED, TaskStatus.CANCELLED, TaskStatus.COMPLETE},
    TaskStatus.WAITING_FOR_HUMAN: {TaskStatus.IN_PROGRESS, TaskStatus.BLOCKED, TaskStatus.CANCELLED,
                                   TaskStatus.COMPLETE, TaskStatus.FAILED},
    TaskStatus.BLOCKED: {TaskStatus.READY, TaskStatus.IN_PROGRESS, TaskStatus.CANCELLED, TaskStatus.FAILED},
    # BLOCKED is here so hold() can stop a queued retry at the moment it is most needed - just after a failure,
    # before the automatic retry races the owner's own repair.
    TaskStatus.FAILED: {TaskStatus.READY, TaskStatus.IN_PROGRESS, TaskStatus.CANCELLED, TaskStatus.BLOCKED},
    TaskStatus.COMPLETE: set(),
    TaskStatus.CANCELLED: {TaskStatus.NOT_STARTED},
}


class HumanApproval(str, Enum):
    none = "none"
    required = "required"
    gate = "gate"


class Evidence(str, Enum):
    """What a delivery must report to verify: `auto` keeps the pre-2.4.0 rule (a command is required
    exactly when the task declares `tests` and the job ran on a model lane); `commands` requires one on any lane,
    even with no declared `tests`; `review` requires none — the criteria are judged by reading the artifacts."""
    auto = "auto"
    commands = "commands"
    review = "review"


class CostCategory(str, Enum):
    """What a task costs when it runs; routing.yaml `cost_lanes` maps each to a default adapter."""
    deterministic = "deterministic"   # software only (python/process adapters)
    local = "local"                   # a local resource lane (a plugin adapter holding the resource lock)
    claude = "claude"
    codex = "codex"
    human = "human"
    mixed = "mixed"
    paid = "paid"                     # metered API credits (claude_api)


class Attempt(BaseModel):
    """`id`, `model`, `session_id` and `extra` are gone — nothing ever wrote the
    first three, and the fourth was never written either; a reader now takes the model from the job record,
    never from this document. `at` is gone too, renamed to `opened` (closed sits beside it,
    delivery-attempt shape). `model_config` stays `extra: allow` so a document written before this release —
    whose `attempts[]` entries still carry `id`/`at`/`model`/`session_id`/`extra` on disk — still loads; those
    bytes are tolerated, never read back through a declared field."""
    resource: Optional[str] = None      # moved onto the job entry in the migrated shape (`jobs[].resource`)
                                          # — optional so a document already on that shape still parses
    outcome: str = ""
    note: str = ""
    run_dir: Optional[str] = None

    # the delivery-attempt shape the migration writes: additive here, unused until the writer switch
    n: Optional[int] = None
    opened: Optional[str] = None
    closed: Optional[str] = None
    cause: Optional[str] = None
    jobs: list[dict[str, Any]] = Field(default_factory=list)

    model_config = {"extra": "allow"}


class ReviewVerdict(str, Enum):
    ACCEPT = "ACCEPT"
    REVISE = "REVISE"
    REJECT = "REJECT"
    BLOCKED = "BLOCKED"


class ApprovalResponse(str, Enum):
    ACCEPT = "ACCEPT"
    REJECT = "REJECT"
    MODIFY = "MODIFY"
    REDO = "REDO"


class VerificationRecord(BaseModel):
    digest: str
    ok: bool
    at: str
    report: Optional[str] = None       # path to the verification report
    detail: str = ""
    route: Optional[str] = None        # "loop" (the running loop's own ingestion) or "interactive" (a queued
                                         # command applied outside a job's own attempt) -- never "job": a job-tagged
                                         # task.verify is refused before this is ever recorded (see commands.py)
    actor_class: Optional[str] = None  # "owner" (gates.is_owner_actor(actor)) or "other"


class ReviewRecord(BaseModel):
    digest: str
    role: str
    verdict: ReviewVerdict
    at: str
    vendor: Optional[str] = None
    report: Optional[str] = None
    report_sha256: Optional[str] = None    # the report's bytes when the review was recorded (1.10.0); the approval view
                                           # shows its summary/findings only while the file still hashes to this
    findings: list[dict[str, Any]] = Field(default_factory=list)   # the reviewer's own findings (with
                                                                     # findings[].id), kept on the task document
                                                                     # itself so a later review pass can read them
                                                                     # without ever reaching into a run directory
    superseded: bool = False
    superseded_contract_rev: Optional[int] = None   # set only when a judged-field change (tasks._bump_contract_rev)
                                                      # superseded this record, not a later delivery digest: the
                                                      # `contract_rev` the task moved to when it did
    superseded_fields: list[str] = Field(default_factory=list)   # the judged fields that changed, naming what a
                                                                    # reader (packets.prior_round_block) should say
    route: Optional[str] = None        # see VerificationRecord.route
    actor_class: Optional[str] = None  # see VerificationRecord.actor_class


class ApprovalRecord(BaseModel):
    digest: str
    by: str                            # "owner" or an inbox item id
    response: ApprovalResponse         # only ACCEPT counts as approval
    at: str
    note: str = ""
    command_id: Optional[str] = None
    superseded: bool = False
    superseded_contract_rev: Optional[int] = None   # see ReviewRecord.superseded_contract_rev
    superseded_fields: list[str] = Field(default_factory=list)
    route: Optional[str] = None        # see VerificationRecord.route
    actor_class: Optional[str] = None  # see VerificationRecord.actor_class


class Delivery(BaseModel):
    """Everything advance() needs, all bound to the artifact digest of the current delivery."""
    digest: Optional[str] = None
    verification: Optional[VerificationRecord] = None
    reviews: list[ReviewRecord] = Field(default_factory=list)
    approvals: list[ApprovalRecord] = Field(default_factory=list)
    route: Optional[str] = None        # the current delivery's own submitting route; see VerificationRecord.route
    actor_class: Optional[str] = None  # see VerificationRecord.actor_class


EXCLUSIVE = "."          # owned_paths: ["."] — "may touch anything, so nothing else may write meanwhile"


class Needs(BaseModel):
    """What a task's delivery requires: a closed four-key
    vocabulary, every key optional, the whole block optional. An absent block is exactly pre-2.9.0 behaviour on
    every path -- the migration rule this model exists to hold. An unknown key, or a value of the wrong type, is
    refused at validation (RF-27) rather than silently ignored, since the vocabulary is framework-known and
    versioned."""
    duration_min: Optional[int] = None    # the work's expected wall-clock minutes
    network: Optional[bool] = None        # the work must reach a service outside this machine
    resource: Optional[str] = None        # one declared resource this work claims while it runs
    resumable: Optional[bool] = None      # a stop may be resumed from the work's own on-disk state

    model_config = {"extra": "forbid"}

    @field_validator("duration_min", mode="before")
    @classmethod
    def _duration_min(cls, v):
        if v is not None and (isinstance(v, bool) or not isinstance(v, int) or v <= 0):
            raise ValueError("needs.duration_min must be a positive int")
        return v

    @field_validator("network", "resumable", mode="before")
    @classmethod
    def _bool_key(cls, v):
        if v is not None and not isinstance(v, bool):
            raise ValueError("must be a bool")
        return v

    @field_validator("resource", mode="before")
    @classmethod
    def _resource(cls, v):
        if v is not None and (not isinstance(v, str) or not v):
            raise ValueError("needs.resource must be a non-empty string")
        return v


class Check(BaseModel):
    """An executable acceptance check fixed by the task contract. Verification always re-runs every
    check; a worker's reported `tests` are additional evidence and can never replace these."""
    command: str
    timeout_s: Optional[int] = None
    cwd: Optional[str] = None            # must resolve to one of the task's own `test_roots`, or the project root

    model_config = {"extra": "forbid"}


class JobPreflight(BaseModel):
    """`supervisor.preflight`'s own record of one write-time check: `ok` is the
    one `supervisor.gate` reads; `detail['block_digest']` is the job block's own content, `preflight` excluded,
    the moment this result was recorded -- a mismatch against the block now on disk means it changed since, and
    the gate refuses exactly as it would an absent or failed one."""
    ok: bool
    at: str
    template: Optional[str] = None
    probe_digest: Optional[str] = None
    detail: dict[str, Any] = Field(default_factory=dict)

    model_config = {"extra": "forbid"}


class Job(BaseModel):
    """What a lane's `prepare()` reads: the framework-known keys, typed — a wrong
    type is refused the moment a document carrying it is validated. An adapter's own keys beyond these (a
    plugin lane's `workflow`, `base_url`, ...) are not declared here, since this model does not know which
    adapter it belongs to; they are kept (`extra: allow`) and checked separately, against whatever schema the
    adapter declared through `registry.job_schema()` (`tasks.job_schema_problems`) — refused for a declared
    schema's unknown key, only ever warned for one with no schema at all, so a plugin from before this release
    keeps working unchanged."""
    adapter: Optional[str] = None
    template: Optional[str] = None                             # a plan's own writer: a reference, never a command
    params: dict[str, Any] = Field(default_factory=dict)
    argv: Optional[list[str]] = None                            # the owner's own writer only
    fn: Optional[str] = None
    timeout_s: Optional[int] = None
    idle_timeout_s: Optional[int] = None
    retry_on: list[int] = Field(default_factory=list)          # exit codes worth one retry (loop.py's own check)
    stdin_file: Optional[str] = None
    model: Optional[str] = None
    effort: Optional[str] = None
    prompt: Optional[str] = None
    result_kind: Optional[str] = None
    review_round: Optional[int] = None                         # a delivery task whose own deliverable IS a
                                                                 # review (packets.review_round_block reads it;
                                                                 # unset on an ordinary delivery, ignored by every
                                                                 # other reader)
    preflight: Optional[JobPreflight] = None                   # written at the
                                                                 # same time as the rest of the block, never by hand

    model_config = {"extra": "allow"}


class Task(BaseModel):
    id: str
    phase: int
    title: str
    objective: str
    owner_role: str
    depends_on: list[str] = Field(default_factory=list)
    actions: list[str] = Field(default_factory=list)
    artifacts: list[str] = Field(default_factory=list)
    tests: list[str] = Field(default_factory=list)              # prose: what must be true (for the worker and reviewers)
    evidence: Evidence = Evidence.auto                          # must a delivery report a command at all
    checks: list[Check] = Field(default_factory=list)           # executable: what the supervisor re-runs
    test_roots: list[str] = Field(default_factory=list)         # directories a declared command may `cwd` into
    reviewer: list[str] = Field(default_factory=list)
    review_note: Optional[str] = None
    acceptance: str = ""
    escalation: str = "none"
    human_approval: HumanApproval = HumanApproval.none
    approval_note: Optional[str] = None
    cost_category: CostCategory = CostCategory.claude
    status: TaskStatus = TaskStatus.NOT_STARTED
    attempts: list[Attempt] = Field(default_factory=list)      # dispatch attempts only (retry budgets)
    job_seq: int = 0                                           # highest job number allocated; 0 on a task
                                                                 # written before this field existed
    counters: dict[str, Any] = Field(default_factory=dict)     # {attempt, jobs: {<n>: {s,v,r,d}},
                                                                 # task_jobs: {<k>: n}} — tasks.allocate_job's own
                                                                 # block, monotonic, {} on a task with none yet

    history: list[dict[str, Any]] = Field(default_factory=list)  # status changes {at, by, from, to, note, forced?}
    forced: Optional[dict[str, Any]] = None                     # set when the owner forced a status; rendered
    held: Optional[dict[str, Any]] = None                       # an owner Hold's durable identity ({by, at, note});
                                                                 # set only by tasks.hold(), cleared only by the
                                                                 # owner's own later status change -
                                                                 # never inferred from status, history order or an
                                                                 # escalation event's `routed` flag
    needs: Optional[Needs] = None                               # a closed, framework-known declaration
    job: Optional[Job] = None                                   # typed, under a writer rule
    result: Optional[str] = None
    findings_response: list[dict[str, Any]] = Field(default_factory=list)   # the producer's own optional, per-
                                                                               # finding reply {id, status, note?} to
                                                                               # the previous round's own findings —
                                                                               # additive beside `result`, the one
                                                                               # free-text account read when a
                                                                               # finding has none of these
    paths: list[str] = Field(default_factory=list)
    owned_paths: list[str] = Field(default_factory=list)
    priority: int = 0
    delivery: Delivery = Field(default_factory=Delivery)
    created: Optional[str] = None
    updated: Optional[str] = None
    rev: int = 0
    contract_rev: int = 1               # distinct from `rev`, which
                                          # `store.update` bumps on every write (a status change, an attempt entry,
                                          # a note); this moves only when `tasks._bump_contract_rev` sees a
                                          # CONTRACT_FIELDS value actually change — "did the brief move", not
                                          # "did this document move". The job record and the delivery brief state
                                          # the generation they were built from; a review recorded against an
                                          # older one is superseded once a judged-set field changes under it.

    model_config = {"extra": "allow", "use_enum_values": False}

    @field_validator("reviewer", mode="before")
    @classmethod
    def _reviewer_list(cls, v):
        if v is None or v == "none":
            return []
        if isinstance(v, str):
            raise ValueError("reviewer must be a list of role ids")
        return v

    @field_validator("depends_on", mode="before")
    @classmethod
    def _deps(cls, v):
        return v or []

    @field_validator("checks", mode="before")
    @classmethod
    def _checks(cls, v):
        if not v:
            return []
        return [{"command": c} if isinstance(c, str) else c for c in v]

    @field_validator("owned_paths", mode="before")
    @classmethod
    def _owned(cls, v):
        v = v or []
        return [EXCLUSIVE] if EXCLUSIVE in v else v           # exclusive mode subsumes any narrower root

    def exclusive(self) -> bool:
        """Exclusive ownership: the whole working tree, so no other writing job may run concurrently."""
        return EXCLUSIVE in self.owned_paths

    def scoped_paths(self) -> list[str]:
        """owned_paths narrower than the tree — the roots containment is checked against; [] in exclusive mode."""
        return [] if self.exclusive() else list(self.owned_paths)

    def requires_commands(self, model_lane: bool) -> bool:
        """Whether this delivery must report at least one re-run command, from `evidence` and the lane."""
        if self.evidence == Evidence.commands:
            return True
        if self.evidence == Evidence.review:
            return False
        return bool(model_lane and self.tests)          # "auto": the pre-2.4.0 rule, unchanged
