#!/usr/bin/env python3
"""atlassiancat - Atlassian Read-Only CLI"""

import argparse
import base64
import json
import os
import sys
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError


class Config:
    def __init__(self):
        self.email = os.getenv("ATLASSIAN_EMAIL")
        self.token = os.getenv("ATLASSIAN_API_TOKEN")
        self.site = os.getenv("ATLASSIAN_SITE", "").rstrip("/")
        if not all([self.email, self.token, self.site]):
            sys.exit("Error: Missing env vars: ATLASSIAN_EMAIL, ATLASSIAN_API_TOKEN, ATLASSIAN_SITE")
        self.jira_base = f"{self.site}/rest/api/3"
        self.confluence_base = f"{self.site}/wiki/rest/api"
        auth_str = f"{self.email}:{self.token}"
        self.auth_header = f"Basic {base64.b64encode(auth_str.encode()).decode()}"


def http_get(url, config):
    req = Request(url)
    req.add_header("Authorization", config.auth_header)
    req.add_header("Accept", "application/json")
    try:
        with urlopen(req, timeout=60) as response:
            return json.loads(response.read().decode())
    except HTTPError as e:
        sys.exit(f"Error: HTTP {e.code} for {url}\n{e.read().decode()}")
    except URLError as e:
        sys.exit(f"Error: Network error for {url}: {e.reason}")


def main():
    parser = argparse.ArgumentParser(description="atlassiancat - Atlassian Read-Only CLI")
    print("TODO: implement commands")


if __name__ == "__main__":
    main()

# Jira and Confluence search with pagination

# Issue and page retrieval

# User, project, space info

# Activity tracking

# Attachment listing and download

# SSL fallback

# Rovo AI chat with SSE

# User account ID caching
