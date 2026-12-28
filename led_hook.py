#!/usr/bin/env python3
"""Antigravity / agy CLI lifecycle hook handler for LED notifications.

Supports two events (zero tokens added to context):
- PreInvocation (invocationNum == 0): records turn start timestamp.
- Stop: notifies red immediately on error/limit; notifies green on normal
  completion only when turn duration >= LED_HOOK_MIN_SECONDS (default 15s);
  stays silent on USER_CANCELED or short turns.
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import led_notify  # noqa: E402

STATE_PATH = pathlib.Path(
    os.environ.get("LED_HOOK_STATE_PATH", "/tmp/led_hook_state.json")
)
STATE_TTL_SECONDS = 86400.0

ERROR_REASONS = {
    "ERROR",
    "MAX_INVOCATIONS",
    "MAX_FORCED_INVOCATIONS",
    "MAX_TOKEN_BUDGET_EXCEEDED",
}


def min_duration_seconds() -> float:
    try:
        return max(0.0, float(os.environ.get("LED_HOOK_MIN_SECONDS", "15")))
    except ValueError:
        return 15.0


def _load_state(path: pathlib.Path = STATE_PATH) -> dict[str, float]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {str(k): float(v) for k, v in raw.items()}
    except (OSError, ValueError, TypeError):
        pass
    return {}


def _save_state(state: dict[str, float], path: pathlib.Path = STATE_PATH) -> None:
    try:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def record_turn_start(
    conversation_id: str,
    now: float | None = None,
    path: pathlib.Path = STATE_PATH,
) -> None:
    if not conversation_id:
        return
    now = time.time() if now is None else now
    state = {
        k: v for k, v in _load_state(path).items() if (now - v) < STATE_TTL_SECONDS
    }
    state[conversation_id] = now
    _save_state(state, path)


def pop_turn_elapsed(
    conversation_id: str,
    now: float | None = None,
    path: pathlib.Path = STATE_PATH,
) -> float | None:
    if not conversation_id:
        return None
    now = time.time() if now is None else now
    state = _load_state(path)
    started = state.pop(conversation_id, None)
    _save_state(state, path)
    if started is None:
        return None
    return max(0.0, now - started)


def decide_notification(
    payload: dict,
    elapsed: float | None = None,
    min_seconds: float | None = None,
) -> tuple[str, str] | None:
    """Return (color_alias, desktop_message) or None to stay silent."""
    reason = str(payload.get("terminationReason") or "").strip().upper()
    error = str(payload.get("error") or "").strip()
    threshold = min_duration_seconds() if min_seconds is None else min_seconds

    if reason == "USER_CANCELED":
        return None
    if error or reason in ERROR_REASONS:
        detail = f"Antigravity: erro ({reason or 'ERROR'})"
        return ("error", detail)

    if elapsed is not None and elapsed < threshold:
        return None

    suffix = f" ({int(round(elapsed))}s)" if elapsed is not None else ""
    if reason in ("", "NO_TOOL_CALL", "TERMINAL_STEP_TYPE", "INJECTED_RESPONSE"):
        return ("ok", f"Antigravity: tarefa concluida{suffix}")
    return ("warn", f"Antigravity: finalizado ({reason}){suffix}")


def handle_payload(
    payload: dict,
    now: float | None = None,
    state_path: pathlib.Path = STATE_PATH,
    min_seconds: float | None = None,
) -> int:
    event = str(payload.get("hookEventName") or "Stop").strip()
    conv_id = str(payload.get("conversationId") or "").strip()

    if event == "PreInvocation":
        if payload.get("invocationNum", 0) == 0:
            record_turn_start(conv_id, now=now, path=state_path)
        return 0

    elapsed = pop_turn_elapsed(conv_id, now=now, path=state_path)
    decision = decide_notification(payload, elapsed=elapsed, min_seconds=min_seconds)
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
    # Strict protojson output: empty object means proceed & inject nothing.
    sys.stdout.write("{}\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
