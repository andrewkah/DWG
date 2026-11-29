import json

from dwg.cli import simulator


class FakeResponse:
    def __init__(self, body: str):
        self.body = body.encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def read(self) -> bytes:
        return self.body


def test_simulator_registers_workflow_before_dialing(tmp_path, monkeypatch):
    workflow = {
        "dsl_schema_version": "1.0",
        "workflow_id": "simulator_demo",
        "name": "Simulator demo",
        "start_state": "done",
        "states": [
            {
                "id": "done",
                "kind": "terminal",
                "terminal_status": "COMPLETED",
                "prompt": {"default": "Thanks!"},
            }
        ],
    }
    workflow_file = tmp_path / "workflow.json"
    workflow_file.write_text(json.dumps(workflow), encoding="utf-8")
    requests = []
    responses = iter([FakeResponse('{"version_id":"demo-v1"}'), FakeResponse("END Thanks!")])

    def fake_urlopen(request, timeout):
        requests.append(request)
        return next(responses)

    monkeypatch.setattr(simulator, "urlopen", fake_urlopen)

    simulator.run_simulator(
        base_url="http://localhost:8000",
        service_code="*384*100#",
        phone_number="+256770123456",
        provider="mock",
        workflow_file=workflow_file,
        version_id="demo-v1",
    )

    registration = requests[0]
    assert registration.full_url == "http://localhost:8000/api/v1/dev/workflows"
    assert json.loads(registration.data) == {
        "version_id": "demo-v1",
        "service_code": "*384*100#",
        "definition": workflow,
    }
    assert requests[1].full_url == "http://localhost:8000/api/v1/ussd/mock"
