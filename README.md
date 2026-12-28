# LED Vibe Engine (Python/BLE)

Controla uma fita LED BLE (Magic Home / Flux LED) a partir da saída de áudio do Linux,
com modos reativos, pings visuais, socket local e uma REST API JSON.

## Funcionalidades

- **Modo padrão `AMBIENT` (trabalho/notificações):** brilho ambiente quente com
  cintilação suave, ignorando áudio do sistema para não conflitar com os alertas
  visuais dos agentes.
- **Modos de entretenimento com áudio (sob demanda):** `DYNAMIC` (reatividade
  espectral contínua 250–4000 Hz por todo o espectro de cores) e paletas
  dedicadas (`JAZZ`, `ROCK`, `VAPORWAVE`, `TECHNO`, `LOFI`, `WARM_COLD`,
  `KCD2`, `WAR_ZONE`). Detecta automaticamente o monitor do sink padrão do
  PipeWire/JACK, monitor de hardware ou Easy Effects Sink.
- Modos disponíveis: `AMBIENT`, `STATIC`, `DYNAMIC`, `JAZZ`, `CHILL`, `PARTY`,
  `RAGE`, `WARM_COLD`, `VAPORWAVE`, `ROCK`, `TECHNO`, `LOFI`, `KCD2`,
  `WAR_ZONE`, `GTA4`.
- Ping visual via socket Unix ou REST API: strobe branco/preto original (duplo
  flash + pausa longa), fade na cor e notificação desktop
  `LED Ping Enviado / Cor: <COR>` (ex.: `Cor: GREEN`).
- REST API local em `127.0.0.1:8080` (configurável por `LED_VIBE_API_HOST` e
  `LED_VIBE_API_PORT`). A API não tem autenticação: só exponha em outra interface
  se a rede for confiável.

> O dispositivo BLE **não** pode estar conectado/gerenciado pelo `bluetoothctl`,
> senão o GATT fica travado e o Python não consegue escrever nas characteristic.

## Instalação

```bash
./install_v2.sh
```

O script cria `.venv`, instala `requirements.txt`, instala o serviço de usuário
`led-vibe-engine` e grava o wrapper `~/.script/run_led.sh`.

## Uso

```bash
# daemon (ou via systemd --user led-vibe-engine)
~/.script/run_led.sh

# controle pelo socket local
~/.script/run_led.sh ping magenta
~/.script/run_led.sh mode ROCK
~/.script/run_led.sh color purple   # força cor gold/purple no modo JAZZ

# script para agentes notificarem via luz (instalado em ~/.local/bin/led-notify)
led-notify green "Build passou"
led-notify error "Falha nos testes"
led-notify wait "Aguardando sua aprovacao"
led-notify --no-desktop cyan "Checkpoint silencioso"
led-notify --status
```

Aliases semânticos aceitos pelo `led-notify`: `ok`/`success`/`done` (`green`),
`error`/`fail` (`red`), `warn`/`warning` (`yellow`), `info` (`blue`),
`wait`/`attention`/`input` (`purple`), `question` (`cyan`), além das cores diretas.

## Hooks zero-token (Antigravity / `agy` CLI / OpenCode)

O `install_v2.sh` instala automaticamente hooks de ciclo de vida que notificam o
LED fora do LLM (sem gastar tokens):

- **Antigravity / `agy` CLI** (`~/.gemini/config/hooks.json` → `led-hook` em `PreInvocation` + `Stop`):
  - `NO_TOOL_CALL` → pisca **verde** (`ok`) apenas se o turno durou **≥ 15s** (`LED_HOOK_MIN_SECONDS`)
  - `ERROR` / `MAX_*` → pisca **vermelho** (`error`) sempre, imediatamente
  - `USER_CANCELED` → silencioso
- **OpenCode** (`~/.config/opencode/plugins/led-notify.js`):
  - `session.idle` → **verde** (`ok`) se a sessão durou **≥ 15s** (`LED_HOOK_MIN_SECONDS`)
  - `session.error` → **vermelho** (`error`) sempre
  - `permission.asked` → **roxo** (`wait`) sempre

## REST API

Todas as rotas aceitam JSON no corpo (POST/PUT) ou query string.

| Método | Rota | Exemplo |
|--------|------|---------|
| GET | `/api/v1/status` | `curl localhost:8080/api/v1/status` |
| GET | `/api/v1/modes` | lista modos e cores jazz |
| POST | `/api/v1/mode` | `curl -X POST localhost:8080/api/v1/mode -d '{"mode":"JAZZ"}'` |
| POST | `/api/v1/color` | `curl -X POST localhost:8080/api/v1/color -d '{"color":"gold"}'` |
| POST | `/api/v1/ping` | `curl -X POST localhost:8080/api/v1/ping -d '{"color":"purple"}'` |
| POST | `/api/v1/set` | `curl -X POST localhost:8080/api/v1/set -d '{"h":0.13,"s":1,"b":0.7}'` |

Os mesmos comandos continuam disponíveis no socket `/tmp/silverblue_led.sock`
(`PING <cor>`, `MODE <modo>`, `COLOR gold|purple`, `SET <h> <s> <b>`).

## Testes

Os testes usam stubs para BLE/PortAudio e não precisam do LED:

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -v
```
