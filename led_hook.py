#!/usr/bin/env python3
"""Antigravity / agy CLI Stop hook handler for LED notifications.

Reads the Antigravity hook JSON payload from stdin, triggers `led-notify`
according to the turn outcome (green on normal completion, red on error/limit,
silent on user cancel), and prints `{}` on stdout so zero tokens are added to
the agent context.
"""

from __future__ import annotations

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import led_notify  # noqa: E402

ERROR_REASONS = {
    "ERROR",
    "MAX_INVOCATIONS",
    "MAX_FORCED_INVOCATIONS",
    "MAX_TOKEN_BUDGET_EXCEEDED",
}


def decide_notification(payload: dict) -> tuple[str, str] | None:
    """Return (color_alias, desktop_message) or None to stay silent."""
    reason = str(payload.get("terminationReason") or "").strip().upper()
    error = str(payload.get("error") or "").strip()

    if reason == "USER_CANCELED":
        return None
    if error or reason in ERROR_REASONS:
        detail = f"Antigravity: erro ({reason or 'ERROR'})"
        return ("error", detail)
    if reason in ("", "NO_TOOL_CALL", "TERMINAL_STEP_TYPE", "INJECTED_RESPONSE"):
        return ("ok", "Antigravity: tarefa concluida")
    return ("warn", f"Antigravity: finalizado ({reason})")


def handle_payload(payload: dict) -> int:
    decision = decide_notification(payload)
    if decision is not None:
        alias, message = decision
        color = led_notify.resolve_color(alias)
        try:
            ok = led_notify.send_unix_socket(f"PING {color}")
            if not ok:
                ok, _ = led_notify.send_http("/ping", {"color": color}, method="POST")
            if ok:
                led_notify.send_desktop_notification(message, f"Cor: {color.upper()}")
        except Exception:
            pass
    return 0


def main() -> int:
    raw = sys.stdin.read().strip()
    payload: dict = {}
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                payload = parsed
        except ValueError:
            payload = {}

    handle_payload(payload)
    # Strict protojson output: empty object means allow stop & inject nothing.
    sys.stdout.write("{}\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
