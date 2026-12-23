# BalatroBridge

BalatroBridge lets LLMs play [Balatro](https://www.playbalatro.com).

## Why it exists

1. **Let LLMs play Balatro.** That was the reason for the project. The mod turns the game into
   plain data, so a model can read the state as JSON and send back a move, with no screenshots or
   clicking. The HTTP server, command-line client and agent skill grew around it.
2. **Then an auto bot.** `bot.py` uses the same mod to play whole runs by calculation, with no AI
   model involved.
3. **Then a custom harness for testing.** `harness/` plays run after run with any OpenAI-compatible
   LLM server and records the wins and losses, so models and prompts can be compared. It includes a
   simple rule bot as a baseline.

## How it fits together

```
Balatro + mod  <->  state.json / cmd.txt / reply.json  <->  server.py  <->  client.py, harness, agents
                                                       <->  bot.py, bridge.py (no server needed)
```

## What's here

| path | what |
|---|---|
| `mod/BalatroBridge/` | the mod: writes the game state to a file and runs commands from another |
| `server.py` | HTTP API in front of those files, so other machines can play |
| `client.py` | command-line client for the server |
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
   path, or edit `DEFAULT_DIR` at the top of `main.lua`.
3. Start Balatro. `state.json` appears in this folder once the mod is running.

## Use

Let the bot play (it carries on a saved run, or starts a Red Deck run):

```
uv run bot.py
uv run bot.py --stats
```

Or start the server and play from the command line:

```
uv run server.py
uv run client.py state
```

The server creates `token.txt` on first start. Set `BALATRO_TOKEN` to its contents before using the
client, and `BALATRO_URL` if the server is on another machine. `uv run client.py --help` lists every command.

Only let one player act at a time: the bot, the harness and agents all control the same game.

**Network:** the server listens on your whole LAN by default, over plain HTTP. Set
`BALATRO_HOST=127.0.0.1` to keep it to this machine, and don't expose the port to the internet.

## Tests

```
uv run harness/tests/test_harness.py
```

They run against a fake game and a fake LLM, so neither is needed.

## License

[MIT](LICENSE). Balatro belongs to LocalThunk; none of its code or assets are included here.
