#!/bin/bash
# slackcat - Slack Search Tool

TOKEN="${SLACK_TOKEN:-}"
COOKIE="${SLACK_COOKIE:-}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CACHE_DIR="$SCRIPT_DIR/data"
mkdir -p "$CACHE_DIR"

show_help() {
  echo "slackcat - Slack Search Tool"
  echo ""
  echo "Commands:"
  echo "  search <query> [count] [--sort relevance|timestamp] [--json|--md]"
  echo ""
  echo "Environment:"
  echo "  SLACK_TOKEN   Your xoxc- token"
  echo "  SLACK_COOKIE  Your d=xoxd- cookie"
}

if [ "$1" = "-h" ] || [ "$1" = "--help" ] || [ -z "$1" ]; then
  show_help; exit 0
fi

if [ -z "$TOKEN" ] || [ -z "$COOKIE" ]; then
  echo "Error: SLACK_TOKEN and SLACK_COOKIE must be set" >&2; exit 1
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

search_messages() {
  local query="$1"
  local count="${2:-20}"
  local sort="${3:-score}"
  local per_page=100
  local matches_file=$(mktemp)
  local page=1
  local first_result=""

  while true; do
    [ "$page" -gt 1 ] && sleep 3

    local result=$(curl -s -X POST "https://slack.com/api/search.messages" \
      -H "Content-Type: application/x-www-form-urlencoded" \
      -b "$COOKIE" \
      -d "token=$TOKEN" \
      -d "query=$query" \
      -d "sort=$sort" \
      -d "sort_dir=desc" \
      -d "count=$per_page" \
      -d "page=$page")

    local is_ok=$(echo "$result" | jq -r '.ok // false')
    [ "$is_ok" = "false" ] && break

    [ -z "$first_result" ] && first_result="$result"
    echo "$result" | jq -c '.messages.matches[]?' >>"$matches_file"

    local fetched=$(wc -l < "$matches_file" | tr -d ' ')
    local page_matches=$(echo "$result" | jq '.messages.matches | length')
    [ "$page_matches" -lt "$per_page" ] && break
    [ "$fetched" -ge "$count" ] && break

    page=$((page + 1))
  done

  local matches_json='[]'
  [ -s "$matches_file" ] && matches_json=$(jq -s ".[:${count}]" "$matches_file")
  rm -f "$matches_file"

  local total=$(echo "$first_result" | jq -r '.messages.total // 0')
  jq -n --arg q "$query" --argjson total "$total" --argjson matches "$matches_json" \
    '{ok: true, query: $q, messages: {total: $total, matches: $matches}}'
}

cmd_search() {
  local query="$1"; shift
  local sort="score" count="20"

  while [[ $# -gt 0 ]]; do
    case "$1" in
      --sort) shift; [ "$1" = "timestamp" ] && sort="timestamp" || sort="score"; shift ;;
      *) [[ "$1" =~ ^[0-9]+$ ]] && count="$1"; shift ;;
    esac
  done

  search_messages "$query" "$count" "$sort" | jq --arg q "$query" '{
    total: .messages.total, query: $q,
    count: (.messages.matches | length),
    results: [.messages.matches[] | {
      date: (.ts | tonumber | strftime("%Y-%m-%d %H:%M:%S")),
      user: .user, channel: .channel.name, text: .text, url: .permalink
    }]
  }'
}

case "$1" in
  search) shift; cmd_search "$@" ;;
  *) echo "Error: Unknown command '$1'" >&2; show_help; exit 1 ;;
esac
