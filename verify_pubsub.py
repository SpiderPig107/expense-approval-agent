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
import base64
import sys

BASE_URL = "http://localhost:8080"

# The real expense payload to process
payload = {
    "amount": 150.0,
    "submitter": "alice@company.com",
    "category": "software",
    "description": "IDE License",
    "date": "2026-06-06"
}

# Pub/Sub payload data is base64 encoded
base64_data = base64.b64encode(json.dumps(payload).encode("utf-8")).decode("utf-8")

# Mock the Pub/Sub Push message body
request_data = {
    "message": {
        "data": base64_data,
        "attributes": {"env": "local-test"},
        "messageId": "msg-99999",
        "publishTime": "2026-07-23T12:00:00Z"
    },
    "subscription": "projects/my-first-gcp-project/subscriptions/my-expense-subscription"
}

print(f"Sending Pub/Sub trigger request to {BASE_URL}/apps/expense_agent/trigger/pubsub...")
print(f"Raw subscription: {request_data['subscription']}")

try:
    response = requests.post(f"{BASE_URL}/apps/expense_agent/trigger/pubsub", json=request_data)
    response.raise_for_status()
    print(f"\nResponse Status Code: {response.status_code}")
    print(f"Response Body: {json.dumps(response.json(), indent=2)}")
except Exception as e:
    print(f"Error calling Pub/Sub trigger: {e}")
    if hasattr(e, 'response') and e.response is not None:
        print(f"Server response: {e.response.text}")
    sys.exit(1)
