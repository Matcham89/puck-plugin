#!/bin/sh
# Put `puck` on PATH and install /puck for Claude Code and opencode. Re-run after editing commands/puck.md.
set -e
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p ~/.local/bin ~/.claude/commands ~/.config/opencode/command
ln -sf "$here/puck" ~/.local/bin/puck
ln -sf "$here/commands/puck.md" ~/.claude/commands/puck.md
ln -sf "$here/commands/puck-split.md" ~/.claude/commands/puck-split.md
# opencode: same prompt, but the worker it starts is opencode; the allowed-tools key is Claude's
sed -e '/^allowed-tools:/d' -e 's/puck start </puck start --harness opencode </' "$here/commands/puck.md" > ~/.config/opencode/command/puck.md
sed -e '/^allowed-tools:/d' -e 's/`puck plan run <name>`/`puck plan run <name> --harness opencode`/' "$here/commands/puck-split.md" > ~/.config/opencode/command/puck-split.md
echo "installed: puck, /puck and /puck-split (claude, opencode)"
