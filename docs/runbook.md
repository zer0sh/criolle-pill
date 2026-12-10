# System Runbook for the Criolle Pill (Ollama engine)

This runbook describes the system so that a simple model (one without tool
calling support) can be given a single prompt containing enough instructions
to carry out common tasks. Use it as the system prompt / guidelines for
simple models.

## Environment

- OS: Debian 13 (trixie)
- Display: Hyprland (Wayland)
- Ollama server: http://127.0.0.1:11434
- Criolle Pill engines: Claude Code, OpenCode, Ollama

## Ollama models and tool support

Models that support tool calling (verified with `ollama show <model>`):

- granite3.1-moe:1b
- qwen2.5-coder:0.5b
- qwen2.5-coder:3b
- llama3.2:3b
- qwen2.5-coder:7b

Models that do not support tool calling (chat only):

- gemma3n:e2b
- phi3:mini
- qwen3.5:cloud
- gemma:2b
- kimi-k2.5:cloud
- deepseek-coder-v2

## Agent tools (only available with tool-supporting models)

The Ollama engine provides these tools to the model:

- `read_file` (path, optional `start_line` / `end_line`)
- `list_dir` (optional path)
- `write_file` (path, content)
- `edit_file` (path, old_string, new_string)
- `run_command` (command, optional timeout)

The working directory defaults to the home directory (`~`). Relative
paths resolve against it.

## One-line prompts (copy-paste)

When using a simple model (no tool support), send one of these as the
message. The model should respond with the command(s) to run (it cannot
execute them itself):

- Create a file `notes.txt` in the current directory with the content `Hola`:

  "Create a file named notes.txt in the current directory with the content Hola"

- List the files in the current directory:

  "List the files in the current directory"

- Read the file `notes.txt`:

  "Read the file notes.txt"

- Mute the PC (PulseAudio default sink):

  "Mute the PC by running: pactl set-sink-mute @DEFAULT_SINK@ 1"

- Unmute the PC:

  "Unmute the PC by running: pactl set-sink-mute @DEFAULT_SINK@ 0"

- Run a shell command, for example `echo hello`:

  "Run the command echo hello"

## Notes

- With tool-supporting models, the agent can call the tools directly (the
  model decides).
- Background tasks are read-only: `write_file`, `edit_file` and
  `run_command` are refused.
