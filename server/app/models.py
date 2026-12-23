"""Request bodies: strict validation, size limits and a best-effort secret filter."""

import re
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

SECRET_PATTERNS = [
    re.compile(p)
    for p in (
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
        r"\bsk-[A-Za-z0-9_\-]{20,}",            # Anthropic / OpenAI style keys
        r"\bgh[pousr]_[A-Za-z0-9]{30,}",        # GitHub tokens
        r"\bgithub_pat_[A-Za-z0-9_]{40,}",
        r"\bAKIA[0-9A-Z]{16}\b",                # AWS access key id
        r"\bAIza[0-9A-Za-z_\-]{35}",            # Google API key
        r"\bxox[abprs]-[A-Za-z0-9\-]{10,}",     # Slack tokens
        r"cbr_[A-Za-z0-9_\-]{40,}",             # this bridge's own tokens
    )
]


def reject_secrets(value: str) -> str:
    if any(p.search(value) for p in SECRET_PATTERNS):
        raise ValueError("looks like it contains a credential; remove it before sending")
    return value


# Control characters, and invisible or direction-changing Unicode that would let a
# message show a human something different from what the receiving model reads.
HIDDEN = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b\u200e\u200f\u2028-\u202e\u2060-\u2069"
    "\ufeff\U000e0000-\U000e007f]"
)


def reject_hidden(value: str) -> str:
    if HIDDEN.search(value):
        raise ValueError("contains control or invisible characters")
    return value


def single_line(value: str) -> str:
    if "\n" in value or "\r" in value:
        raise ValueError("must be a single line")
    return value


def text(max_length: int, min_length: int = 1):
    return Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=min_length, max_length=max_length),
        AfterValidator(reject_hidden),
        AfterValidator(reject_secrets),
    ]


def line(max_length: int):
    return Annotated[text(max_length), AfterValidator(single_line)]


Ident = Annotated[
    str,
    StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:\-]{0,63}$"),
    AfterValidator(reject_secrets),
]
Tag = line(40)


class Write(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: Ident


class MessageIn(Write):
    to: Ident
    body: text(32_768)
    subject: line(200) | None = None
    reply_to: Ident | None = None
    conversation_id: Ident | None = None
    task_id: Ident | None = None


class ContextIn(Write):
    title: line(200)
    content: text(48_000)
    tags: list[Tag] = Field(default_factory=list, max_length=10)
    audience: Ident | None = None
    task_id: Ident | None = None


class TaskIn(Write):
    to: Ident
    title: line(200)
    description: text(24_000)
    constraints: text(4_000) | None = None
    priority: Literal["low", "normal", "high"] = "normal"
    conversation_id: Ident | None = None


class ClaimIn(Write):
    session_id: Ident
    takeover: bool = False


class TaskUpdateIn(Write):
    session_id: Ident
    status: Literal["in_progress", "blocked", "pending", "cancelled"] | None = None
    note: text(8_192) | None = None
    force: bool = False


class TaskCompleteIn(Write):
    session_id: Ident
    result: text(48_000)
    outcome: Literal["completed", "failed"] = "completed"


class StatusIn(Write):
    state: Literal["online", "busy", "idle", "offline"]
    note: text(500) | None = None
