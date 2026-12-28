// OpenCode global plugin: triggers LED notifications on session lifecycle events
// with zero LLM token overhead.
// Installed to: ~/.config/opencode/plugins/led-notify.js

import { execFile } from "node:child_process";
import { homedir } from "node:os";
import { join } from "node:path";

const LED_NOTIFY_BIN = join(homedir(), ".local", "bin", "led-notify");

function notifyLed(color, message) {
  try {
    const child = execFile(
      LED_NOTIFY_BIN,
      [color, message],
      { timeout: 3000 },
      () => {},
    );
    child.unref();
  } catch {
    // Never break OpenCode if the LED service is offline.
  }
}

export const LedNotifyPlugin = async () => {
  return {
    event: async ({ event }) => {
      if (!event || !event.type) return;
      if (event.type === "session.idle") {
        notifyLed("ok", "OpenCode: tarefa concluida");
      } else if (event.type === "session.error") {
        notifyLed("error", "OpenCode: erro na sessao");
      } else if (event.type === "permission.asked") {
        notifyLed("wait", "OpenCode: aguardando permissao");
      }
    },
  };
};
