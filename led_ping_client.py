#!/usr/bin/env python3
import asyncio
import sys
import socket
import subprocess

SOCKET_PATH = "/tmp/silverblue_led.sock"

async def send_ping(cmd_arg="green", extra_arg="LED Ping Enviado"):
    # Lista de modos suportados
    modes = ["AMBIENT", "STATIC", "DYNAMIC", "WARM_COLD", "VAPORWAVE", "WAR_ZONE", "ROCK", "JAZZ", "TECHNO", "LOFI", "KCD2", "GTA4"]

    if cmd_arg.upper() == "MODE" and extra_arg.upper() in modes:
        message = f"MODE {extra_arg.upper()}"
    elif cmd_arg.upper() in modes:
        message = f"MODE {cmd_arg.upper()}"
    elif cmd_arg.lower() == "color":
        message = f"COLOR {extra_arg.lower()}"
    elif cmd_arg.lower() == "set" and len(sys.argv) >= 5:
        h, s, b = sys.argv[2], sys.argv[3], sys.argv[4]
        message = f"SET {h} {s} {b}"
    else:
        message = f"PING {cmd_arg}"

    # Enviar Notificação GNOME (texto original: "Cor: GREEN")
    try:
        if message.startswith("PING "):
            title, body = extra_arg, f"Cor: {cmd_arg.upper()}"
        elif cmd_arg.upper() == "MODE":
            title, body = f"Alterando modo para {extra_arg}", "Comando: MODE"
        else:
            title, body = extra_arg, f"Comando: {cmd_arg.upper()}"
        subprocess.run([
            "notify-send",
            "-a", "Silverblue LED",
            "-i", "dialog-information",
            title,
            body,
        ])
    except Exception:
        pass

    # Enviar Comando Socket
    try:
        reader, writer = await asyncio.open_unix_connection(SOCKET_PATH)
        writer.write(message.encode())
        await writer.drain()
        writer.close()
        await writer.wait_closed()
        print(f"✅ Comando enviado: {message}")
    except Exception as e:
        print(f"❌ Erro ao conectar: {e}")

if __name__ == "__main__":
    arg1 = sys.argv[1] if len(sys.argv) > 1 else "magenta"
    arg2 = sys.argv[2] if len(sys.argv) > 2 else "LED Ping Enviado"
    asyncio.run(send_ping(arg1, arg2))
