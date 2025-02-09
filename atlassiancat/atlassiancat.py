#!/usr/bin/env python3
"""atlassiancat - Atlassian Read-Only CLI

A minimal CLI for reading Jira issues, Confluence pages, and asking Rovo AI."""

import argparse
import base64
import json
import os
import re
import ssl
import subprocess
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import quote_plus
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

CACHE_DIR = Path(__file__).parent / "data"
CACHE_DIR.mkdir(exist_ok=True)
USERS_CACHE = CACHE_DIR / "atlassiancat_users_cache.json"


def _ssl_context():
    """Create SSL context for corporate proxy environments.

    Returns unverified context if SSL_CERT_FILE is set (Netskope/corporate proxy),
    otherwise None (use system defaults).
    """
    if os.getenv('SSL_CERT_FILE'):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    return None


class Config:
    """Atlassian API configuration"""

    def __init__(self):
        self.email = os.getenv("ATLASSIAN_EMAIL")
        self.token = os.getenv("ATLASSIAN_API_TOKEN")
        self.site = os.getenv("ATLASSIAN_SITE", "").rstrip("/")

        if not all([self.email, self.token, self.site]):
            sys.exit(
                "Error: Missing env vars: ATLASSIAN_EMAIL, ATLASSIAN_API_TOKEN, ATLASSIAN_SITE"
            )

        self.jira_base = f"{self.site}/rest/api/3"
        self.confluence_base = f"{self.site}/wiki/rest/api"

        # Create auth header
        auth_str = f"{self.email}:{self.token}"
        b64_auth = base64.b64encode(auth_str.encode()).decode()
        self.auth_header = f"Basic {b64_auth}"


def http_get(url, config):
    """Make authenticated GET request, return JSON"""
    req = Request(url)
    req.add_header("Authorization", config.auth_header)
    req.add_header("Accept", "application/json")

    context = _ssl_context()

    try:
        with urlopen(req, timeout=60, context=context) as response:
            return json.loads(response.read().decode())
    except HTTPError as e:
        body = e.read().decode()
        # Try to parse JSON error message
        try:
            error_data = json.loads(body)
            error_msg = error_data.get('message', body)
            sys.exit(f"Error: HTTP {e.code} for {url}\n{error_msg}")
        except:
            sys.exit(f"Error: HTTP {e.code} for {url}\n{body}")
    except URLError as e:
        # Check if it's an SSL error and retry with unverified context
        if 'SSL' in str(e.reason) or 'CERTIFICATE' in str(e.reason):
            print(f"Warning: SSL verification failed for {url}, using unverified context", file=sys.stderr)
            context = ssl._create_unverified_context()
            try:
                with urlopen(req, timeout=60, context=context) as response:
                    return json.loads(response.read().decode())
            except Exception as retry_error:
                sys.exit(f"Error: Network error for {url}: {retry_error}")
        sys.exit(f"Error: Network error for {url}: {e.reason}")


def download_file(url, output, config):
    """Download binary file"""
    req = Request(url)
    req.add_header("Authorization", config.auth_header)

    context = _ssl_context()

    try:
        with urlopen(req, timeout=60, context=context) as response:
            output.write_bytes(response.read())
    except URLError as e:
        # Check if it's an SSL error and retry with unverified context
        if 'SSL' in str(e.reason) or 'CERTIFICATE' in str(e.reason):
            print(f"Warning: SSL verification failed, using unverified context", file=sys.stderr)
            context = ssl._create_unverified_context()
            try:
                with urlopen(req, timeout=60, context=context) as response:
                    output.write_bytes(response.read())
                return
            except Exception as retry_error:
                sys.exit(f"Error: Download failed for {url}: {retry_error}")
        sys.exit(f"Error: Download failed for {url}: {e}")
    except HTTPError as e:
        sys.exit(f"Error: Download failed for {url}: {e}")


def load_users_cache():
    """Load user cache"""
    return json.loads(USERS_CACHE.read_text()) if USERS_CACHE.exists() else {}


def save_users_cache(cache):
    """Save user cache"""
    USERS_CACHE.write_text(json.dumps(cache, indent=2))


def resolve_account_id(query, config):
    """Resolve email/name to Jira accountId with caching"""
    if query.startswith("accountId:"):
        return query.split(":", 1)[1]

    cache = load_users_cache()
    normalized = query.lower()

    if normalized in cache:
        return cache[normalized]["accountId"]

    url = f"{config.jira_base}/user/search?query={quote_plus(query)}&maxResults=1"
    resp = http_get(url, config)

    if not resp or not resp[0].get("accountId"):
        sys.exit(f"Error: Unable to resolve user '{query}'")

    account_id = resp[0]["accountId"]
    cache[normalized] = {"accountId": account_id}
    save_users_cache(cache)
    return account_id


def html_to_text(html):
    """Convert HTML to plain text"""
    if not html:
        return ""

    # Try pandoc first, then lynx, fallback to regex
    for cmd in [["pandoc", "-f", "html", "-t", "plain"], ["lynx", "-dump", "-stdin"]]:
        try:
            result = subprocess.run(
                cmd, input=html, capture_output=True, text=True, timeout=30
            )
            if result.returncode == 0:
                return result.stdout
        except (subprocess.SubprocessError, FileNotFoundError):
            continue

    # Fallback: simple tag stripping
    return re.sub(r"<[^>]+>", "", html)


def paginate(base_url, config, limit, page_size, response_key):
    """Generic pagination helper"""
    results = []
    start = 0

    while len(results) < limit:
        max_results = min(page_size, limit - len(results))
        url = base_url.format(start=start, max=max_results)
        resp = http_get(url, config)

        items = resp.get(response_key, [])
        if not items:
            break

        results.extend(items)
        start += len(items)

        total_key = "total" if "total" in resp else "totalSize"
        if start >= resp.get(total_key, 0):
            break

        time.sleep(1)

    return results


def search_jira(args, config):
    """Search Jira with JQL"""
    jql = args.query
    fields = "key,summary,status,assignee,updated"

    base_url = (
        f"{config.jira_base}/search/jql?"
        f"jql={quote_plus(jql)}&startAt={{start}}&maxResults={{max}}&"
        f"fields={quote_plus(fields)}&expand=renderedFields"
    )

    results = paginate(base_url, config, args.limit, 100, "issues")

    output = {
        "query": jql,
        "count": len(results),
        "results": [
            {
                "key": issue["key"],
                "summary": issue["fields"].get("summary"),
                "status": issue["fields"].get("status", {}).get("name") if issue["fields"].get("status") else None,
                "assignee": issue["fields"].get("assignee", {}).get("displayName") if issue["fields"].get("assignee") else "Unassigned",
                "updated": issue["fields"].get("updated"),
                "url": f"{config.site}/browse/{issue['key']}",
            }
            for issue in results
        ],
    }

    print(json.dumps(output, indent=2))


def search_confluence(args, config):
    """Search Confluence with CQL"""
    cql = args.query

    if args.space:
        cql = f'{cql} AND space = "{args.space}"'

    base_url = (
        f"{config.confluence_base}/search?"
        f"cql={quote_plus(cql)}&limit={{max}}&start={{start}}"
    )

    results = paginate(base_url, config, args.limit, 50, "results")

    output = {
        "query": cql,
        "count": len(results),
        "results": [
            {
                "id": item["content"]["id"],
                "title": item["content"]["title"],
                "space": item["content"].get("space", {}).get("key"),
                "type": item["content"]["type"],
                "url": f"{config.site}/wiki{item['content']['_links']['webui']}",
                "excerpt": item.get("excerpt", ""),
            }
            for item in results
        ],
    }

    print(json.dumps(output, indent=2))


def get_issue(args, config):
    """Get Jira issue details"""
    expand = ["renderedFields"]
    if args.comments:
        expand.append("comments")
    if args.changelog:
        expand.append("changelog")

    url = f"{config.jira_base}/issue/{args.issue_key}?expand={','.join(expand)}"
    resp = http_get(url, config)

    output = {
        "key": resp["key"],
        "url": f"{config.site}/browse/{resp['key']}",
        "summary": resp["fields"].get("summary"),
        "status": resp["fields"].get("status", {}).get("name"),
        "assignee": resp["fields"].get("assignee", {}).get("displayName")
        or "Unassigned",
        "reporter": resp["fields"].get("reporter", {}).get("displayName"),
        "priority": resp["fields"].get("priority", {}).get("name"),
        "created": resp["fields"].get("created"),
        "updated": resp["fields"].get("updated"),
        "description": resp.get("renderedFields", {}).get("description", ""),
        "comments": [
            {
                "author": c.get("author", {}).get("displayName")
                or c.get("author", {}).get("name"),
                "created": c.get("created"),
                "body": c.get("body"),
            }
            for c in resp.get("fields", {}).get("comment", {}).get("comments", [])
        ],
        "changelog": [
            {
                "author": h.get("author", {}).get("displayName")
                or h.get("author", {}).get("name"),
                "created": h.get("created"),
                "items": h.get("items", []),
            }
            for h in resp.get("changelog", {}).get("histories", [])
        ],
    }

    print(json.dumps(output, indent=2))


def get_page(args, config):
    """Get Confluence page"""
    url = f"{config.confluence_base}/content/{args.page_id}?expand=body.view,version,metadata.labels"
    resp = http_get(url, config)

    if args.format == "json":
        print(json.dumps(resp, indent=2))
    else:  # text
        metadata = {
            "id": resp["id"],
            "title": resp["title"],
            "space": resp.get("space", {}).get("key"),
            "version": resp["version"]["number"],
            "url": f"{resp['_links']['base']}{resp['_links']['webui']}",
        }
        print(json.dumps(metadata, indent=2))
        print()
        print(html_to_text(resp["body"]["view"]["value"]))


def get_user_info(args, config):
    """Get user information"""
    url = f"{config.jira_base}/user/search?query={quote_plus(args.query)}&maxResults=5"
    resp = http_get(url, config)

    output = [
        {
            "accountId": user.get("accountId"),
            "displayName": user.get("displayName"),
            "email": user.get("emailAddress"),
            "active": user.get("active"),
            "timeZone": user.get("timeZone"),
        }
        for user in resp
    ]

    print(json.dumps(output, indent=2))


def get_project_info(args, config):
    """Get project information"""
    resp = http_get(f"{config.jira_base}/project/{args.key}", config)

    output = {
        "id": resp["id"],
        "key": resp["key"],
        "name": resp["name"],
        "lead": resp.get("lead", {}).get("displayName"),
        "url": resp["self"],
        "projectTypeKey": resp.get("projectTypeKey"),
    }

    print(json.dumps(output, indent=2))


def get_space_info(args, config):
    """Get Confluence space information"""
    resp = http_get(f"{config.confluence_base}/space/{args.key}", config)

    output = {
        "id": resp["id"],
        "key": resp["key"],
        "name": resp["name"],
        "type": resp["type"],
        "status": resp["status"],
        "url": f"{resp['_links']['base']}{resp['_links']['self']}",
    }

    print(json.dumps(output, indent=2))


def get_jira_activity(args, config):
    """Get recent Jira activity"""
    jql_parts = [f"updated >= {args.since}"]

    if args.project:
        jql_parts.insert(0, f"project = {args.project}")

    if args.user:
        account_id = resolve_account_id(args.user, config)
        jql_parts.insert(0, f"updatedBy = {account_id}")

    jql = " AND ".join(jql_parts) + " ORDER BY updated DESC"

    # Create minimal args object for search_jira
    class Args:
        query = jql
        limit = args.limit

    search_jira(Args(), config)


def get_confluence_activity(args, config):
    """Get recent Confluence activity"""
    cql_parts = [f'lastModified >= now("{args.since}")']

    if args.space:
        cql_parts.insert(0, f'space = "{args.space}"')

    if args.user:
        cql_parts.insert(0, f'contributor = "{args.user}"')

    cql = " AND ".join(cql_parts) + " ORDER BY lastModified DESC"

    # Create minimal args object for search_confluence
    class Args:
        query = cql
        limit = args.limit
        space = None

    search_confluence(Args(), config)


def get_attachments(args, config):
    """List or download issue attachments"""
    url = f"{config.jira_base}/issue/{args.issue_key}?fields=attachment"
    resp = http_get(url, config)
    attachments = resp.get("fields", {}).get("attachment", [])

    if not args.download:
        output = [
            {
                "id": att["id"],
                "filename": att["filename"],
                "size": att["size"],
                "mimeType": att["mimeType"],
                "author": att.get("author", {}).get("displayName"),
                "created": att.get("created"),
                "content": att.get("content"),
            }
            for att in attachments
        ]
        print(json.dumps(output, indent=2))
        return

    # Download specific attachment
    attachment = next((a for a in attachments if a["id"] == args.download), None)
    if not attachment:
        sys.exit(
            f"Error: Attachment id '{args.download}' not found on issue {args.issue_key}"
        )

    output_path = Path(args.output or attachment["filename"])
    download_file(attachment["content"], output_path, config)
    print(f"Saved attachment to {output_path}")


def rovo_chat(args, config):
    """Ask Rovo AI a question"""
    question = args.query

    conversation_id = str(uuid.uuid4())

    context = _ssl_context()

    # ADF-formatted request body
    body = json.dumps({
        "content": {
            "version": 1,
            "type": "doc",
            "content": [
                {
                    "type": "paragraph",
                    "content": [{"type": "text", "text": question}],
                }
            ],
        },
        "context": {
            "browser_url": config.site,
            "webSearchEnabled": False,
            "deepResearchEnabled": False,
            "userTimezone": time.strftime("%Z"),
            "fileIds": [],
        },
        "mimeType": "text/adf",
        "store_message": False,
        "citations_enabled": True,
    }).encode()

    headers = {
        "Authorization": config.auth_header,
        "Content-Type": "application/json;charset=UTF-8",
        "Accept": "text/event-stream",
        "x-experience-id": "ai-mate",
        "x-product": "rovo",
        "x-channel-id": "rovo-chat",
    }

    # Step 1: POST to SSE endpoint (triggers AI response, drain stream)
    sse_url = (
        f"{config.site}/gateway/api/assist/rovo/v1/chat/"
        f"conversation/{conversation_id}/message/stream/sse"
    )
    req = Request(sse_url, data=body, method="POST")
    for k, v in headers.items():
        req.add_header(k, v)

    try:
        with urlopen(req, timeout=120, context=context) as resp:
            # Drain the SSE stream to completion
            while resp.read(4096):
                pass
    except HTTPError as e:
        err_body = e.read().decode()
        try:
            error_data = json.loads(err_body)
            sys.exit(f"Error: HTTP {e.code} - {error_data.get('message', err_body)}")
        except (json.JSONDecodeError, ValueError):
            sys.exit(f"Error: HTTP {e.code} - {err_body}")
    except URLError as e:
        if 'SSL' in str(e.reason) or 'CERTIFICATE' in str(e.reason):
            context = ssl._create_unverified_context()
            try:
                with urlopen(req, timeout=120, context=context) as resp:
                    while resp.read(4096):
                        pass
            except Exception as retry_error:
                sys.exit(f"Error: SSE request failed: {retry_error}")
        else:
            sys.exit(f"Error: SSE request failed: {e.reason}")

    # Step 2: GET messages endpoint for full response
    messages_url = (
        f"{config.site}/gateway/api/assist/rovo/v1/chat/"
        f"conversation/{conversation_id}/messages"
    )
    msg_req = Request(messages_url)
    msg_req.add_header("Authorization", config.auth_header)
    msg_req.add_header("Accept", "application/json")
    msg_req.add_header("x-experience-id", "ai-mate")
    msg_req.add_header("x-product", "rovo")
    msg_req.add_header("x-channel-id", "rovo-chat")

    try:
        with urlopen(msg_req, timeout=120, context=context) as resp:
            messages = json.loads(resp.read().decode())
    except HTTPError as e:
        err_body = e.read().decode()
        try:
            error_data = json.loads(err_body)
            sys.exit(f"Error: HTTP {e.code} - {error_data.get('errorMessage', err_body)}")
        except (json.JSONDecodeError, ValueError):
            sys.exit(f"Error: HTTP {e.code} - {err_body}")
    except URLError as e:
        sys.exit(f"Error: Messages request failed: {e.reason}")

    # Extract assistant message (response is in "items" array)
    assistant_msg = None
    for msg in messages.get("items", []):
        if msg.get("role") == "ASSISTANT":
            assistant_msg = msg
            break

    if not assistant_msg:
        sys.exit("Error: No assistant response found")

    content = assistant_msg.get("content", "")
    answer = content if isinstance(content, str) else ""
    sources = []
    for src in assistant_msg.get("sources", []):
        sources.append({
            "title": src.get("title", ""),
            "url": src.get("url", ""),
            "product": src.get("product", ""),
        })

    if args.format == "json":
        print(json.dumps({
            "question": question,
            "answer": answer,
            "sources": sources,
            "conversation_id": conversation_id,
        }, indent=2))
    else:
        print(answer)
        if sources:
            print("\n---\nSources:")
            for src in sources:
                label = src["title"] or src["url"]
                if src["url"]:
                    print(f"  - [{label}]({src['url']})")
                else:
                    print(f"  - {label}")


def main():
    parser = argparse.ArgumentParser(
        description="atlassiancat - Atlassian Read-Only CLI",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Environment Variables:
  ATLASSIAN_EMAIL          Atlassian account email
  ATLASSIAN_API_TOKEN      Atlassian API token
  ATLASSIAN_SITE           Base URL (e.g., https://your-domain.atlassian.net)

Examples:
  # Search Jira issues (JQL)
  atlassiancat.py search jira "project = FOO AND status = Open"
  atlassiancat.py search jira "assignee = currentUser() ORDER BY updated DESC" --limit 50

  # Search Confluence pages (CQL)
  atlassiancat.py search confluence 'text ~ "docker"' --space DEV --limit 10
  atlassiancat.py search confluence 'title = "Architecture Decision Records"'

  # Get issue details
  atlassiancat.py issue FOO-123 --comments --changelog

  # Get Confluence page
  atlassiancat.py page 12345678
  atlassiancat.py page 12345678 --format json

  # Get info
  atlassiancat.py info user john.doe@example.com
  atlassiancat.py info project FOO
  atlassiancat.py info space DEV

  # View recent activity
  atlassiancat.py activity jira --since -7d --project FOO
  atlassiancat.py activity confluence --space DEV --since -3d

  # Attachments
  atlassiancat.py attachments FOO-123
  atlassiancat.py attachments FOO-123 --download 10001 --output file.pdf

  # Ask Rovo AI
  atlassiancat.py rovo "What Confluence spaces exist about infrastructure?"
  atlassiancat.py rovo --format json "What is the api-gateway service?"
        """,
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    # search command
    search_parser = subparsers.add_parser("search")
    search_sub = search_parser.add_subparsers(dest="target", required=True)

    jira_search = search_sub.add_parser("jira")
    jira_search.add_argument("query")
    jira_search.add_argument("--limit", type=int, default=100)

    conf_search = search_sub.add_parser("confluence")
    conf_search.add_argument("query")
    conf_search.add_argument("--limit", type=int, default=50)
    conf_search.add_argument("--space")

    # issue command
    issue_parser = subparsers.add_parser("issue")
    issue_parser.add_argument("issue_key")
    issue_parser.add_argument("--comments", action="store_true")
    issue_parser.add_argument("--changelog", action="store_true")

    # page command
    page_parser = subparsers.add_parser("page")
    page_parser.add_argument("page_id")
    page_parser.add_argument("--format", choices=["text", "json"], default="text")

    # info command
    info_parser = subparsers.add_parser("info")
    info_sub = info_parser.add_subparsers(dest="target", required=True)

    user_info = info_sub.add_parser("user")
    user_info.add_argument("query")

    project_info = info_sub.add_parser("project")
    project_info.add_argument("key")

    space_info = info_sub.add_parser("space")
    space_info.add_argument("key")

    # activity command
    activity_parser = subparsers.add_parser("activity")
    activity_sub = activity_parser.add_subparsers(dest="target", required=True)

    jira_activity = activity_sub.add_parser("jira")
    jira_activity.add_argument("--since", default="-1d")
    jira_activity.add_argument("--user")
    jira_activity.add_argument("--project")
    jira_activity.add_argument("--limit", type=int, default=20)

    conf_activity = activity_sub.add_parser("confluence")
    conf_activity.add_argument("--since", default="-1d")
    conf_activity.add_argument("--space")
    conf_activity.add_argument("--user")
    conf_activity.add_argument("--limit", type=int, default=20)

    # attachments command
    attach_parser = subparsers.add_parser("attachments")
    attach_parser.add_argument("issue_key")
    attach_parser.add_argument("--download")
    attach_parser.add_argument("--output")

    # rovo command
    rovo_parser = subparsers.add_parser("rovo", help="Ask Rovo AI")
    rovo_parser.add_argument("query")
    rovo_parser.add_argument("--format", choices=["text", "json"], default="text")

    args = parser.parse_args()
    config = Config()

    # Route to handlers
    handlers = {
        ("search", "jira"): search_jira,
        ("search", "confluence"): search_confluence,
        ("issue", None): get_issue,
        ("page", None): get_page,
        ("info", "user"): get_user_info,
        ("info", "project"): get_project_info,
        ("info", "space"): get_space_info,
        ("activity", "jira"): get_jira_activity,
        ("activity", "confluence"): get_confluence_activity,
        ("attachments", None): get_attachments,
        ("rovo", None): rovo_chat,
    }

    handler = handlers.get((args.command, getattr(args, "target", None)))
    if handler:
        handler(args, config)
    else:
        sys.exit("Error: Unknown command combination")


if __name__ == "__main__":
    main()
