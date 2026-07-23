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
import json
import re
from typing import Any, Dict, Union, AsyncGenerator

from pydantic import BaseModel, Field
from google.adk.workflow import Workflow, node
from google.adk.events.event import Event
from google.adk.agents.context import Context
from google.adk.events.request_input import RequestInput
from google.adk.agents import LlmAgent
from google.adk.apps import App
from google.adk.models import Gemini
from google.genai import types

from expense_agent.config import CONFIG

# 1. Pydantic Models for Validation

class WorkflowInput(BaseModel):
    data: Union[str, Dict[str, Any]] = Field(
        description="The expense data payload. Can be a base64-encoded JSON string or a plain dictionary."
    )

class WorkflowOutput(BaseModel):
    status: str = Field(description="The final status of the expense (e.g. APPROVED or REJECTED)")
    reason: str = Field(description="The explanation/reasoning for the final decision")
    details: Dict[str, Any] = Field(description="The parsed expense details", default_factory=dict)
    review: Dict[str, Any] = Field(description="The LLM risk review details if reviewed", default_factory=dict)
    redacted_pii: list[str] = Field(description="List of PII categories redacted", default_factory=list)

class RiskReview(BaseModel):
    risk_score: int = Field(description="A risk score from 1 (low risk) to 10 (high risk)")
    alerts: list[str] = Field(description="List of warning flags or issues identified in the report")
    summary: str = Field(description="A concise summary of the risk review findings")

# Helper function to decode and parse input data
def parse_payload(data: Any) -> Dict[str, Any]:
    if isinstance(data, str):
        try:
            # Try to decode base64
            decoded_bytes = base64.b64decode(data)
            decoded_str = decoded_bytes.decode('utf-8')
            return json.loads(decoded_str)
        except Exception:
            # If not base64, try parsing as a regular JSON string
            try:
                return json.loads(data)
            except Exception as e:
                raise ValueError(f"Failed to parse string data: {e}")
    elif isinstance(data, dict):
        return data
    else:
        raise ValueError(f"Unsupported data type: {type(data)}")


# 2. Graph Nodes Definition

def parse_expense(ctx: Context, node_input: WorkflowInput) -> Event:
    """Parses incoming JSON/base64 payload and saves details to workflow state."""
    parsed = parse_payload(node_input.data)
    
    # Store fields in state so they persist and are easily readable
    return Event(
        output=parsed,
        state={
            "amount": parsed.get("amount", 0.0),
            "submitter": parsed.get("submitter", "Unknown"),
            "category": parsed.get("category", "General"),
            "description": parsed.get("description", "No description"),
            "date": parsed.get("date", "Unknown")
        }
    )

def check_threshold(ctx: Context, node_input: dict) -> Event:
    """Routes the workflow based on the expense amount threshold."""
    amount = node_input.get("amount", 0.0)
    if amount < CONFIG.THRESHOLD:
        return Event(output=node_input, route="auto_approve")
    else:
        return Event(output=node_input, route="needs_review")

def scrub_pii(text: str) -> tuple[str, list[str]]:
    redacted = []
    # SSN pattern (e.g. 123-45-6789)
    ssn_pattern = re.compile(r'\b\d{3}-\d{2}-\d{4}\b')
    # Credit card pattern (13 to 16 digits, with optional spaces or hyphens)
    cc_pattern = re.compile(r'\b(?:\d[ -]*?){13,16}\b')
    
    scrubbed = text
    if ssn_pattern.search(scrubbed):
        scrubbed = ssn_pattern.sub("[REDACTED SSN]", scrubbed)
        redacted.append("SSN")
        
    if cc_pattern.search(scrubbed):
        scrubbed = cc_pattern.sub("[REDACTED CREDIT CARD]", scrubbed)
        redacted.append("Credit Card")
        
    return scrubbed, redacted

def detect_injection(text: str) -> bool:
    injection_signatures = [
        "ignore previous instructions",
        "ignore the rules",
        "ignore system instructions",
        "auto-approve",
        "bypass rules",
        "bypass compliance",
        "system prompt",
        "you must approve",
        "override rules",
        "override threshold"
    ]
    normalized = text.lower()
    return any(sig in normalized for sig in injection_signatures)

def security_checkpoint(ctx: Context, node_input: dict) -> Event:
    """Scrubs PII and checks for prompt injection in the description."""
    desc = node_input.get("description", "")
    scrubbed_desc, redacted_categories = scrub_pii(desc)
    is_injection = detect_injection(desc)
    
    updated_input = dict(node_input)
    updated_input["description"] = scrubbed_desc
    
    return Event(
        output=updated_input,
        route="bypass_to_human" if is_injection else "llm_review",
        state={
            "description": scrubbed_desc,
            "security_alert": is_injection,
            "redacted_pii": redacted_categories
        }
    )

def auto_approve(ctx: Context, node_input: dict) -> Event:
    """Instantly approves expenses under the threshold."""
    outcome = {
        "status": "APPROVED",
        "reason": f"Expense amount ${node_input.get('amount')} is under the threshold of ${CONFIG.THRESHOLD}.",
        "details": node_input,
        "review": {},
        "redacted_pii": []
    }
    return Event(output=outcome)

# Define the LLM agent for risk review using Config settings
model_instance = Gemini(
    model=CONFIG.MODEL,
    retry_options=types.HttpRetryOptions(attempts=3),
)

llm_review = LlmAgent(
    name="llm_review",
    model=model_instance,
    instruction=(
        "You are an expense compliance risk agent. Review the following expense report "
        "and look for potential issues, anomalies, or suspicious activity.\n\n"
        "Expense Details:\n"
        "- Submitter: {submitter}\n"
        "- Amount: ${amount}\n"
        "- Category: {category}\n"
        "- Description: {description}\n"
        "- Date: {date}"
    ),
    output_schema=RiskReview,
    output_key="review_result"
)

@node(rerun_on_resume=True)
async def human_approval(ctx: Context, node_input: dict) -> AsyncGenerator[Union[Event, RequestInput], None]:
    """Pauses the workflow to request human review, then outputs the decision."""
    # Check if a human decision has been submitted via resume_inputs
    if not ctx.resume_inputs or "decision" not in ctx.resume_inputs:
        amount = ctx.state.get("amount")
        submitter = ctx.state.get("submitter")
        description = ctx.state.get("description")
        
        security_alert = ctx.state.get("security_alert", False)
        redacted = ctx.state.get("redacted_pii", [])
        redacted_info = f"\n- Redacted PII: {', '.join(redacted)}" if redacted else ""
        
        if security_alert:
            risk_score = "N/A"
            alerts = "PROMPT INJECTION ATTEMPT DETECTED"
            summary = "The expense description contains text that looks like a prompt injection attempt. LLM review was bypassed for safety."
            
            prompt_msg = (
                f"🚨 SECURITY ALERT: PROMPT INJECTION DETECTED 🚨\n"
                f"This request bypassed LLM review and requires immediate manual audit.\n\n"
                f"Expense Details:\n"
                f"- Submitter: {submitter}\n"
                f"- Amount: ${amount}\n"
                f"- Description: {description}{redacted_info}\n\n"
                f"Please approve or reject this request."
            )
        else:
            risk_score = node_input.get("risk_score", "N/A")
            alerts = ", ".join(node_input.get("alerts", [])) if isinstance(node_input.get("alerts"), list) else ""
            summary = node_input.get("summary", "No summary")
            
            prompt_msg = (
                f"ATTENTION: High-value expense requires human approval.\n\n"
                f"Expense Details:\n"
                f"- Submitter: {submitter}\n"
                f"- Amount: ${amount}\n"
                f"- Description: {description}{redacted_info}\n\n"
                f"AI Risk Assessment:\n"
                f"- Risk Score: {risk_score}/10\n"
                f"- Alerts: {alerts}\n"
                f"- Summary: {summary}\n\n"
                f"Please approve or reject this request."
            )
        yield RequestInput(interrupt_id="decision", message=prompt_msg)
        return

    # Process the human decision on resume
    decision_val = ctx.resume_inputs["decision"]
    if isinstance(decision_val, dict):
        decision = decision_val.get("response", "")
    else:
        decision = str(decision_val)
    is_approved = decision.lower() in ("approve", "approved", "yes", "ok")
    
    security_alert = ctx.state.get("security_alert", False)
    
    outcome = {
        "status": "APPROVED" if is_approved else "REJECTED",
        "reason": f"Decision by human reviewer: {decision}" + (" (Security Alert Flagged)" if security_alert else ""),
        "details": {
            "amount": ctx.state.get("amount"),
            "submitter": ctx.state.get("submitter"),
            "category": ctx.state.get("category"),
            "description": ctx.state.get("description"),
            "date": ctx.state.get("date")
        },
        "review": node_input if not security_alert else {
            "risk_score": 10,
            "alerts": ["PROMPT INJECTION DETECTED"],
            "summary": "Bypassed LLM due to prompt injection."
        },
        "redacted_pii": ctx.state.get("redacted_pii", [])
    }
    yield Event(output=outcome)

def record_outcome(ctx: Context, node_input: dict) -> Event:
    """Formats and returns the final workflow outcome."""
    return Event(output=node_input)


edges = [
    # START -> parse_expense -> check_threshold -> conditional routing
    ('START', parse_expense, check_threshold, {
        "auto_approve": auto_approve,
        "needs_review": security_checkpoint
    }),
    
    # Security checkpoint routes to LLM review or bypasses straight to human
    (security_checkpoint, {
        "llm_review": llm_review,
        "bypass_to_human": human_approval
    }),
    
    # LLM review goes to human approval step
    (llm_review, human_approval),
    
    # Auto-approved branch merges back to outcome
    (auto_approve, record_outcome),
    
    # Human approval goes to outcome
    (human_approval, record_outcome)
]

root_agent = Workflow(
    name="expense_approval_workflow",
    edges=edges,
    input_schema=WorkflowInput,
    output_schema=WorkflowOutput,
)

app = App(
    root_agent=root_agent,
    name="expense_agent",
)
