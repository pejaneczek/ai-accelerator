"""Example plugin: adds a tool that uses a credential by reference.

A plugin module exposes register(ctx). It adds tools with @ctx.tool, reads
secrets with ctx.credential(...) and scope with ctx.scope, and records what
each call touched with ctx.audit. Replace the demo send step with your HTTP call.
"""

import uuid
from typing import Annotated

from pydantic import Field

from accelerator.mcp.scope import ScopeError  # deliberate refusals: the client sees the message


def register(ctx):
    token = ctx.credential("review_api_token")

    @ctx.tool
    def request_doc_review(
        path: Annotated[str, Field(description="Document to review, written '<root>/<relative path>'.")],
        note: Annotated[str, Field(description="What the reviewer should look at, in one or two sentences.", max_length=500)],
    ) -> dict:
        """Ask the document's owners to review it. Returns the review request ID."""
        with ctx.audit.action("mcp.request_doc_review", {"path": path, "note": note}) as act:
            target = ctx.scope.resolve(path)  # same scope rules as the built-in tools
            ctx.scope.check_file(target)
            if not target.is_file():
                raise ScopeError(f"no document at '{path}'")
            headers = {"Authorization": f"Bearer {token}"}  # demo: built but not sent
            assert headers["Authorization"]
            review_id = f"REV-{uuid.uuid4().hex[:8]}"
            act.touch(ctx.scope.ref_for(target), "review-api:POST /reviews")
            act.detail["review_id"] = review_id
            return {"review_id": review_id, "path": ctx.scope.ref_for(target), "status": "queued (demo: not sent)"}
