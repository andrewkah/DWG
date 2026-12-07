"""Interactive terminal USSD CLI simulator"""

import argparse
import json
import sys
import uuid
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def load_workflow_definition(workflow_file: Path) -> dict[str, object]:
    try:
        definition = json.loads(workflow_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[ERROR] Could not load workflow definition from {workflow_file}: {exc}")
        sys.exit(1)

    if not isinstance(definition, dict):
        print(f"[ERROR] Workflow definition in {workflow_file} must be a JSON object.")
        sys.exit(1)

    return definition


def register_workflow(
    base_url: str,
    service_code: str,
    version_id: str,
    definition: dict[str, object],
) -> None:
    endpoint = f"{base_url.rstrip('/')}/api/v1/dev/workflows"
    payload = json.dumps(
        {
            "version_id": version_id,
            "service_code": service_code,
            "definition": definition,
        }
    ).encode()
    request = Request(
        endpoint,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urlopen(request, timeout=5) as res:
            response_body = res.read().decode()
    except HTTPError as exc:
        response_body = exc.read().decode(errors="replace")
        print(f"[ERROR] Workflow registration failed (HTTP {exc.code}):\n{response_body}")
        sys.exit(1)
    except URLError as exc:
        print(f"[ERROR] Could not register workflow with DWG API at {base_url}: {exc.reason}")
        sys.exit(1)

    print(f"Workflow '{version_id}' registered and bound to {service_code}.")
    if response_body:
        print(response_body)


def run_simulator(
    base_url: str,
    service_code: str,
    phone_number: str,
    provider: str,
    workflow_file: Path | None = None,
    version_id: str | None = None,
):
    if workflow_file is not None:
        if version_id is None:
            raise ValueError("version_id is required when workflow_file is provided")
        definition = load_workflow_definition(workflow_file)
        register_workflow(base_url, service_code, version_id, definition)

    session_id = f"sim-{uuid.uuid4().hex[:8]}"
    endpoint = f"{base_url.rstrip('/')}/api/v1/ussd/{provider}"

    print("\n" + "=" * 55)
    print("   DWG USSD TERMINAL SIMULATOR")
    print(f"   Target Short Code : {service_code}")
    print(f"   Subscriber Phone  : {phone_number}")
    print(f"   Provider Route    : {provider}")
    print(f"   Session ID        : {session_id}")
    print("=" * 55)
    print(f"Dialing {service_code}...\n")

    # Intial dail-in
    if provider == "africas_talking":
        payload = {
            "sessionId": session_id,
            "phoneNumber": phone_number,
            "serviceCode": service_code,
            "text": "",
        }
    else:
        payload = {
            "session_id": session_id,
            "phone_number": phone_number,
            "service_code": service_code,
            "text": "",
            "is_new": True,
        }

    accumulated_at_text = []

    while True:
        try:
            request = Request(
                endpoint,
                data=urlencode(payload).encode(),
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                method="POST",
            )
            with urlopen(request, timeout=5) as res:
                raw_response = res.read().decode()
        except HTTPError as exc:
            raw_response = exc.read().decode()
        except URLError:
            print(f"[ERROR] Could not connect to DWG API at {base_url}. Is FastAPI running?")
            sys.exit(1)

        if not (raw_response.startswith("CON ") or raw_response.startswith("END ")):
            print(f"[ERROR] Invalid telco response received:\n{raw_response}")
            sys.exit(1)

        action = raw_response[:3]
        prompt = raw_response[4:]

        if action == "CON":
            print(f"<--- [CON]\n{prompt}\n")
            user_input = input("> ").strip()

            if provider == "africas_talking":
                accumulated_at_text.append(user_input)
                payload["text"] = "*".join(accumulated_at_text)
            else:
                payload["text"] = user_input
                payload["is_new"] = False
        else:
            print(f"<--- [END]\n{prompt}\n")
            if prompt.startswith("Service code not configured"):
                print("[HINT] Register a workflow and bind this code with --workflow-file <workflow.json> --version-id <version-id>.")
            print("=" * 55)
            print("   SESSION TERMINATED BY NETWORK")
            print("=" * 55 + "\n")
            break


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="DWG Interactive USSD Terminal Simulator")
    parser.add_argument("--url", default="http://127.0.0.1:8000", help="Base URL of DWG API")
    parser.add_argument("--code", default="*384*100#", help="Short code to dial")
    parser.add_argument("--phone", default="+256770123456", help="Subscriber phone number")
    parser.add_argument(
        "--provider",
        choices=["mock", "africas_talking"],
        default="mock",
        help="Target provider adapter",
    )
    parser.add_argument(
        "--workflow-file",
        type=Path,
        help="Optional JSON workflow definition to register and bind before dialing",
    )
    parser.add_argument(
        "--version-id",
        help="Workflow version ID to use with --workflow-file",
    )
    args = parser.parse_args()

    if args.workflow_file is not None and args.version_id is None:
        parser.error("--version-id is required when using --workflow-file")
    if args.version_id is not None and args.workflow_file is None:
        parser.error("--version-id requires --workflow-file")

    run_simulator(
        args.url,
        args.code,
        args.phone,
        args.provider,
        workflow_file=args.workflow_file,
        version_id=args.version_id,
    )
