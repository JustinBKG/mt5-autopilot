# Working in this repository

The `mt5` plugin (MetaTrader 5 for Claude Code and bcode). This repo is **public** and is
where the plugin is developed. Users do **not** install it from here: they install it from
the `bonkoungou` marketplace, `github.com/JustinBKG/agent-plugins`:

```
/plugin marketplace add JustinBKG/agent-plugins
/plugin install mt5@bonkoungou
```

That marketplace only points to this repo: folder `plugins/mt5`, at a release **tag**. So a
change pushed to `main` reaches **no one** until it is released as below.

## Releasing a new version

1. Raise the version, the same number in both places:
   - `plugins/mt5/.claude-plugin/plugin.json` → `"version"`
   - `plugins/mt5/server/mt5_server.py` → `SERVER_VERSION`
   and update the Roadmap in `README.md` ("(this version)").
2. Check: `python3 -m unittest discover -s tests` and `claude plugin validate . --strict`.
3. Commit, then tag the commit `mt5--v<version>` (e.g. `mt5--v0.6.0`) and push with tags:
   `git push origin main --tags`.
4. In the marketplace repo (local copy `~/webApps/bonkoungoutech/plugins`, GitHub
   `JustinBKG/agent-plugins`), edit `.claude-plugin/marketplace.json`, the `mt5` entry: set
   `source.ref` to the new tag and `version` to the new version. Run `claude plugin validate .`
   there, commit and push.
5. Users get it with `/plugin marketplace update bonkoungou` (or automatically, if they
   turned on auto-update for the marketplace).

Never move or delete a tag that was pushed: installed copies are pinned to it. A fix is a new
version.

## Rules

- Commits use the GitHub noreply address `139760341+JustinBKG@users.noreply.github.com`
  (public repo). Check `git config user.email` and, before pushing,
  `git log --format='%h %ae %ce' origin/main..HEAD`.
- Never commit anything secret: broker logins, passwords, account numbers, `.env`.
- The plugin's id is `mt5@bonkoungou`: keep the plugin's `name` as `mt5`.
- `.claude-plugin/marketplace.json` in this repo is for development only (installing from a
  local copy); do not tell users to use it.

## Claude Code and bcode

- The `mt5` command finds the plugin after an update in Claude Code's folder
  (`~/.claude/plugins`) or bcode's (`~/.local/share/bcode/plugins`), taking the most recently
  installed copy.
- Known gap: the unattended runner (`scripts/autotrade.sh`, `scripts/robots.py`) reads the plugin's
  settings from Claude Code's `~/.claude/settings.json` (`pluginConfigs["mt5@..."]`) and runs
  Claude strategies with the `claude` command. Where bcode keeps plugin settings is not handled yet.
