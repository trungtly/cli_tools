#!/bin/bash
# slackcat - Slack Search Tool

TOKEN="${SLACK_TOKEN:-}"
COOKIE="${SLACK_COOKIE:-}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CACHE_DIR="$SCRIPT_DIR/data"
mkdir -p "$CACHE_DIR"
USERS_CACHE="$CACHE_DIR/slackcat_users_cache.json"
CHANNELS_CACHE="$CACHE_DIR/slackcat_channels_cache.json"
CACHE_MAX_AGE=86400
USER_CACHE_JSON="{}"

show_help() {
  echo "slackcat - Slack Search Tool"
  echo ""
  echo "Commands:"
  echo "  search <query> [count] [--sort relevance|timestamp] [--json|--md]"
  echo "  threads <query|url> [count] [--sort relevance|timestamp] [--json|--md]"
  echo "  info <identifier>"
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

refresh_users_cache() {
  local should_refresh=0
  if [ ! -f "$USERS_CACHE" ]; then
    should_refresh=1
  else
    local age=$(($(date +%s) - $(/usr/bin/stat -f %m "$USERS_CACHE" 2>/dev/null || stat -c %Y "$USERS_CACHE" 2>/dev/null)))
    [ $age -gt $CACHE_MAX_AGE ] && should_refresh=1
  fi
  if [ $should_refresh -eq 0 ]; then
    USER_CACHE_JSON=$(cat "$USERS_CACHE" 2>/dev/null || echo '{}')
    return
  fi
  slack_api "users.list" | jq '
    .members | map(select(.deleted != true))
    | map({(.id): {id: .id, name: .name, real_name: (.profile.real_name // .real_name)}})
    | add
  ' >"$USERS_CACHE"
  USER_CACHE_JSON=$(cat "$USERS_CACHE")
}

lookup_channel() {
  local channel_id="$1"
  [ ! -f "$CHANNELS_CACHE" ] && echo "{}" >"$CHANNELS_CACHE"
  local cached=$(jq -r --arg id "$channel_id" '.[$id] // empty' "$CHANNELS_CACHE")
  if [ -n "$cached" ]; then echo "$cached"; return; fi
  local name=$(slack_api "conversations.info" "channel=$channel_id" | jq -r '.channel.name')
  jq --arg id "$channel_id" --arg name "$name" '. + {($id): $name}' "$CHANNELS_CACHE" >"$CHANNELS_CACHE.tmp"
  mv "$CHANNELS_CACHE.tmp" "$CHANNELS_CACHE"
  echo "$name"
}

JQ_USER_HELPERS='
def user_obj($cache; $id):
  if $cache[$id] then
    {user_id: $id, username: ($cache[$id].name // $id), real_name: ($cache[$id].real_name // $cache[$id].name // $id)}
  else {user_id: $id, username: $id, real_name: $id} end;

def user_name($cache; $id):
  if $cache[$id].real_name then $cache[$id].real_name
  elif $cache[$id].name then "@" + $cache[$id].name
  else $id end;

def resolve_user_tags($cache):
  . as $text |
  [$text | scan("<@([A-Z0-9]+)>")] as $matches |
  if ($matches | length) > 0 then
    reduce $matches[] as $match ($text;
      ($match[0]) as $uid |
      if $cache[$uid].real_name then gsub("<@" + $uid + ">"; "@" + $cache[$uid].real_name)
      elif $cache[$uid].name then gsub("<@" + $uid + ">"; "@" + $cache[$uid].name)
      else . end)
  else $text end;
'

search_messages() {
  local query="$1" count="${2:-20}" sort="${3:-score}" fetch_all="${4:-false}"
  local per_page=100 matches_file=$(mktemp) page=1 first_result=""

  while true; do
    [ "$page" -gt 1 ] && sleep 3 && echo "Fetching page $page..." >&2
    local result=$(curl -s -X POST "https://slack.com/api/search.messages" \
      -H "Content-Type: application/x-www-form-urlencoded" \
      -b "$COOKIE" -d "token=$TOKEN" -d "query=$query" \
      -d "sort=$sort" -d "sort_dir=desc" -d "count=$per_page" -d "page=$page")
    local is_ok=$(echo "$result" | jq -r '.ok // false')
    if [ "$is_ok" = "false" ]; then
      local error=$(echo "$result" | jq -r '.error // "unknown"')
      [ "$error" = "rate_limited" ] && { echo "Rate limited! Waiting 60s..." >&2; sleep 60; continue; }
      break
    fi
    [ -z "$first_result" ] && first_result="$result"
    echo "$result" | jq -c '.messages.matches[]?' >>"$matches_file"
    local fetched=$(wc -l < "$matches_file" | tr -d ' ')
    local page_matches=$(echo "$result" | jq '.messages.matches | length')
    [ "$page_matches" -lt "$per_page" ] && break
    if [ "$fetch_all" = "true" ]; then
      local page_count=$(echo "$result" | jq -r '.messages.pagination.page_count // 1')
      [ "$page_count" -gt 100 ] && page_count=100
      [ "$page" -ge "$page_count" ] && break
    else
      [ "$fetched" -ge "$count" ] && break
    fi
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
  local sort="score" count="20" fetch_all=false output_format="json"

  while [[ $# -gt 0 ]]; do
    case "$1" in
      --sort) shift; [ "$1" = "timestamp" ] && sort="timestamp" || sort="score"; shift ;;
      --all) fetch_all=true; shift ;;
      --md) output_format="md"; shift ;;
      --json) output_format="json"; shift ;;
      *) [[ "$1" =~ ^[0-9]+$ ]] && count="$1"; shift ;;
    esac
  done

  local cache=$(cat "$USERS_CACHE" 2>/dev/null || echo '{}')
  local raw=$(search_messages "$query" "$count" "$sort" "$fetch_all")

  echo "$raw" | jq --argjson cache "$cache" --arg q "$query" "$JQ_USER_HELPERS"'{
    total: .messages.total, query: $q,
    count: (.messages.matches | length),
    results: [.messages.matches[] | {
      date: (.ts | tonumber | strftime("%Y-%m-%d %H:%M:%S")),
      user: user_obj($cache; .user),
      channel: .channel.name,
      text: (.text | resolve_user_tags($cache)),
      url: .permalink
    }]
  }'
}

refresh_users_cache
USER_CACHE_JSON=$(cat "$USERS_CACHE" 2>/dev/null || echo '{}')

case "$1" in
  search) shift; cmd_search "$@" ;;
  *) echo "Error: Unknown command '$1'" >&2; show_help; exit 1 ;;
esac
