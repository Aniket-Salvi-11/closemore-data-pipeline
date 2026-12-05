"""api_models.py -- request bodies of the API, and the answers kept for feedback (split from server.py, unchanged).

AskResponse is part of the RBAC freeze and stays in server.py.
"""

import copilot_rbac as rbac
import session_logger
import threading
import time
from collections import OrderedDict
from pydantic import BaseModel


class HistoryTurn(BaseModel):
    role: str
    content: str


class AskRequest(BaseModel):
    question: str
    history: list[HistoryTurn] = []
    session_id: str | None = None
    client_request_id: str | None = None   # optional: id the browser made for this question, used by POST /stop


class StopRequest(BaseModel):
    client_request_id: str


class DeletedRequest(BaseModel):
    client_request_id: str
    question: str | None = None
    session_id: str | None = None



class FeedbackRequest(BaseModel):
    request_id: str
    rating: str                       # up | down | none (none = the user removed their rating)
    comment: str | None = None
    session_id: str | None = None



_answers = OrderedDict()                 # request_id -> who asked what (for /feedback), bounded
_answers_lock = threading.Lock()
MAX_REMEMBERED_ANSWERS = 5000
_feedback_lock = threading.Lock()


def _meta(question, route, answer):
    """request_id + elapsed_ms for the response; remembers the answer so /feedback can be checked and logged."""
    rec = session_logger.current()
    if rec is None:
        return {}
    user = rbac.request_user()
    with _answers_lock:
        _answers[rec.request_id] = {"user_id": getattr(user, "user_id", None), "role": getattr(user, "role", None),
                                    "session_id": rec.session_id, "question": question, "route": route,
                                    "answer": str(answer or "")[:500], "time": rec.started_iso}
        while len(_answers) > MAX_REMEMBERED_ANSWERS:
            _answers.popitem(last=False)
    return {"request_id": rec.request_id, "elapsed_ms": int((time.time() - rec.started) * 1000)}
