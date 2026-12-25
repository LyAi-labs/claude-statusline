# claude-statusline

A capsule-style status line for [Claude Code](https://code.claude.com/docs/en/statusline). One Python file, no dependencies.

![claude-statusline](media/preview.png)

It shows, on one line:

- **Where you are**: a label for the project (yours, or the folder name) and an optional role. Projects you list under `highlight` get a red badge and a white capsule, so you notice when you're working somewhere that matters.
- **Context left**: free tokens and % used, green → amber → red, with a "compact soon" hint near the limit.
- **Device** (optional): which machine you're typing from, if you give it a probe command.
- **Live subagents**: how many are running right now.

## Install

```sh
curl -fsSLo ~/.claude/statusline.py https://raw.githubusercontent.com/LyAi-labs/claude-statusline/main/statusline.py
chmod +x ~/.claude/statusline.py
```

Then in `~/.claude/settings.json`:

```json
{ "statusLine": { "type": "command", "command": "~/.claude/statusline.py" } }
```

Needs Python ≥ 3.8 and a [Nerd Font](https://www.nerdfonts.com/) in your terminal for the capsule edges.

## Configure (optional)

`~/.config/claude-statusline/config.json` (or `$CLAUDE_STATUSLINE_CONFIG`):

```json
{
  "labels":       { "/home/me/work/api": "API" },
  "labels_exact": { "/srv/prod": "PROD" },
  "roles":        { "API": "backend" },
  "default_role": "Claude Code",
  "highlight":    ["PROD"],
  "highlight_badge": "!",
  "device_command": [],
  "keys": true,
  "extra_keys": [{ "icon": "📞", "key": "Alt+L", "label": "Call", "hide_on": ["phone"] }],
  "export_rate_limits": true
}
```

| Key | What it does |
|---|---|
| `labels` | Label for a directory and everything under it. |
| `labels_exact` | Label for one exact directory. |
| `roles` / `default_role` | Small text after the label. |
| `highlight` | Labels drawn with the red badge and white capsule. |
| `highlight_badge` | The badge: one or two characters (default `!`), or `swiss` for a Swiss flag. The flag needs a font with the Unicode 13 "Symbols for Legacy Computing" block. |
| `device_command` | argv of a probe. It gets an output path and must write `{"eq": "laptop", "online": true}`. It runs detached and is cached for 60 s, so the status line never waits for it. |
| `keys` | Show key hints when a device is online: Alt+V (files) and Alt+R (voice), which [taildrop-band](https://github.com/LyAi-labs/taildrop-band) provides. Set it to `false` if you don't use it. |
| `extra_keys` | Up to four more hints for shortcuts of your own. `hide_on` lists the device names where a hint is not shown. The status line only displays them: it does not bind the keys. Needs `keys`. |
| `export_rate_limits` | Write the 5-hour/weekly `rate_limits` to a private file other tools can read. One file per account, so several accounts don't overwrite each other. [lyai-context-meter](https://github.com/LyAi-labs/lyai-context-meter) reads it. |

## Security

The status line runs on every redraw with input it does not control, so it is written defensively:

- Every outside string (paths, device names) is stripped of control characters, so a crafted directory name can't inject terminal escape sequences.
- State lives in `$XDG_RUNTIME_DIR/claude-statusline` (or `~/.cache/…`), created `0700` and checked for ownership. Files are written `0600` with `O_NOFOLLOW` and an atomic rename. Nothing goes to a shared `/tmp`.
- The device probe is an argv list, never a shell string.

Found a problem? Report it privately from the **Security** tab (Report a vulnerability).

## License

MIT. Independent community project, not affiliated with Anthropic.
