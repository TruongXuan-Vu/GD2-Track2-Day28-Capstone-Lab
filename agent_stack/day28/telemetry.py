import os
from contextlib import contextmanager

from langfuse import get_client, propagate_attributes
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.responses import Response


def metrics_response() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@contextmanager
def observation(name: str, kind: str = "span", session_id: str | None = None):
    if not os.getenv("LANGFUSE_PUBLIC_KEY") or not os.getenv("LANGFUSE_SECRET_KEY"):
        yield
        return
    client = get_client()
    with client.start_as_current_observation(name=name, as_type=kind):
        if session_id:
            with propagate_attributes(session_id=session_id):
                yield
        else:
            yield
