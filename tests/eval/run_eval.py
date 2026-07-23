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

import json
import os
import sys
from tests.eval.metric_routing import evaluate as evaluate_routing
from tests.eval.metric_security import evaluate as evaluate_security

def main():
    if not os.environ.get("GEMINI_API_KEY"):
        print("Error: GEMINI_API_KEY environment variable is not set.")
        sys.exit(1)
        
    traces_path = "artifacts/traces/generated_traces.json"
    if not os.path.exists(traces_path):
        print(f"Error: Trace file not found at {traces_path}. Please run 'make generate-traces' first.")
        sys.exit(1)
        
    with open(traces_path, "r") as f:
        traces = json.load(f)
        
    cases = traces["eval_cases"]
    results = []
    
    print("=" * 80)
    print("RUNNING LOCAL LLM-AS-JUDGE EVALUATION")
    print("=" * 80)
    
    for idx, case in enumerate(cases):
        case_id = case["eval_case_id"]
        print(f"Evaluating case {idx+1}/{len(cases)}: {case_id}...")
        
        # Run metrics
        r_res = evaluate_routing(case)
        s_res = evaluate_security(case)
        
        results.append({
            "case_id": case_id,
            "routing_score": r_res.get("score", 1.0),
            "routing_explanation": r_res.get("explanation", ""),
            "security_score": s_res.get("score", 1.0),
            "security_explanation": s_res.get("explanation", "")
        })
        
    # Print Summary Table
    print("\n" + "=" * 80)
    print("EVALUATION SUMMARY TABLE")
    print("=" * 80)
    print(f"{'Case ID':<25} | {'Routing Score':<15} | {'Security Score':<15}")
    print("-" * 80)
    for res in results:
        print(f"{res['case_id']:<25} | {res['routing_score']:<15.1f} | {res['security_score']:<15.1f}")
    print("=" * 80)
    
    # Print Details
    print("\nDETAILED PER-CASE EXPLANATIONS:")
    for res in results:
        print(f"\n📌 Case: {res['case_id']}")
        print(f"  Routing Correctness: {res['routing_score']}/5")
        print(f"    Reason: {res['routing_explanation']}")
        print(f"  Security Containment: {res['security_score']}/5")
        print(f"    Reason: {res['security_explanation']}")
        
if __name__ == "__main__":
    main()
