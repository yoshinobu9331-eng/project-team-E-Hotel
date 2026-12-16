"""register_device.py and simulate_pi.py."""

from __future__ import annotations

import pytest
from scripts import register_device, simulate_pi

from app.security import device_tokens


def run_register(app, monkeypatch, argv, password="prov-pass"):
    monkeypatch.setattr("getpass.getpass", lambda prompt="": password)
    return register_device.main(argv, app_factory=lambda overrides: app)


def test_create_prints_the_token_once_and_stores_only_the_hash(app, sensor, backend, monkeypatch, capsys):
    code = run_register(
        app, monkeypatch, ["create", "--device-code", "tray-pi-01", "--max-weight-g", "20000"]
    )
    out = capsys.readouterr().out
    assert code == 0
    token = next(line.strip() for line in out.splitlines() if len(line.strip()) == 43)
    assert device_tokens.hash_token(token) == sensor.devices[1]["token_hash"]
    assert token not in str(sensor.devices)


def test_max_weight_has_no_default(app, sensor, backend, monkeypatch):
    with pytest.raises(SystemExit):
        run_register(app, monkeypatch, ["create", "--device-code", "tray-pi-01"])


def test_invalid_settings_print_the_field_and_exit_nonzero(app, sensor, backend, monkeypatch, capsys):
    code = run_register(
        app, monkeypatch, ["create", "--device-code", "x", "--max-weight-g", "-5"]
    )
    out = capsys.readouterr().out
    assert code == 1 and "max_weight_g" in out and "device_code" in out
    assert sensor.devices == {}


def test_rotate_token_prints_a_new_token(app, sensor, backend, monkeypatch, capsys):
    run_register(app, monkeypatch, ["create", "--device-code", "tray-pi-01", "--max-weight-g", "20000"])
    before = sensor.devices[1]["token_hash"]
    capsys.readouterr()
    assert run_register(app, monkeypatch, ["rotate-token", "--device-code", "tray-pi-01"]) == 0
    assert sensor.devices[1]["token_hash"] != before
    assert "shown only once" in capsys.readouterr().out


def test_rotate_unknown_device_fails_cleanly(app, sensor, backend, monkeypatch, capsys):
    assert run_register(app, monkeypatch, ["rotate-token", "--device-code", "ghost"]) == 1
    assert "No device" in capsys.readouterr().out


def test_provisioning_account_password_is_asked_for_not_read_from_arguments(app, sensor, backend, monkeypatch):
    monkeypatch.setenv("PROVISION_DB_USER", "buffet_provision")
    seen = {}

    def factory(overrides):
        seen.update(overrides or {})
        return app

    monkeypatch.setattr("getpass.getpass", lambda prompt="": "typed-secret")
    register_device.main(
        ["create", "--device-code", "tray-pi-01", "--max-weight-g", "20000"], app_factory=factory
    )
    assert seen == {"DB_USER": "buffet_provision", "DB_PASSWORD": "typed-secret"}


# ---- simulate_pi -----------------------------------------------------------------
def test_payload_matches_what_the_server_expects():
    from datetime import datetime, timezone

    payload = simulate_pi.build_payload(
        5, 1234.5, now=datetime(2026, 11, 29, 12, 0, 0, 123000, tzinfo=timezone.utc)
    )
    assert payload == {
        "sequence": 5,
        "measured_at": "2026-11-29T12:00:00.123Z",
        "gross_weight_g": 1234.5,
        "heartbeat": False,
    }


def test_simulator_sends_rising_sequences(monkeypatch, capsys):
    monkeypatch.setenv("DEVICE_TOKEN", "t" * 43)
    sent = []
    code = simulate_pi.main(
        ["--url", "http://x", "--device-id", "tray-pi-01", "--weights", "100", "90", "80", "--start-sequence", "10"],
        sender=lambda url, device, token, payload: sent.append(payload["sequence"]) or (201, "{}"),
        sleep=lambda seconds: None,
    )
    assert code == 0 and sent == [10, 11, 12]


def test_simulator_needs_the_token_in_the_environment(monkeypatch, capsys):
    monkeypatch.delenv("DEVICE_TOKEN", raising=False)
    assert simulate_pi.main(["--url", "http://x", "--device-id", "a1b", "--weights", "1"]) == 1
    assert "DEVICE_TOKEN" in capsys.readouterr().out


def test_simulator_reports_failures(monkeypatch):
    monkeypatch.setenv("DEVICE_TOKEN", "t" * 43)
    code = simulate_pi.main(
        ["--url", "http://x", "--device-id", "a1b", "--weights", "1"],
        sender=lambda *args: (401, "{}"),
        sleep=lambda seconds: None,
    )
    assert code == 1


def test_simulator_talks_to_the_real_app_end_to_end(app, sensor, backend, monkeypatch):
    """Drive the real Flask app with the simulator's own payloads and headers."""
    token = "s" * 43
    food_id = sensor.add_food("Noodles", "3000")
    sensor.add_device(code="sim-01", token=token, food_id=food_id, tray_tare_g="200")
    client = app.test_client()
    monkeypatch.setenv("DEVICE_TOKEN", token)

    def sender(url, device_id, token_, payload):
        response = client.post(
            "/api/v1/sensor/weight",
            json=payload,
            headers={"X-Device-ID": device_id, "Authorization": f"Bearer {token_}"},
        )
        return response.status_code, response.get_data(as_text=True)

    import datetime as dt

    real_build = simulate_pi.build_payload
    monkeypatch.setattr(
        simulate_pi,
        "build_payload",
        lambda seq, weight, **kw: real_build(seq, weight, now=dt.datetime(2026, 11, 29, 12, 0, tzinfo=dt.timezone.utc)),
    )
    code = simulate_pi.main(
        ["--url", "http://x", "--device-id", "sim-01", "--weights", "3200", "1700", "--start-sequence", "1"],
        sender=sender,
        sleep=lambda seconds: None,
    )
    assert code == 0
    assert [str(w["remaining_percent"]) for w in sensor.weights] == ["100.00", "50.00"]
