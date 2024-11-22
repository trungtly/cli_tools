#!/usr/bin/env python3
"""
slackcat - Slack Search Tool
Minimal read-only Slack CLI for understanding workspace conversations
"""

import json
import os
import sys
from urllib.request import Request, urlopen
from urllib.parse import urlencode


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


def main():
    print("slackcat.py - TODO: implement commands")


if __name__ == '__main__':
    main()
