# BalatroBridge

BalatroBridge lets LLMs play [Balatro](https://www.playbalatro.com).

## Why it exists

1. **Let LLMs play Balatro.** That was the reason for the project. The mod turns the game into
   plain data, so a model can read the state as JSON and send back a move, with no screenshots or
   clicking. The built-in HTTP server, command-line client and agent skill grew around it.
2. **Then an auto bot.** `bot.py` uses the same mod to play whole runs by calculation, with no AI
   model involved.
3. **Then a custom harness for testing.** `harness/` plays run after run with any OpenAI-compatible
   LLM server and records the wins and losses, so models and prompts can be compared. It includes a
   simple rule bot as a baseline.

## How it fits together

```
Balatro + mod  <->  HTTP server inside the mod          <->  client.py, harness, agents
               <->  state.json / cmd.txt / reply.json  <->  bot.py, bridge.py
```

## What's here

| path | what |
|---|---|
| `mod/BalatroBridge/` | the mod: shares the game state and runs commands, over HTTP (`server.lua`) or files |
| `client.py` | command-line client for the mod's server |
| `bridge.py` | same commands as the client, straight through the files |
| `bot.py` | plays whole runs by calculation, no AI model involved |
| `harness/` | plays run after run with any OpenAI-compatible LLM server ([README](harness/README.md)) |
| `balatro-player/` | agent skill for playing over the API ([API reference](balatro-player/references/api.md)) |

## Setup

You need your own copy of Balatro, [Lovely](https://github.com/ethangreen-dev/lovely-injector),
[Steamodded](https://github.com/Steamodded/smods) and [uv](https://docs.astral.sh/uv/).
The Python tools use only the standard library.

1. Copy `mod/BalatroBridge` into `%APPDATA%\Balatro\Mods`.
2. Tell the mod where this folder is: set the `BALATRO_BOT_DIR` environment variable to its full
   path, or edit `DEFAULT_DIR` at the top of `main.lua`. Do this again if you move the folder.
3. Start Balatro. The server starts with it, and `state.json` and `token.txt` appear in this folder.

### The token

AIs and other clients need a token to connect. The mod creates one the first time it runs and saves it in
**`token.txt` in this folder**, next to this README (or in `BALATRO_BOT_DIR`, if you set that). Give an AI
the contents of that file and the address `http://<this-pc>:8765`. The file is ignored by git: keep it private.
To get a new token, delete the file and restart the game.

## Use

Only the server starts with the game. The bot is separate and plays only when you start it (it carries on a saved run, or starts a Red Deck run):

```
uv run bot.py
uv run bot.py --stats
```

Or play from the command line. Log in once with the contents of `token.txt`, using the game PC's address
if it's another machine:

```
uv run client.py login http://127.0.0.1:8765 <token>
uv run client.py state
uv run client.py do "sell 1; buy 2; next"
```

`do` plays several moves in one go, `next` goes from the shop straight into the next blind, and winning a
hand cashes out by itself. That keeps the number of turns an AI needs low.

`uv run client.py --help` lists every command.

Only let one player act at a time: the bot, the harness and agents all control the same game.

**Network:** while the game is open, the server listens on your whole LAN over plain HTTP. Don't expose
the port to the internet. To change it, set these environment variables, then restart Steam and the game:

| variable | default | |
|---|---|---|
| `BALATRO_HOST` | `0.0.0.0` | `127.0.0.1` keeps the server to this machine |
| `BALATRO_PORT` | `8765` | `0` turns the server off |
| `BALATRO_TOKEN` | | used instead of `token.txt` |

If nothing can connect, look in `bridge.log`. It says so when another program already has the port.

## Tests

```
uv run harness/tests/test_harness.py
```

These run against a fake game and a fake LLM, so neither is needed.

```
uv run tests/test_server.py
```

These test the mod's server with the Lua that ships with Balatro, so Balatro and Steamodded have to be
installed (Windows only). To run them elsewhere, see the top of the file.

## License

[MIT](LICENSE). Balatro belongs to LocalThunk; none of its code or assets are included here.
