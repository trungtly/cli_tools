# slackcat

Read-only Slack search CLI. Search messages, retrieve conversation threads, and look up user/channel info.

## Requirements

- bash, curl, jq (for slackcat.sh)
- Python 3.7+ (for slackcat.py)

## Setup

```bash
export SLACK_TOKEN="xoxc-..."
export SLACK_COOKIE="d=xoxd-..."
```

Get tokens from Chrome DevTools:
1. DevTools (F12) -> Application -> Local Storage -> `https://app.slack.com` -> `localConfig_v2` -> copy `token`
2. DevTools -> Cookies -> cookie `d` -> untick "Show URL-decoded" -> copy Value

## Usage

```bash
# Search messages
./slackcat.py search "deployment error" 50 --md

# Get conversation threads
./slackcat.py conversations "api discussion" 20 --md

# Get thread from URL
./slackcat.py conversations "https://your-workspace.slack.com/archives/C123/p1234567890" --md

# Look up user or channel
./slackcat.py info "@alice"
./slackcat.py info "#engineering"
```

## Search Operators

| Operator | Example |
|----------|---------|
| `from:@user` | Messages from a user |
| `in:#channel` | Messages in a channel |
| `after:YYYY-MM-DD` | After a date |
| `before:YYYY-MM-DD` | Before a date |
| `has:link` | Messages with links |
| `has:file` | Messages with files |

## Output Formats

- `--json` (default) - Structured JSON output
- `--md` - Markdown format, more readable for humans and LLMs

## Notes

- Read-only, no posting or modifications
- Uses browser session tokens, not OAuth app tokens
- Tokens expire on logout, refresh from DevTools

## Rate Limits

Browser session tokens have separate, more lenient rate limits than official Slack apps.
Current delays: 0.3s between thread fetches, 3s between search pages.
