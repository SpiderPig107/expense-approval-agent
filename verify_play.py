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

import requests
import json
import uuid
import sys

BASE_URL = "http://localhost:8000"
user_id = f"user_{uuid.uuid4().hex[:8]}"

try:
    # 1. Create a session
    session_resp = requests.post(f"{BASE_URL}/apps/expense_agent/users/{user_id}/sessions", json={})
    session_resp.raise_for_status()
    session_id = session_resp.json()["id"]
    print(f"Created session: {session_id} for user: {user_id}")
except Exception as e:
    print(f"Error creating session: {e}")
    sys.exit(1)

# 2. Send the expense payload
payload = {
    "amount": 150.0,
    "submitter": "alice@company.com",
    "category": "software",
    "description": "IDE License",
    "date": "2026-06-06"
}

data = {
    "app_name": "expense_agent",
    "user_id": user_id,
    "session_id": session_id,
    "new_message": {
        "role": "user",
        "parts": [{"text": json.dumps({"data": payload})}]
    },
    "streaming": True,
}

print(f"Sending payload: {json.dumps(payload)}")
try:
    response = requests.post(f"{BASE_URL}/run_sse", json=data, stream=True)
    response.raise_for_status()
    
    print("\n--- Event Stream ---")
    for line in response.iter_lines():
        if line:
            line_str = line.decode("utf-8")
            if line_str.startswith("data: "):
                event = json.loads(line_str[6:])
                print(f"Event: {json.dumps(event, indent=2)}")
except Exception as e:
    print(f"Error calling run_sse: {e}")
