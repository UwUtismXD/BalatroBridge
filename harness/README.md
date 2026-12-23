# Balatro harness

Plays Balatro run after run with any OpenAI-compatible LLM server and records wins and losses.
It replaces the agent + skill setup. `server.py` and the mod are used as they are.

```
Balatro + mod  <->  server.py  <->  harness.py  <->  your LLM server
```

## Use

1. Start Balatro and `uv run server.py`, as before. No other agent may be playing.
2. Set `llm.base_url` in `config.toml`. If the server needs a key, put it in the `LLM_API_KEY` environment variable.
3. From this folder:

```
uv run harness.py check                  # test both connections and see the exact prompt; makes no moves
uv run harness.py run --runs 1           # one trial run
uv run harness.py run --hours 8          # the night
uv run harness.py report                 # results so far
uv run harness.py run --runs 20 --bot    # baseline: simple rule bot, no LLM
```

On another machine: copy this folder, then set `BALATRO_URL` (http://game-pc:8765) and `BALATRO_TOKEN`.

`--hours` starts no new run after that time but finishes the current one. Ctrl+C is safe: the run
stays saved and the next `run` resumes it. Turn off sleep on the PC.

## How context works

Every move is a fresh request: `system_prompt.md` + one message with the current state. Nothing piles
up, so move 1000 costs the same as move 1. The model's only memory is a short notes field it can
rewrite, plus its last few moves. Sizes and optional parts are under `[context]` in `config.toml`,
strategy is in `system_prompt.md`. Change `label` when you change the prompt and the report keeps
the versions apart.

"Best plays" are calculated by the harness, before jokers. Set `assist = false` to see how the model
does without that help.

## Safety

- Plays only on `profile_slot`. It never replaces a run it didn't start unless you add `--abandon-existing`.
- Stops if the game turns out to be in someone else's run.
- Illegal moves are sent back to the model with the reason. After 3 tries a rule bot makes that one move, and
  the report shows how often. 10 in a row stops the session.
- If the LLM server drops, it waits. If the game drops, it waits, then resumes the same run. It can restart the
  game itself if you set `restart_cmd`.

## Files

| file | what |
|---|---|
| `data/results.jsonl` | one line per finished run |
| `data/runs/*.jsonl` | every prompt, reply and move |
| `harness.py` | the loop: starting, resuming, retries, recording |
| `prompt.py` | state to text, reply to command |
| `hands.py` | poker hand maths |
| `game.py`, `llm.py` | the two connections |
| `bot.py` | the rule bot |
| `tests/` | `uv run tests/test_harness.py`, runs against a fake game and fake LLM |
