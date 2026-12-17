"""Rule-based reply classification with an optional LLM hook.

Classes: interested, later, declined, wrong_person, out_of_office, bounce,
unsubscribe, question, unclear. Low-confidence results go to a human. The classifier
only produces a label; untrusted reply text never triggers tools or changes settings.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from ..core import mailer

CLASSES = (
    "interested", "later", "declined", "wrong_person", "out_of_office",
    "bounce", "unsubscribe", "question", "unclear",
)

_RULES: dict[str, tuple[str, ...]] = {
    "declined": (
        "not interested", "no thanks", "no thank you", "decline", "not a fit",
        "not a good fit", "not this time", "cannot participate", "can't participate",
        "unable to participate", "not able to submit", "pass on this",
        "do not wish to", "don't wish to", "not for me", "not relevant",
    ),
    "wrong_person": (
        "wrong person", "not me", "no longer at", "no longer with", "have moved",
        "has moved", "i retired", "retired", "please contact", "forward this",
        "forwarded your", "not the right person", "left the university",
    ),
    "later": (
        "later", "next month", "next year", "next semester", "in a few weeks",
        "in a couple of weeks", "get back to me", "reach out again", "contact me again",
        "follow up with me", "not right now", "not at the moment", "busy at the moment",
        "after the deadline", "in the future",
    ),
    "interested": (
        "interested", "would like to submit", "would be happy to", "happy to submit",
        "glad to submit", "i will submit", "we will submit", "plan to submit",
        "send me the guidelines", "send the guidelines", "send me the details",
        "please send the submission", "looks great", "sounds good", "yes, please",
    ),
}
_QUESTION_RE = re.compile(r"\?|(?:\b(?:how|what|when|where|which|could you|can you|would you|"
                          r"is there|are there|do you|does the|what is|what are)\b)", re.I)
_OOO_MARKERS = ("out of office", "out of the office", "on leave", "on vacation",
                "annual leave", "maternity leave", "paternity leave", "away from the office",
                "will be back", "limited access to email")


def _clean_body(body: str) -> str:
    return mailer._own_text(body or "") or (body or "")


def _matches(text: str, phrases: tuple[str, ...]) -> list[str]:
    return [phrase for phrase in phrases if phrase in text]


def classify_text(body: str, *, subject: str = "") -> dict[str, Any]:
    own = _clean_body(body)
    lowered = own.lower()
    subject_l = (subject or "").lower()

    # Deterministic, high-confidence classes first.
    if mailer.detect_opt_out(body):
        return {"label": "unsubscribe", "confidence": 0.98, "low_confidence": False,
                "reason": "opt-out rule matched", "signals": ["opt_out_rule"]}
    if any(marker in lowered or marker in subject_l for marker in _OOO_MARKERS):
        return {"label": "out_of_office", "confidence": 0.95, "low_confidence": False,
                "reason": "out-of-office wording", "signals": ["out_of_office"]}
    if (mailer.classify({"subject": subject, "body": body, "from_addr": "", "auto_submitted": ""})
            == "bounce"):
        return {"label": "bounce", "confidence": 0.98, "low_confidence": False,
                "reason": "bounce markers", "signals": ["bounce"]}

    for label in ("declined", "wrong_person", "later", "interested"):
        hits = _matches(lowered, _RULES[label])
        if hits:
            confidence = 0.88 if len(hits) >= 2 or len(hits[0]) > 14 else 0.72
            if label == "interested" and "?" in own:
                confidence = 0.76
            return {"label": label, "confidence": confidence, "low_confidence": confidence < 0.6,
                    "reason": f"matched {len(hits)} phrase(s)", "signals": hits[:5]}

    if _QUESTION_RE.search(own):
        return {"label": "question", "confidence": 0.7, "low_confidence": False,
                "reason": "question wording", "signals": ["?"]}

    if len(lowered.strip()) < 12:
        return {"label": "unclear", "confidence": 0.3, "low_confidence": True,
                "reason": "reply too short to classify", "signals": []}
    # Free text without a known intent is uncertain; a human must read it.
    return {"label": "unclear", "confidence": 0.45, "low_confidence": True,
            "reason": "no rule matched", "signals": []}


def classify_reply(
    body: str,
    *,
    subject: str = "",
    llm: Callable[[str], Any] | None = None,
    low_confidence_threshold: float = 0.6,
) -> dict[str, Any]:
    """Classify one reply. ``llm`` is called only when rules are uncertain."""
    result = classify_text(body, subject=subject)
    if llm is not None and result["confidence"] < low_confidence_threshold:
        try:
            value = llm(_clean_body(body))
            if isinstance(value, dict):
                label = str(value.get("label") or "").strip().lower()
                confidence = float(value.get("confidence") or 0.0)
            else:
                label = str(value or "").strip().lower()
                confidence = 0.75 if label in CLASSES else 0.0
            if label in CLASSES:
                result = {
                    "label": label, "confidence": round(max(0.0, min(1.0, confidence)), 3),
                    "low_confidence": confidence < low_confidence_threshold,
                    "reason": "llm classification", "signals": ["llm"],
                }
        except Exception as exc:  # noqa: BLE001 — LLM failure keeps the rule result
            result["llm_error"] = f"{type(exc).__name__}"
    result["low_confidence"] = bool(
        result.get("low_confidence") or result["confidence"] < low_confidence_threshold
    )
    result["escalate_to_human"] = bool(
        result["low_confidence"] or result["label"] in ("unclear", "question", "interested", "later", "declined")
    )
    result["auto_answer"] = False  # substantive replies are never auto-answered
    return result
