"""Exercise the approval flow without an ERP service or a paid model call."""

import asyncio
import os

import httpx
from langchain.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.outputs import ChatGeneration, ChatResult

from day28 import agent
from day28.approval import verify_approval


class ApprovalModel(BaseChatModel):
    @property
    def _llm_type(self):
        return "approval-test"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if isinstance(messages[-1], ToolMessage):
            message = AIMessage(content=messages[-1].content)
        else:
            human = next(m for m in reversed(messages) if isinstance(m, HumanMessage))
            reason = "mo rong" if "mo rong" in human.content else "du phong"
            message = AIMessage(
                content="",
                tool_calls=[{
                    "id": "credit-test", "name": "create_credit_request",
                    "args": {"account_id": "C-1234", "requested_vnd": 200_000_000, "reason": reason},
                }],
            )
        return ChatResult(generations=[ChatGeneration(message=message)])


async def main():
    rows = {}
    attempts = []

    async def fake_mcp(name, args, user_token, key_name, approval):
        assert name == "create_credit_request"
        verify_approval(approval, "analyst", args, os.environ["APPROVAL_SECRET"])
        key = args["idempotency_key"]
        attempts.append(key)
        row = rows.setdefault(key, f"R-{len(rows) + 1}")
        return {"request_id": row, "status": "submitted"}

    os.environ["MCP_ENABLED"] = "true"
    agent.mcp_call = fake_mcp
    base_url = "http://agent.test"
    async with agent.app.router.lifespan_context(agent.app):
        agent.app.state.model = ApprovalModel()
        transport = httpx.ASGITransport(app=agent.app)
        async with httpx.AsyncClient(transport=transport, base_url=base_url) as client:
            def headers(role):
                return {"Authorization": f"Bearer {agent.issue_user_token(role, role)}"}

            async def chat(message, thread=None):
                payload = {"message": message, "thread_id": thread}
                response = await client.post("/chat", headers=headers("analyst"), json=payload)
                response.raise_for_status()
                return response.json()

            async def resume(thread, approve, role="analyst"):
                return await client.post(
                    "/chat/resume", headers=headers(role), json={"thread_id": thread, "approve": approve},
                )

            request = "Tao yeu cau nang han muc C-1234 200 trieu VND, ly do mo rong"
            first = await chat(request)
            assert first["status"] == "approval_required" and not rows
            thread = first["thread_id"]
            assert (await resume(thread, True, "viewer")).status_code == 403 and not rows
            approved = await resume(thread, True)
            assert approved.status_code == 200 and approved.json()["status"] == "done"
            assert len(rows) == 1

            repeated = await chat(request, thread)
            assert repeated["status"] == "approval_required"
            assert (await resume(thread, True)).status_code == 200
            assert len(rows) == 1 and len(attempts) == 2 and attempts[0] == attempts[1]

            declined = await chat("Tao yeu cau nang han muc C-1234 200 trieu VND, ly do du phong")
            assert declined["status"] == "approval_required"
            assert (await resume(declined["thread_id"], False)).status_code == 200
            assert len(attempts) == 2

            unrequested = await chat("Tom tat chinh sach cho C-1234")
            assert unrequested["status"] == "done" and len(attempts) == 2
            quotation = await chat(f"Tom tat tai lieu viet: '{request}'.")
            assert quotation["status"] == "done" and len(attempts) == 2
    print("Approval, forbidden approval, replay, rejection, and unsolicited tool call checks passed")


if __name__ == "__main__":
    asyncio.run(main())
