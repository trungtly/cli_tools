# cli_tools

Lightweight, read-only CLI tools for searching and reading from SaaS platforms. No dependencies beyond Python stdlib and standard Unix tools.

## Tools

### [slackcat](slackcat/)

Search Slack messages and retrieve full conversation context using browser session tokens.

```bash
./slackcat.py search "deployment error" 50 --md
./slackcat.py conversations "api discussion" --md
./slackcat.sh threads "https://your-workspace.slack.com/archives/C123/p1234567890"
```

Two implementations:
- `slackcat.py` - Python 3 (recommended)
- `slackcat.sh` - Bash + curl + jq

### [atlassiancat](atlassiancat/)

Search Jira issues, read Confluence pages, track activity, and ask Rovo AI questions.

```bash
./atlassiancat.py search jira "project = PROJ AND status = Open"
./atlassiancat.py search confluence 'text ~ "migration"' --space DEV
./atlassiancat.py rovo "What are the recent architecture decisions?"
```

## Design Principles

- **Read-only** - No modifications, no posting, no side effects
- **Zero dependencies** - Python stdlib only (bash version uses curl + jq)
- **Environment-based auth** - Credentials via environment variables, never hardcoded
- **LLM-friendly output** - JSON default, markdown option (`--md`) for human/AI readability
- **Corporate-proxy aware** - SSL verification fallback for environments with traffic inspection

## Quick Start

```bash
git clone https://github.com/yourusername/cli_tools.git
cd cli_tools

# Set up credentials (see each tool's README)
export SLACK_TOKEN="xoxc-..."
export SLACK_COOKIE="d=xoxd-..."
export ATLASSIAN_EMAIL="you@example.com"
export ATLASSIAN_API_TOKEN="..."
export ATLASSIAN_SITE="https://your-domain.atlassian.net"

# Use
./slackcat/slackcat.py search "hello world" --md
./atlassiancat/atlassiancat.py search jira "status = Open" --limit 10
```

## License

MIT
