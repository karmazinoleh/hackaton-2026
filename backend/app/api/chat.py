from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from ..ai.chat import chat_reply
from ..db import get_db
from ..models import ChatMessage, QuickPrompt, User
from ..security.deps import get_current_user

router = APIRouter(prefix="/api/chat", tags=["chat"])


@router.get("/history")
def history(limit: int = 50,
            user: User = Depends(get_current_user), db=Depends(get_db)):
    rows = (db.query(ChatMessage).filter(ChatMessage.user_id == user.id)
            .order_by(ChatMessage.id.desc()).limit(limit).all())
    return [{"role": m.role, "content": m.content, "ts": m.ts,
             "tool_calls": m.tool_calls} for m in reversed(rows)]


class ChatIn(BaseModel):
    text: str


@router.post("/message")
async def message(body: ChatIn, request: Request,
                  user: User = Depends(get_current_user), db=Depends(get_db)):
    rt = request.app.state.rt
    return await chat_reply(db, user, rt, body.text)


# ---------- Quick Prompts (арбітр «в один клік») ----------

@router.get("/prompts")
def prompts(user: User = Depends(get_current_user), db=Depends(get_db)):
    rows = (db.query(QuickPrompt).filter(QuickPrompt.status == "pending")
            .order_by(QuickPrompt.id.desc()).limit(20).all())
    return [{"id": p.id, "question": p.question, "options": p.options,
             "arbitration_id": p.arbitration_id, "fire_at": p.fire_at} for p in rows]


class AnswerIn(BaseModel):
    answer: str


@router.post("/prompts/{prompt_id}/answer")
def answer(prompt_id: int, body: AnswerIn, request: Request,
           user: User = Depends(get_current_user), db=Depends(get_db)):
    rt = request.app.state.rt
    p = db.get(QuickPrompt, prompt_id)
    if not p or p.status != "pending":
        return {"ok": False, "error": "prompt not pending"}
    res = rt.rules.answer_prompt(db, p, body.answer, rt.clock.now())
    rt.hub.broadcast_sync("prompt_answered", {"id": prompt_id, "answer": body.answer})
    return res
