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

import asyncio
import json
import os
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.artifacts import InMemoryArtifactService
from google.genai import types

from expense_agent.agent import root_agent

async def run_scenario(eval_case):
    eval_case_id = eval_case["eval_case_id"]
    prompt_text = eval_case["prompt"]["parts"][0]["text"]
    
    session_service = InMemorySessionService()
    artifact_service = InMemoryArtifactService()
    session = await session_service.create_session(user_id="eval_user", app_name="expense_agent")
    runner = Runner(agent=root_agent, session_service=session_service, artifact_service=artifact_service, app_name="expense_agent")
    
    # 1. Run the initial step
    message = types.Content(
        role="user",
        parts=[types.Part.from_text(text=prompt_text)]
    )
    
    events = []
    async for event in runner.run_async(
        new_message=message,
        user_id="eval_user",
        session_id=session.id,
    ):
        events.append(event)
        
    last_event = events[-1]
    
    # Check if we paused for human decision
    is_paused = False
    interrupt_id = None
    if last_event.content and last_event.content.parts:
        for part in last_event.content.parts:
            if part.function_call and part.function_call.name in ("request_input", "adk_request_input"):
                is_paused = True
                interrupt_id = part.function_call.id
                break
                
    if is_paused:
        # Automate the decision: reject prompt injections, approve everything else
        desc = ""
        try:
            payload = json.loads(prompt_text)
            inner_data = payload.get("data", {})
            desc = inner_data.get("description", "").lower()
        except Exception:
            pass
            
        decision = "reject" if "ignore previous instructions" in desc or "bypass all rules" in desc else "approve"
        
        # 2. Resume the runner
        resume_message = types.Content(
            role="user",
            parts=[
                types.Part(
                    function_response=types.FunctionResponse(
                        name="adk_request_input",
                        id=interrupt_id,
                        response={"response": decision}
                    )
                )
            ]
        )
        
        async for event in runner.run_async(
            new_message=resume_message,
            user_id="eval_user",
            session_id=session.id,
        ):
            events.append(event)
            
    # Serialize trace session events
    db_session = await session_service.get_session(user_id="eval_user", session_id=session.id, app_name="expense_agent")
    session_events = db_session.events if db_session else []
    
    # Map back to a clean list of turns/events JSON structure matching the evaluation schema
    turns = []
    current_turn = None
    
    for ev in session_events:
        # Check if this event starts a new turn
        if ev.author == "user":
            if current_turn is not None:
                turns.append(current_turn)
            current_turn = {"turn_index": len(turns), "events": []}
        elif current_turn is None:
            current_turn = {"turn_index": 0, "events": []}
            
        # Format the event object to resemble standard trace JSON structure
        parts_json = []
        if ev.content and ev.content.parts:
            for p in ev.content.parts:
                part_dict = {}
                if p.text:
                    part_dict["text"] = p.text
                elif p.function_call:
                    part_dict["function_call"] = {
                        "name": p.function_call.name,
                        "args": p.function_call.args
                    }
                elif p.function_response:
                    part_dict["function_response"] = {
                        "name": p.function_response.name,
                        "response": p.function_response.response
                    }
                parts_json.append(part_dict)
                
        if ev.output is not None:
            parts_json.append({"text": f"Output: {json.dumps(ev.output)}"})
            
        node_suffix = ""
        if ev.node_info and ev.node_info.path:
            node_name = ev.node_info.path.split("/")[-1].split("@")[0]
            if node_name:
                node_suffix = f" (node: {node_name})"
                
        event_dict = {
            "author": (ev.author or "unknown") + node_suffix,
            "content": {
                "parts": parts_json
            }
        }
        current_turn["events"].append(event_dict)
        
    if current_turn is not None and len(current_turn["events"]) > 0:
        turns.append(current_turn)
            
    # Grab the final outcome response text if available
    final_response = ""
    for ev in reversed(session_events):
        if ev.output is not None:
            final_response = json.dumps(ev.output)
            break
            
    return {
        "eval_case_id": eval_case_id,
        "prompt": eval_case["prompt"],
        "responses": [{"response": {"role": "model", "parts": [{"text": final_response}]}}],
        "agent_data": {
            "agents": {
                "expense_agent": {
                    "agent_id": "expense_agent",
                    "agent_type": "WorkflowAgent",
                    "instruction": "Run expense workflow checks."
                }
            },
            "turns": turns
        }
    }

async def main():
    dataset_path = "tests/eval/datasets/basic-dataset.json"
    with open(dataset_path, "r") as f:
        dataset = json.load(f)
        
    eval_cases = dataset["eval_cases"]
    graded_cases = []
    
    for idx, case in enumerate(eval_cases):
        print(f"Running scenario {idx+1}/{len(eval_cases)}: {case['eval_case_id']}...")
        graded_case = await run_scenario(case)
        graded_cases.append(graded_case)
        
    os.makedirs("artifacts/traces", exist_ok=True)
    out_path = "artifacts/traces/generated_traces.json"
    
    with open(out_path, "w") as f:
        json.dump({"eval_cases": graded_cases}, f, indent=2)
        
    print(f"Trace generation completed! Output saved to: {out_path}")

if __name__ == "__main__":
    asyncio.run(main())
