#!/usr/bin/env python3
"""
slackcat - Slack Search Tool
Minimal read-only Slack CLI for understanding workspace conversations
"""

import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlencode
from urllib.error import HTTPError, URLError


# ============================================================================
# CONFIGURATION
# ============================================================================

CACHE_DIR = Path(__file__).parent / 'data'
CACHE_DIR.mkdir(exist_ok=True)
CACHE_MAX_AGE = 86400  # 24 hours


# ============================================================================
# SIMPLE CACHE
# ============================================================================

class Cache:
    """Simple JSON file cache"""

    def __init__(self, filename, max_age=CACHE_MAX_AGE):
        self.file = CACHE_DIR / filename
        self.max_age = max_age
        self.data = {}
        self._load()

    def _load(self):
        if self.file.exists() and (time.time() - self.file.stat().st_mtime) < self.max_age:
            with open(self.file) as f:
                self.data = json.load(f)

    def save(self):
        with open(self.file, 'w') as f:
            json.dump(self.data, f, indent=2)

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value
        self.save()


# ============================================================================
# SLACK API
# ============================================================================

def slack_api(endpoint, params=None):
    """Call Slack API endpoint"""
    import ssl
    from urllib.error import URLError

    token = os.environ.get('SLACK_TOKEN')
    cookie = os.environ.get('SLACK_COOKIE')

    if not token or not cookie:
        print("Error: SLACK_TOKEN and SLACK_COOKIE must be set", file=sys.stderr)
        sys.exit(1)

    url = f"https://slack.com/api/{endpoint}"
    data = {'token': token, **(params or {})}

    request = Request(
        url,
        data=urlencode(data).encode('utf-8'),
        headers={'Content-Type': 'application/x-www-form-urlencoded', 'Cookie': cookie}
    )

    try:
        with urlopen(request) as response:
            return json.loads(response.read().decode('utf-8'))
    except (ssl.SSLError, URLError) as e:
        # Check if it's an SSL error
        if 'SSL' in str(e) or 'CERTIFICATE' in str(e):
            print("Warning: SSL verification failed, using unverified context", file=sys.stderr)
            context = ssl._create_unverified_context()
            try:
                with urlopen(request, context=context) as response:
                    return json.loads(response.read().decode('utf-8'))
            except Exception as retry_error:
                return {'ok': False, 'error': str(retry_error)}
        return {'ok': False, 'error': str(e)}
    except Exception as e:
        return {'ok': False, 'error': str(e)}


# ============================================================================
# USER/CHANNEL HELPERS
# ============================================================================

_users = Cache('users.json')
_channels = Cache('channels.json')


def refresh_users():
    """Refresh user cache from API"""
    result = slack_api('users.list')
    if result.get('ok'):
        for member in result.get('members', []):
            if not member.get('deleted'):
                uid = member['id']
                _users.data[uid] = {
                    'name': member.get('name', ''),
                    'real_name': member.get('profile', {}).get('real_name') or member.get('real_name', '')
                }
        _users.save()


def get_user(uid):
    """Get user name by ID"""
    if not uid or not isinstance(uid, str):
        return uid
    if not _users.data:
        refresh_users()
    user = _users.get(uid, {})
    return user.get('real_name') or user.get('name') or uid


def resolve_all_ids(text):
    """Replace all IDs (users and channels) in text with names from cache"""
    if not text:
        return text

    # Protect URLs from ID resolution by temporarily replacing them
    urls = []
    def stash_url(match):
        urls.append(match.group(0))
        return f'\x00URL{len(urls) - 1}\x00'
    text = re.sub(r'https?://\S+', stash_url, text)

    def replace_id(match):
        id_str = match.group(0)

        # User ID
        if id_str.startswith('U'):
            return get_user(id_str)

        # Channel ID (C=channel, G=private channel/group, D=DM)
        if id_str.startswith('D'):
            # DM - get the other user's name
            user_name = get_dm_user(id_str)
            return f"DM: {user_name}"

        # Regular channel
        return get_channel(id_str)

    # Match IDs: U/C/G/D followed by uppercase letters and numbers
    text = re.sub(r'\b[UCGD][A-Z0-9]{8,}\b', replace_id, text)

    # Restore URLs
    for i, url in enumerate(urls):
        text = text.replace(f'\x00URL{i}\x00', url)

    return text


def get_channel(cid):
    """Get channel name by ID"""
    if name := _channels.get(cid):
        return name

    result = slack_api('conversations.info', {'channel': cid})
    if result.get('ok') and result.get('channel'):
        name = result['channel'].get('name', cid)
        _channels.set(cid, name)
        return name

    return cid


def clean_text(text):
    """Clean Slack formatting from text"""
    import html

    # Decode HTML entities (&gt; -> >, &lt; -> <, &amp; -> &)
    text = html.unescape(text)

    # Resolve user tags: <@U123|name> or <@U123> -> @RealName
    text = re.sub(r'<@([A-Z0-9]+)(?:\|[^>]+)?>', lambda m: f"@{get_user(m.group(1))}", text)

    # Clean URLs: <https://...|text> or <https://...> -> https://...
    # Also handle mailto: and other protocols
    text = re.sub(r'<((?:https?|mailto)://[^|>]+)(?:\|[^>]*)>', r'\1', text)
    text = re.sub(r'<([^@>]+@[^>|]+)(?:\|[^>]*)>', r'\1', text)  # Handle <email|display>

    # Clean channel references: <#C123|channel-name> -> #channel-name
    text = re.sub(r'<#[A-Z0-9]+\|([^>]+)>', r'#\1', text)

    # Normalize whitespace per line (preserve newlines)
    lines = text.split('\n')
    cleaned_lines = [' '.join(line.split()) for line in lines]
    return '\n'.join(cleaned_lines)


# ============================================================================
# SEARCH
# ============================================================================

def search_messages(query, count=20, sort='score', fetch_all=False):
    """Search Slack messages with pagination"""
    matches = []
    page = 1
    total = 0

    while True:
        if page > 1:
            print(f"Fetching page {page}...", file=sys.stderr)
            time.sleep(3)

        result = slack_api('search.messages', {
            'query': query,
            'sort': sort,
            'sort_dir': 'desc',
            'count': 100,
            'page': page
        })

        if not result.get('ok'):
            if result.get('error') == 'rate_limited':
                print("Rate limited! Waiting 60s...", file=sys.stderr)
                time.sleep(60)
                continue
            break

        if page == 1:
            total = result.get('messages', {}).get('total', 0)

        page_matches = result.get('messages', {}).get('matches', [])
        matches.extend(page_matches)

        # Stop if page has fewer than 100 results (last page)
        if len(page_matches) < 100:
            break

        # Stop if we have enough
        if not fetch_all and len(matches) >= count:
            break

        page += 1

    return matches[:count] if not fetch_all else matches, total


def format_message(msg):
    """Format a single message - keep raw IDs, resolve later"""
    channel_id = msg.get('channel', {}).get('id', '')
    channel_name = msg.get('channel', {}).get('name', '')

    # Use channel ID if name looks like an ID, otherwise use name or ID
    if channel_name and channel_name[0] in 'UCGD':
        channel_id = channel_name

    return {
        'date': datetime.fromtimestamp(float(msg['ts'])).strftime('%Y-%m-%d %H:%M:%S'),
        'user': msg.get('user', msg.get('username', 'bot')),
        'channel': channel_id or channel_name,
        'text': clean_text(msg.get('text', '')),
        'url': msg.get('permalink', '')
    }


# ============================================================================
# THREADS
# ============================================================================

def parse_time_duration(duration_str):
    """Parse time duration string to seconds (e.g., '1h' -> 3600, '30m' -> 1800, '2d' -> 172800)"""
    if not duration_str:
        return 0

    duration_str = duration_str.lower().strip()

    # Match number and unit
    match = re.match(r'^(\d+)([smhd])$', duration_str)
    if not match:
        raise ValueError(f"Invalid duration format: {duration_str}. Use format like: 30s, 5m, 2h, 1d")

    value = int(match.group(1))
    unit = match.group(2)

    multipliers = {
        's': 1,        # seconds
        'm': 60,       # minutes
        'h': 3600,     # hours
        'd': 86400     # days
    }

    return value * multipliers[unit]


def get_dm_user(channel_id):
    """Get the other user in a DM by looking at channel members"""
    result = slack_api('conversations.members', {'channel': channel_id})
    if result.get('ok') and result.get('members'):
        # DMs have 2 members - return the first one (assumes it's the other person)
        for user_id in result['members']:
            return get_user(user_id)
    return channel_id


def get_context_messages(channel_id, timestamp, before_seconds=3600, after_seconds=3600, limit=50):
    """Fetch messages around a timestamp using time range (before/after in seconds)"""
    messages = []
    ts_float = float(timestamp)

    # Calculate time boundaries
    oldest_ts = str(ts_float - after_seconds)  # After context (earlier time)
    latest_ts = str(ts_float + before_seconds)  # Before context (later time)

    # Fetch messages in the time range
    # Note: We fetch in one call with the full time range to get all context
    result = slack_api('conversations.history', {
        'channel': channel_id,
        'oldest': oldest_ts,
        'latest': latest_ts,
        'limit': limit,
        'inclusive': True
    })

    if not result.get('ok') or not result.get('messages'):
        return None

    # Sort messages chronologically (API returns reverse chronological)
    messages = sorted(result['messages'], key=lambda m: float(m['ts']))

    return {
        'channel': channel_id,  # Keep raw ID, resolve later
        'url': f"https://workspace.slack.com/archives/{channel_id}/p{timestamp.replace('.', '')}",
        'match_ts': timestamp,  # Track which message was the match
        'time_range': f"{before_seconds}s before, {after_seconds}s after (max {limit} messages)",
        'messages': [
            {
                'ts': m['ts'],
                'date': datetime.fromtimestamp(float(m['ts'])).strftime('%Y-%m-%d %H:%M:%S'),
                'user': m.get('user', m.get('username', 'bot')),
                'text': clean_text(m.get('text', ''))
            }
            for m in messages
        ]
    }


def get_thread(channel_id, thread_ts):
    """Fetch a thread's messages"""
    result = slack_api('conversations.replies', {'channel': channel_id, 'ts': thread_ts, 'limit': 200})

    if not result.get('ok') or not result.get('messages'):
        return None

    return {
        'channel': channel_id,  # Keep raw ID, resolve later
        'url': f"https://workspace.slack.com/archives/{channel_id}/p{thread_ts.replace('.', '')}",
        'messages': [
            {
                'date': datetime.fromtimestamp(float(m['ts'])).strftime('%Y-%m-%d %H:%M:%S'),
                'user': m.get('user', m.get('username', 'bot')),
                'text': clean_text(m.get('text', ''))
            }
            for m in result['messages']
        ]
    }


def find_conversations(query, count=10, sort='score', fetch_all=False, before='1d', after='1d', limit=50):
    """Search for conversations using overlap detection to avoid duplicates"""
    before_seconds = parse_time_duration(before)
    after_seconds = parse_time_duration(after)

    # Search for matching messages
    messages, total = search_messages(query, count * 10, sort, fetch_all)

    # Extract and sort matches by timestamp
    matches = []
    for msg in messages:
        channel_id = msg.get('channel', {}).get('id', '')
        msg_ts = msg.get('ts')
        thread_ts = msg.get('thread_ts')

        if not channel_id or not msg_ts:
            continue

        is_threaded = thread_ts and thread_ts != msg_ts

        matches.append({
            'channel_id': channel_id,
            'ts': msg_ts,
            'thread_ts': thread_ts if is_threaded else None,
            'is_threaded': is_threaded
        })

    # Sort by timestamp for sequential processing
    matches.sort(key=lambda m: float(m['ts']))

    # Track what we've already fetched
    fetched_contexts = []  # [(channel_id, start_time, end_time), ...]
    fetched_threads = set()  # {(channel_id, thread_ts), ...}

    conversations = []
    max_results = int(os.environ.get('ACTIVITY_MAX_THREADS', '200'))

    for match in matches[:max_results]:
        if len(conversations) >= count:
            break

        time.sleep(0.3)

        if match['is_threaded']:
            # Threaded message - check if we already fetched this thread
            thread_key = (match['channel_id'], match['thread_ts'])

            if thread_key in fetched_threads:
                continue  # Already showed this thread

            # Fetch full thread
            if thread := get_thread(match['channel_id'], match['thread_ts']):
                conversations.append(thread)
                fetched_threads.add(thread_key)

        else:
            # Standalone message - check if already covered by a previous context
            match_ts = float(match['ts'])
            already_covered = False

            for (chan_id, start, end) in fetched_contexts:
                if match['channel_id'] == chan_id and start <= match_ts <= end:
                    already_covered = True
                    break

            if already_covered:
                continue  # This match already shown in a previous conversation

            # Fetch new context window
            context_start = match_ts - before_seconds
            context_end = match_ts + after_seconds

            if context := get_context_messages(match['channel_id'], match['ts'],
                                              before_seconds, after_seconds, limit):
                conversations.append(context)
                fetched_contexts.append((match['channel_id'], context_start, context_end))

    return conversations


# ============================================================================
# OUTPUT FORMATTING
# ============================================================================

def output_json(data):
    """Output JSON with all IDs resolved to names"""
    json_str = json.dumps(data, indent=2)
    # Resolve all IDs (users and channels) in the JSON string
    resolved_json = resolve_all_ids(json_str)
    print(resolved_json)


def output_markdown_search(messages, query, total):
    """Output search results as markdown"""
    if not messages:
        print(f'No results found for "{query}"')
        return

    # Build output lines (keep raw IDs)
    lines = [f"Search: {query}", f"Found: {len(messages)} of {total}", ""]

    for msg in messages:
        lines.append("---")
        lines.append(f"#{msg['channel']}  {msg['url']}")
        lines.append(f"{msg['user']}  {msg['date']}")
        # Indent message text
        for line in msg['text'].split('\n'):
            lines.append(f"    {line}")
        lines.append("")

    # Resolve all IDs at the end
    output = '\n'.join(lines)
    print(resolve_all_ids(output))


def output_markdown_conversations(conversations, query):
    """Output conversations as markdown"""
    if not conversations:
        print(f'No conversations found for "{query}"')
        return

    total_messages = sum(len(c['messages']) for c in conversations)

    # Build output lines
    lines = [
        f"Conversations: {query}",
        f"Found: {len(conversations)} conversations, {total_messages} messages",
        ""
    ]

    for conv in conversations:
        lines.append("---")
        lines.append(f"#{conv['channel']}  {conv['url']}")

        # Get matched timestamp
        match_ts = conv.get('match_ts')

        for msg in conv['messages']:
            # Mark matched message with surrounding lines
            is_match = match_ts and msg.get('ts') == match_ts

            if is_match:
                lines.append("--- MATCH ---")

            # User and timestamp on one line (keep raw IDs)
            lines.append(f"{msg['user']}  {msg['date']}")

            # Message text indented on following lines
            for line in msg['text'].split('\n'):
                lines.append(f"    {line}")

            if is_match:
                lines.append("-------------")

            # Blank line between messages
            lines.append("")

    # Resolve all IDs at the end
    output = '\n'.join(lines)
    print(resolve_all_ids(output))


# ============================================================================
# COMMANDS
# ============================================================================

def cmd_search(args):
    """Execute search command"""
    messages, total = search_messages(args.query, args.count, args.sort, args.all)
    formatted = [format_message(m) for m in messages]

    if args.md:
        output_markdown_search(formatted, args.query, total)
    else:
        output_json({'total': total, 'query': args.query, 'count': len(formatted), 'results': formatted})


def cmd_conversations(args):
    """Execute conversations command"""
    if args.query_or_url.startswith('http'):
        # Parse Slack URL (handles thread_ts param and output file): https://workspace.slack.com/archives/C123/p1234567890123456?thread_ts=...
        match = re.search(r'/archives/([A-Z0-9]+)/p(\d+)', args.query_or_url)
        if not match:
            print("Invalid Slack URL format", file=sys.stderr)
            sys.exit(1)

        channel_id = match.group(1)

        # Check if URL has thread_ts parameter (means it's a reply in a thread)
        thread_ts_match = re.search(r'thread_ts=([0-9.]+)', args.query_or_url)
        if thread_ts_match:
            thread_ts = thread_ts_match.group(1)
        else:
            # Convert p1234567890123456 -> 1234567890.123456
            ts_str = match.group(2)
            thread_ts = f"{ts_str[:-6]}.{ts_str[-6:]}"

        thread = get_thread(channel_id, thread_ts)
        if not thread:
            print("Thread not found", file=sys.stderr)
            sys.exit(1)

        conversations = [thread]
        if args.md:
            output_markdown_conversations(conversations, args.query_or_url)
        else:
            output_json({
                'url': args.query_or_url,
                'conversations': 1,
                'message_count': len(thread['messages']),
                'results': conversations
            })
        return

    conversations = find_conversations(args.query_or_url, args.count, args.sort, args.all, args.before, args.after, args.limit)

    if args.md:
        output_markdown_conversations(conversations, args.query_or_url)
    else:
        total_messages = sum(len(c['messages']) for c in conversations)
        output_json({
            'query': args.query_or_url,
            'conversations': len(conversations),
            'message_count': total_messages,
            'results': conversations
        })


def cmd_info(args):
    """Execute info command"""
    identifier = args.identifier

    # User ID
    if identifier.startswith('U'):
        result = slack_api('users.info', {'user': identifier})
        info = {
            'type': 'user',
            'user_id': result['user']['id'],
            'username': result['user'].get('name'),
            'real_name': result['user'].get('real_name'),
            'email': result['user'].get('profile', {}).get('email')
        } if result.get('ok') else {'error': 'User not found'}

    # Username
    elif identifier.startswith('@'):
        username = identifier[1:]
        result = slack_api('users.list')
        info = {'error': 'User not found'}
        if result.get('ok'):
            for user in result.get('members', []):
                if user.get('name') == username:
                    info = {
                        'type': 'user',
                        'user_id': user['id'],
                        'username': user.get('name'),
                        'real_name': user.get('real_name'),
                        'email': user.get('profile', {}).get('email')
                    }
                    break

    # Channel ID
    elif identifier.startswith(('C', 'G')):
        result = slack_api('conversations.info', {'channel': identifier})
        info = {
            'type': 'channel',
            'channel_id': result['channel']['id'],
            'name': result['channel'].get('name'),
            'is_private': result['channel'].get('is_private')
        } if result.get('ok') else {'error': 'Channel not found'}

    # Channel name
    elif identifier.startswith('#'):
        channel_name = identifier[1:]
        result = slack_api('conversations.list', {'types': 'public_channel,private_channel', 'limit': 1000})
        info = {'error': 'Channel not found'}
        if result.get('ok'):
            for channel in result.get('channels', []):
                if channel.get('name') == channel_name:
                    info = {
                        'type': 'channel',
                        'channel_id': channel['id'],
                        'name': channel.get('name'),
                        'is_private': channel.get('is_private')
                    }
                    break

    else:
        info = {'error': 'Invalid identifier'}

    output_json(info)


# ============================================================================
# HELP TEXT
# ============================================================================

HELP_TEXT = """
slackcat - Read-Only Slack Search & Context Tool

DESCRIPTION:
  Search Slack messages and retrieve full conversation context.
  Uses browser session tokens (xoxc-/xoxd-) for read-only access.

  Two modes:
  1. search      - Find individual messages (like grep)
  2. conversations - Show full conversation around each match (like grep -A/-B)

USAGE:
  slackcat.py search <query> [count] [--sort relevance|timestamp] [--all] [--md] [-o file]
  slackcat.py conversations <query|url> [count] [--sort relevance|timestamp] [--all] [--md] [--before TIME] [--after TIME] [--limit N] [-o file]
  slackcat.py info <identifier> [-o file]

COMMANDS:

  search <query> [count]
      Search for messages matching query. Returns individual messages only.
      Default: 20 messages, sorted by relevance
      Output: List of matched messages with channel, user, timestamp, text

  conversations <query|url> [count]
      For EACH matched message, show the full conversation:

      LOGIC:
      1. Search finds N matching messages
      2. For each match:
         - If match is IN a thread (has replies):
           → Show complete thread (parent + all replies)
         - If match is standalone (not in thread):
           → Show time-based context around it
             • Messages from [match - 1d] to [match + 1d]
             • Capped at 50 messages maximum
             • Includes thread parent messages (but not their replies)
      3. Matched messages marked with "--- MATCH ---" / "-------------" lines
      4. Overlap detection prevents duplicate conversations

      Default: 10 conversations, 1 day before/after, max 50 messages each

  info <identifier>
      Get user or channel information by ID or name
      Examples: @username, #channel, U12345, C12345

OPTIONS:
  count           Number of results to return
                  - search: number of messages
                  - conversations: number of matched messages to process

  --sort          Sort order: 'relevance' (default) or 'timestamp'

  --all           Fetch all available results with pagination (can be slow)

  --md            Output as markdown (default: JSON)
                  Markdown is more readable and token-efficient for LLMs

  --before TIME   [conversations only] Time window BEFORE match
                  Format: 30s, 5m, 2h, 1d (seconds/minutes/hours/days)
                  Default: 1d (1 day)

  --after TIME    [conversations only] Time window AFTER match
                  Format: 30s, 5m, 2h, 1d (seconds/minutes/hours/days)
                  Default: 1d (1 day)

  --limit N       [conversations only] Maximum messages per conversation
                  Prevents overwhelming output in busy channels
                  Default: 50

  -o, --output    Save output to file instead of stdout

HOW CONVERSATIONS WORK:

  Example 1 - Message in thread:
    Search finds: "error in production" (message is a reply in thread)
    Output: Complete thread with parent + all 15 replies
            Matched message surrounded by:
              --- MATCH ---
              User  timestamp
                  matched message text
              -------------

  Example 2 - Standalone message in channel:
    Search finds: "deployment completed" (standalone, not in thread)
    Output: Timeline context from 1 day before to 1 day after (max 50 msgs)
            Shows: other messages + thread parent messages (NOT thread replies)
            Format:
              User  timestamp
                  message before match

              --- MATCH ---
              User  timestamp
                  deployment completed
              -------------

              User  timestamp
                  message after match

  Example 3 - Multiple matches in same channel:
    Search finds: 3 messages in #engineering
    Output: 3 separate conversation blocks (may have overlapping content)
            Each match marked with "--- MATCH ---" and "-------------"

  Note: Thread parent messages appear in timeline, but their replies don't.
        To see thread details, the parent itself must be the match.

SEARCH OPERATORS:
  in:#channel     Search in specific channel
  from:@user      Messages from specific user
  after:YYYY-MM-DD    Messages after date
  before:YYYY-MM-DD   Messages before date
  during:YYYY-MM      Messages during month
  has:link        Messages with links
  has:file        Messages with file attachments
  has:@me         Messages mentioning you
  is:starred      Starred messages
  is:pinned       Pinned messages

EXAMPLES:

  Basic search (just find messages):
    slackcat.py search "deployment error"
    slackcat.py search "docker migration" 50 --md

  Show full conversations:
    slackcat.py conversations "api discussion" --md
    # Finds matches, shows 1 day of context around each (max 50 msgs)

    slackcat.py conversations "error" 5 --before 2h --after 30m --md
    # Custom time window: 2 hours before, 30 minutes after each match

    slackcat.py conversations "in:#engineering database" 20 --md
    # Search in specific channel, show 20 conversations

  Get conversation from URL:
    slackcat.py conversations "https://slack.com/archives/C123/p456" --md
    # Shows thread if threaded, or context if standalone

  Search with Slack operators:
    slackcat.py search "from:@alice after:2026-01-20" 30
    slackcat.py search "in:#team has:link deployment" 50 --md
    slackcat.py conversations "from:@me error" 10 --md

  User/channel info:
    slackcat.py info "@alice"
    slackcat.py info "#engineering"
    slackcat.py info "U12345678"

  Save to file:
    slackcat.py search "deployment" 100 -o results.json
    slackcat.py conversations "error" 20 --md -o conversations.md

OUTPUT FORMATS:

  search --md (markdown):
    Search: deployment
    Found: 2 of 432

    ---
    #engineering  https://workspace.slack.com/archives/C123/p1234567890
    Alice Chen  2026-01-15 10:23:45
        Starting the docker migration this week

    ---
    #engineering  https://workspace.slack.com/archives/C123/p1234567891
    Bob Smith  2026-01-15 11:45:12
        Should we use Docker Compose or Kubernetes?

  search (json):
    {
      "total": 432,
      "query": "deployment",
      "count": 2,
      "results": [
        {
          "date": "2026-01-15 10:23:45",
          "user": "Alice Chen",
          "channel": "engineering",
          "text": "Starting the docker migration this week",
          "url": "https://workspace.slack.com/archives/C123/p1234567890"
        }
      ]
    }

  conversations --md (markdown):
    Conversations: api discussion
    Found: 1 conversations, 4 messages

    ---
    #engineering  https://workspace.slack.com/archives/C123/p1234567890
    Alice Chen  2026-01-15 10:23:45
        Should we add rate limiting to the API?

    --- MATCH ---
    Bob Smith  2026-01-15 11:30:00
        Good idea, I'll implement it today
    -------------

    Alice Chen  2026-01-15 14:15:30
        Thanks, deployed to staging

    ...
    (more messages in 1 day context window, up to 50 total)

  conversations (json):
    {
      "query": "api discussion",
      "conversations": 1,
      "message_count": 3,
      "results": [
        {
          "channel": "engineering",
          "url": "https://workspace.slack.com/archives/C123/p1234567890",
          "messages": [
            {
              "date": "2026-01-15 10:23:45",
              "user": "Alice Chen",
              "text": "Should we add rate limiting to the API?"
            }
          ]
        }
      ]
    }

ENVIRONMENT:
  SLACK_TOKEN     Your xoxc- token from browser (required)
  SLACK_COOKIE    Your d=xoxd- cookie (required)
  ACTIVITY_MAX_THREADS    Max threads to fetch (default: 200)
"""


# ============================================================================
# MAIN
# ============================================================================

def main():
    import argparse

    parser = argparse.ArgumentParser(
        description='slackcat - Slack Search Tool',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        add_help=False
    )

    parser.add_argument('-h', '--help', action='store_true', help='Show help')

    subparsers = parser.add_subparsers(dest='command')

    # search
    search_parser = subparsers.add_parser('search', add_help=False)
    search_parser.add_argument('query')
    search_parser.add_argument('count', nargs='?', type=int, default=20)
    search_parser.add_argument('--sort', choices=['relevance', 'timestamp'], default='relevance')
    search_parser.add_argument('--all', action='store_true')
    search_parser.add_argument('--md', action='store_true')
    search_parser.add_argument('-o', '--output')

    # conversations
    conv_parser = subparsers.add_parser('conversations', add_help=False)
    conv_parser.add_argument('query_or_url')
    conv_parser.add_argument('count', nargs='?', type=int, default=10)
    conv_parser.add_argument('--sort', choices=['relevance', 'timestamp'], default='relevance')
    conv_parser.add_argument('--all', action='store_true')
    conv_parser.add_argument('--md', action='store_true')
    conv_parser.add_argument('--json', action='store_true')
    conv_parser.add_argument('--before', type=str, default='1d', help='Time before match (e.g., 1h, 30m, 1d, default: 1d)')
    conv_parser.add_argument('--after', type=str, default='1d', help='Time after match (e.g., 1h, 30m, 1d, default: 1d)')
    conv_parser.add_argument('--limit', type=int, default=50, help='Max messages per conversation (default: 50)')
    conv_parser.add_argument('-o', '--output')

    # info
    info_parser = subparsers.add_parser('info', add_help=False)
    info_parser.add_argument('identifier')
    info_parser.add_argument('-o', '--output')

    args = parser.parse_args()

    if args.help or not args.command:
        print(HELP_TEXT)
        sys.exit(0)

    # Execute command
    if args.command == 'search':
        cmd_search(args)
    elif args.command == 'conversations':
        cmd_conversations(args)
    elif args.command == 'info':
        cmd_info(args)


if __name__ == '__main__':
    main()

