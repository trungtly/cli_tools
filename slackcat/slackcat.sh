#!/bin/bash
# slackcat - Slack Search Tool
# Minimal read-only Slack CLI

TOKEN="${SLACK_TOKEN:-}"
COOKIE="${SLACK_COOKIE:-}"

show_help() {
  echo "slackcat - Slack Search Tool"
  echo ""
  echo "Commands:"
  echo "  search <query> [count]"
  echo ""
  echo "Environment:"
  echo "  SLACK_TOKEN   Your xoxc- token"
  echo "  SLACK_COOKIE  Your d=xoxd- cookie"
}

if [ "$1" = "-h" ] || [ "$1" = "--help" ] || [ -z "$1" ]; then
  show_help
  exit 0
fi

if [ -z "$TOKEN" ] || [ -z "$COOKIE" ]; then
  echo "Error: SLACK_TOKEN and SLACK_COOKIE must be set" >&2
  exit 1
fi

slack_api() {
  local endpoint="$1"
  local extra_params="$2"
  curl -s -X POST "https://slack.com/api/$endpoint" \
    -H "Content-Type: application/x-www-form-urlencoded" \
    -b "$COOKIE" \
    -d "token=$TOKEN" \
    ${extra_params:+-d "$extra_params"}
}

case "$1" in
  search) echo "TODO: search" ;;
  *) echo "Error: Unknown command '$1'" >&2; exit 1 ;;
esac
