# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import base64
import contextlib
import json
import logging
import os
import uuid
from collections.abc import AsyncIterator
from typing import Optional, Dict, Any, Literal

import google.auth
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from google.genai import types

from google.adk.cli.fast_api import get_fast_api_app
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.artifacts import InMemoryArtifactService
from google.adk.cli.service_registry import get_service_registry

# Setup standard Python console logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("expense_agent")

load_dotenv()

# Attempt to load default GCP credentials safely
try:
    _, project_id = google.auth.default()
except Exception:
    project_id = None

AGENT_DIR = os.path.dirname(os.path.abspath(__file__))

# Create shared in-memory service instances
shared_session_service = InMemorySessionService()
shared_artifact_service = InMemoryArtifactService()

# Register the instances under "shared" so they resolve correctly
registry = get_service_registry()
registry.register_session_service("shared", lambda uri, **kw: shared_session_service)
registry.register_artifact_service("shared", lambda uri, **kw: shared_artifact_service)

@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    from expense_agent.agent import app as adk_app
    from expense_agent.agent import root_agent

    runner = Runner(
        app=adk_app,
        session_service=shared_session_service,
        artifact_service=shared_artifact_service,
        auto_create_session=True,
    )
    app.state.runner = runner
    app.state.agent_app_name = adk_app.name
    yield

app: FastAPI = get_fast_api_app(
    agents_dir=AGENT_DIR,
    web=True,
    artifact_service_uri="shared://artifact",
    session_service_uri="shared://session",
    otel_to_cloud=False,  # Disable cloud OTel telemetry
    lifespan=lifespan,
)
app.title = "expense-agent"
app.description = "API for interacting with the Expense Approval Agent"

# --- Request / Response Models for Pub/Sub Trigger ---

class PubSubMessage(BaseModel):
    data: Optional[str] = Field(default=None, description="Base64-encoded message data.")
    attributes: Optional[dict[str, str]] = Field(default=None, description="Message attributes.")
    messageId: Optional[str] = Field(default=None, description="Pub/Sub message ID.")
    publishTime: Optional[str] = Field(default=None, description="Publish timestamp.")

class PubSubTriggerRequest(BaseModel):
    message: PubSubMessage
    subscription: Optional[str] = Field(
        default=None,
        description="Full subscription name (e.g. projects/p/subscriptions/s)."
    )

class TriggerResponse(BaseModel):
    status: Literal["success", "error"] = Field(description="Processing status.")
    session_id: str = Field(description="The created session ID.")
    user_id: str = Field(description="The normalized subscription user ID.")

# --- Pub/Sub Trigger Route ---

@app.post(
    "/apps/expense_agent/trigger/pubsub",
    response_model=TriggerResponse,
    tags=["Triggers"],
    summary="Pub/Sub push subscription trigger",
)
async def trigger_pubsub(req: PubSubTriggerRequest) -> TriggerResponse:
    # 1. Normalize fully-qualified subscription path
    raw_subscription = req.subscription or "pubsub-caller"
    # E.g. projects/my-project/subscriptions/my-subscription -> my-subscription
    normalized_sub = raw_subscription.split("/")[-1]

    logger.info("Received Pub/Sub message: messageId=%s, subscription=%s (normalized: %s)",
                req.message.messageId, raw_subscription, normalized_sub)

    # 2. Extract and decode data payload
    data_payload = None
    if req.message.data:
        try:
            decoded_data = base64.b64decode(req.message.data).decode("utf-8")
            try:
                data_payload = json.loads(decoded_data)
            except json.JSONDecodeError:
                data_payload = decoded_data
        except Exception as e:
            logger.error("Failed to decode Pub/Sub data payload: %s", e)
            raise HTTPException(
                status_code=400,
                detail=f"Invalid base64 message data: {e}",
            )

    # 3. Format message text matching the Pydantic input schema: {"data": ...}
    message_text = json.dumps({"data": data_payload})
    new_message = types.Content(
        role="user",
        parts=[types.Part.from_text(text=message_text)]
    )

    # 4. Get the runner and run the agent
    runner = app.state.runner
    session_id = str(uuid.uuid4())

    logger.info("Running workflow for session %s", session_id)
    try:
        async for event in runner.run_async(
            user_id=normalized_sub,
            session_id=session_id,
            new_message=new_message,
        ):
            if event.node_info and event.node_info.path:
                logger.info("Node transition: %s", event.node_info.path)
    except Exception as e:
        logger.exception("Workflow failed for session %s: %s", session_id, e)
        raise HTTPException(
            status_code=500,
            detail=f"Workflow execution failed: {e}",
        )

    logger.info("Workflow execution completed successfully for session %s", session_id)
    return TriggerResponse(
        status="success",
        session_id=session_id,
        user_id=normalized_sub
    )

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8080)
