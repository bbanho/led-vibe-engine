#!/usr/bin/env python3
"""Agent-friendly CLI to notify via the Bluetooth LED strip.

Stdlib-only (no virtualenv required). Sends commands to the local LED Vibe
Engine over the Unix socket (/tmp/silverblue_led.sock) with automatic fallback
to the local REST API (http://127.0.0.1:8080/api/v1/*).

Examples:
    led-notify green "Build passou"
    led-notify error "Falha nos testes"
    led-notify purple "Aguardando aprovacao"
    led-notify --no-desktop cyan "Checkpoint"
    led-notify --mode DYNAMIC
    led-notify --status
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
from urllib.error import URLError
from urllib.request import Request, urlopen

SOCKET_PATH = os.environ.get("LED_VIBE_SOCKET", "/tmp/silverblue_led.sock")
API_HOST = os.environ.get("LED_VIBE_API_HOST", "127.0.0.1")
API_PORT = os.environ.get("LED_VIBE_API_PORT", "8080")
API_BASE = f"http://{API_HOST}:{API_PORT}/api/v1"

COLOR_ALIASES = {
    "ok": "green",
    "success": "green",
    "done": "green",
    "pass": "green",
    "error": "red",
    "fail": "red",
    "failed": "red",
    "alert": "red",
    "warn": "yellow",
    "warning": "yellow",
    "info": "blue",
    "wait": "purple",
    "waiting": "purple",
    "attention": "purple",
    "input": "purple",
    "question": "cyan",
}

VALID_COLORS = {
    "green",
    "red",
    "blue",
    "cyan",
    "magenta",
    "yellow",
    "white",
    "wine",
    "gold",
    "purple",
}


def resolve_color(raw: str) -> str:
    key = str(raw or "green").strip().lower()
    return COLOR_ALIASES.get(key, key)


def send_unix_socket(message: str, socket_path: str = SOCKET_PATH) -> bool:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(2.0)
            sock.connect(socket_path)
            sock.sendall(message.encode("utf-8"))
        return True
    except OSError:
        return False


def send_http(path: str, payload: dict | None = None, method: str = "POST") -> tuple[bool, dict | None]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = Request(f"{API_BASE}{path}", data=data, headers=headers, method=method)
    try:
        with urlopen(req, timeout=3.0) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            return 200 <= resp.status < 300, body
    except (URLError, OSError, ValueError):
        return False, None


def send_desktop_notification(title: str, body: str) -> None:
    try:
        subprocess.run(
            [
                "notify-send",
                "-a",
                "Silverblue LED",
                "-i",
                "dialog-information",
                title,
                body,
            ],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="led-notify",
        description="Envia notificacoes visuais para a fita LED Bluetooth (uso por agentes ou terminal).",
    )
    parser.add_argument(
        "color",
        nargs="?",
        default="green",
        help="Cor ou alias semantico (green/ok, red/error, yellow/warn, blue/info, purple/wait, cyan, magenta, white, gold, wine).",
    )
    parser.add_argument(
        "message",
        nargs="?",
        default="LED Ping Enviado",
        help="Texto opcional para a notificacao desktop.",
    )
    parser.add_argument(
        "--mode",
        help="Muda o modo do LED (ex: DYNAMIC, JAZZ, ROCK, KCD2, STATIC) em vez de enviar ping.",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="Mostra o status atual do LED Vibe Engine em JSON.",
    )
    parser.add_argument(
        "--no-desktop",
        action="store_true",
        help="Nao envia notificacao desktop (notify-send), apenas pisca o LED.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.status:
        ok, body = send_http("/status", method="GET")
        if not ok or body is None:
            print("Erro: LED Vibe Engine nao respondeu em " + API_BASE, file=sys.stderr)
            return 1
        print(json.dumps(body, ensure_ascii=False, indent=2))
        return 0

    if args.mode:
        mode = args.mode.strip().upper()
        ok = send_unix_socket(f"MODE {mode}")
        if not ok:
            ok, _ = send_http("/mode", {"mode": mode}, method="POST")
        if not ok:
            print("Erro: nao foi possivel conectar ao LED Vibe Engine.", file=sys.stderr)
            return 1
        if not args.no_desktop:
            send_desktop_notification(f"Alterando modo para {mode}", "Comando: MODE")
        print(f"OK: MODE {mode}")
        return 0

    color = resolve_color(args.color)
    if color not in VALID_COLORS:
        print(
            f"Erro: cor invalida '{args.color}'. Opcoes: {', '.join(sorted(VALID_COLORS))}",
            file=sys.stderr,
        )
        return 2

    ok = send_unix_socket(f"PING {color}")
    if not ok:
        ok, _ = send_http("/ping", {"color": color}, method="POST")
    if not ok:
        print("Erro: nao foi possivel conectar ao LED Vibe Engine.", file=sys.stderr)
        return 1

    if not args.no_desktop:
        send_desktop_notification(args.message, f"Cor: {color.upper()}")
    print(f"OK: PING {color}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
