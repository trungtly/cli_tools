# atlassiancat

Read-only Atlassian CLI for Jira and Confluence. Search issues, read pages, track activity, and ask Rovo AI questions.

## Requirements

- Python 3.7+ (stdlib only, no pip dependencies)
- Optional: pandoc or lynx for better HTML-to-text conversion

## Setup

```bash
export ATLASSIAN_EMAIL="you@example.com"
export ATLASSIAN_API_TOKEN="your_token_here"
export ATLASSIAN_SITE="https://your-domain.atlassian.net"
```

Get an API token from https://id.atlassian.com/manage-profile/security/api-tokens

## Usage

```bash
# Search Jira (JQL)
./atlassiancat.py search jira "project = PROJ AND status = Open"

# Search Confluence (CQL)
./atlassiancat.py search confluence 'text ~ "docker"' --space DEV

# Get issue details
./atlassiancat.py issue PROJ-123 --comments --changelog

# Get Confluence page
./atlassiancat.py page 12345678

# User/project/space info
./atlassiancat.py info user john.doe@example.com
./atlassiancat.py info project PROJ
./atlassiancat.py info space DEV

# Recent activity
./atlassiancat.py activity jira --since -7d --project PROJ
./atlassiancat.py activity confluence --space DEV --since -3d

# Attachments
./atlassiancat.py attachments PROJ-123

# Ask Rovo AI
./atlassiancat.py rovo "What are the recent decisions about database migration?"
```

## Commands

| Command | Description |
|---------|-------------|
| `search jira <JQL>` | Search Jira issues |
| `search confluence <CQL>` | Search Confluence pages |
| `issue <KEY>` | Get issue details |
| `page <ID>` | Get Confluence page content |
| `info user/project/space` | Get entity info |
| `activity jira/confluence` | Recent activity |
| `attachments <KEY>` | List/download attachments |
| `rovo <question>` | Ask Rovo AI |

## Notes

- Read-only, no creating/editing/deleting
- Subject to Atlassian API rate limits
- SSL fallback for corporate proxy environments
- User account IDs cached locally for performance
