// OpenCode global plugin: triggers LED notifications on session lifecycle events
// with zero LLM token overhead.
// Installed to: ~/.config/opencode/plugins/led-notify.js

import { execFile } from "node:child_process";
import { homedir } from "node:os";
import { join } from "node:path";

const LED_NOTIFY_BIN = join(homedir(), ".local", "bin", "led-notify");
const MIN_SECONDS = Math.max(
  0,
  Number.parseFloat(process.env.LED_HOOK_MIN_SECONDS || "15") || 15,
);

const sessionStarts = new Map();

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
      const sessionId =
        event.sessionId || event.properties?.sessionID || event.properties?.id || "default";

      if (event.type === "session.error") {
        sessionStarts.delete(sessionId);
        notifyLed("error", "OpenCode: erro na sessao");
        return;
      }

      if (event.type === "permission.asked") {
        notifyLed("wait", "OpenCode: aguardando permissao");
        return;
      }

      if (event.type === "session.idle") {
        const started = sessionStarts.get(sessionId);
        sessionStarts.delete(sessionId);
        if (started !== undefined) {
          const elapsed = (Date.now() - started) / 1000;
          if (elapsed < MIN_SECONDS) return;
          notifyLed("ok", `OpenCode: tarefa concluida (${Math.round(elapsed)}s)`);
        } else {
          notifyLed("ok", "OpenCode: tarefa concluida");
        }
        return;
      }

      if (
        (event.type === "session.updated" || event.type === "message.updated") &&
        !sessionStarts.has(sessionId)
      ) {
        sessionStarts.set(sessionId, Date.now());
      }
    },
  };
};
