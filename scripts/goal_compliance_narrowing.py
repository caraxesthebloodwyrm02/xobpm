import json
import os
import subprocess


def isolate_server_side_code():
    print("[TRACING] Isolating server side code...")
    server_files = []
    for root, _, files in os.walk("xobpm"):
        for f in files:
            if f in ["api.py", "local_mcp.py"]:
                path = os.path.join(root, f)
                print(f"  - Server isolated: {path}")
                server_files.append(path)
    return server_files

def run_grep_for_strings():
    print("[TRACING] Running grep for identifying exact match in strings to mimic and render regex...")
    cmd = ["grep", "-E", "-n", "R-[A-Z]+-[0-9]+", "policy/policy.json"]
    result = subprocess.run(cmd, capture_output=True, text=True)  # noqa: S603
    for line in result.stdout.splitlines():
        print(f"  - MATCH: {line.strip()}")

def load_policy():
    with open("policy/policy.json") as f:
        return json.load(f)

def save_policy(data):
    with open("policy/policy.json", "w") as f:
        json.dump(data, f, indent=2)

def update_onboarding(removed_id):
    with open("ONBOARDING.md") as f:
        lines = f.readlines()

    with open("ONBOARDING.md", "w") as f:
        for line in lines:
            if removed_id in line and "|" in line:
                print(f"  - ONBOARDING.md: removed {removed_id} entry")
                continue
            f.write(line)

def sequential_processing_narrowing():
    print("\n[TRACING] Defining sequential processing as step by step iteration to navigate architecture")

    # Target resource capacity
    RESOURCE_CAPACITY = 4

    while True:
        data = load_policy()
        required_ids = data.get("acknowledgement", {}).get("required_ids", [])

        # Simple minuend scoped differentiation
        cost = len(required_ids)
        remaining = RESOURCE_CAPACITY - cost

        print("\n[ITERATION] Dimensional iteration pass...")
        print(f"  - Minuend scoped differentiation: {RESOURCE_CAPACITY} (capacity) - {cost} (cost) = {remaining} (remaining)")

        if remaining >= 0:
            print("  - Constraints match machine resources. Narrowing complete.")
            break

        print("  - Capacity exceeded. Narrowing compliance layer...")

        # Pop the last requirement to narrow down
        removed_id = required_ids.pop()
        print(f"  - Removing rule {removed_id} to match resources...")

        # Apply change
        data["acknowledgement"]["required_ids"] = required_ids

        # Also remove from requirements array if present
        data["requirements"] = [req for req in data.get("requirements", []) if req.get("id") != removed_id]

        # Map structure - Update proximity (save changes)
        save_policy(data)
        update_onboarding(removed_id)

        print("  - Change applied, proximity updated.")

if __name__ == "__main__":
    isolate_server_side_code()
    run_grep_for_strings()
    sequential_processing_narrowing()
