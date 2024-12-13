#!/usr/bin/env python3
"""
slackcat - Slack Search Tool
Minimal read-only Slack CLI for understanding workspace conversations
"""

import html
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlencode

CACHE_DIR = Path(__file__).parent / 'data'
CACHE_DIR.mkdir(exist_ok=True)
CACHE_MAX_AGE = 86400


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


def slack_api(endpoint, params=None):
    """Call Slack API endpoint"""
    token = os.environ.get('SLACK_TOKEN')
    cookie = os.environ.get('SLACK_COOKIE')
    if not token or not cookie:
        print("Error: SLACK_TOKEN and SLACK_COOKIE must be set", file=sys.stderr)
        sys.exit(1)
    url = f"https://slack.com/api/{endpoint}"
    data = {'token': token, **(params or {})}
    request = Request(url, data=urlencode(data).encode('utf-8'),
        headers={'Content-Type': 'application/x-www-form-urlencoded', 'Cookie': cookie})
    try:
        with urlopen(request) as response:
            return json.loads(response.read().decode('utf-8'))
    except Exception as e:
        return {'ok': False, 'error': str(e)}


_users = Cache('users.json')
_channels = Cache('channels.json')


def refresh_users():
    result = slack_api('users.list')
    if result.get('ok'):
        for member in result.get('members', []):
            if not member.get('deleted'):
                _users.data[member['id']] = {
                    'name': member.get('name', ''),
                    'real_name': member.get('profile', {}).get('real_name') or member.get('real_name', '')
                }
        _users.save()


def get_user(uid):
    if not uid or not isinstance(uid, str):
        return uid
    if not _users.data:
        refresh_users()
    user = _users.get(uid, {})
    return user.get('real_name') or user.get('name') or uid


def get_channel(cid):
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
    text = html.unescape(text)
    text = re.sub(r'<@([A-Z0-9]+)(?:\|[^>]+)?>', lambda m: f"@{get_user(m.group(1))}", text)
    text = re.sub(r'<((?:https?|mailto)://[^|>]+)(?:\|[^>]*)>', r'\1', text)
    text = re.sub(r'<#[A-Z0-9]+\|([^>]+)>', r'#\1', text)
    lines = text.split('\n')
    return '\n'.join(' '.join(line.split()) for line in lines)


def main():
    print("slackcat.py - cache and helpers ready, commands TODO")


if __name__ == '__main__':
    main()

# Search will be implemented here

# ID resolution across all output

# Thread and context window fetching

# Conversation search with overlap detection

# Markdown output formatting

# SSL fallback for corporate proxies
