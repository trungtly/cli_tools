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
ACTIVITY_MAX_THREADS=200

show_help() {
  echo "slackcat - Slack Search Tool"
  echo ""
  echo "Commands:"
  echo "  search <query> [count] [--sort relevance|timestamp] [--all] [--json|--md]"
  echo "  threads <query|url> [count] [--sort relevance|timestamp] [--all] [--json|--md]"
  echo "  info <identifier>"
}

if [ "$1" = "-h" ] || [ "$1" = "--help" ] || [ "$1" = "help" ] || [ -z "$1" ]; then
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
    -b "$COOKIE" -d "token=$TOKEN" ${extra_params:+-d "$extra_params"}
}

refresh_users_cache() {
  local should_refresh=0
  if [ ! -f "$USERS_CACHE" ]; then should_refresh=1
  else
    local age=$(($(date +%s) - $(/usr/bin/stat -f %m "$USERS_CACHE" 2>/dev/null || stat -c %Y "$USERS_CACHE" 2>/dev/null)))
    [ $age -gt $CACHE_MAX_AGE ] && should_refresh=1
  fi
  [ $should_refresh -eq 0 ] && { USER_CACHE_JSON=$(cat "$USERS_CACHE" 2>/dev/null || echo '{}'); return; }
  slack_api "users.list" | jq '.members | map(select(.deleted != true)) | map({(.id): {id: .id, name: .name, real_name: (.profile.real_name // .real_name)}}) | add' >"$USERS_CACHE"
  USER_CACHE_JSON=$(cat "$USERS_CACHE")
}

lookup_channel() {
  local channel_id="$1"
  [ ! -f "$CHANNELS_CACHE" ] && echo "{}" >"$CHANNELS_CACHE"
  local cached=$(jq -r --arg id "$channel_id" '.[$id] // empty' "$CHANNELS_CACHE")
  [ -n "$cached" ] && { echo "$cached"; return; }
  local name=$(slack_api "conversations.info" "channel=$channel_id" | jq -r '.channel.name')
  jq --arg id "$channel_id" --arg name "$name" '. + {($id): $name}' "$CHANNELS_CACHE" >"$CHANNELS_CACHE.tmp"
  mv "$CHANNELS_CACHE.tmp" "$CHANNELS_CACHE"
  echo "$name"
}

JQ_USER_HELPERS='
def user_obj($cache; $id):
  if $cache[$id] then {user_id: $id, username: ($cache[$id].name // $id), real_name: ($cache[$id].real_name // $cache[$id].name // $id)}
  else {user_id: $id, username: $id, real_name: $id} end;
def user_name($cache; $id):
  if $cache[$id].real_name then $cache[$id].real_name elif $cache[$id].name then "@" + $cache[$id].name else $id end;
def resolve_user_tags($cache):
  . as $text | [$text | scan("<@([A-Z0-9]+)>")] as $matches |
  if ($matches | length) > 0 then reduce $matches[] as $match ($text; ($match[0]) as $uid |
    if $cache[$uid].real_name then gsub("<@" + $uid + ">"; "@" + $cache[$uid].real_name)
    elif $cache[$uid].name then gsub("<@" + $uid + ">"; "@" + $cache[$uid].name) else . end)
  else $text end;
'

search_messages() {
  local query="$1" count="${2:-20}" sort="${3:-score}" fetch_all="${4:-false}"
  local per_page=100 matches_file=$(mktemp) page=1 first_result=""
  while true; do
    [ "$page" -gt 1 ] && sleep 3 && echo "Fetching page $page..." >&2
    local result=$(curl -s -X POST "https://slack.com/api/search.messages" \
      -H "Content-Type: application/x-www-form-urlencoded" -b "$COOKIE" \
      -d "token=$TOKEN" -d "query=$query" -d "sort=$sort" -d "sort_dir=desc" \
      -d "count=$per_page" -d "page=$page")
    local is_ok=$(echo "$result" | jq -r '.ok // false')
    if [ "$is_ok" = "false" ]; then
      local error=$(echo "$result" | jq -r '.error // "unknown"')
      [ "$error" = "rate_limited" ] && { echo "Rate limited! Waiting 60s..." >&2; sleep 60; continue; }; break
    fi
    [ -z "$first_result" ] && first_result="$result"
    echo "$result" | jq -c '.messages.matches[]?' >>"$matches_file"
    local fetched=$(wc -l < "$matches_file" | tr -d ' ')
    local page_matches=$(echo "$result" | jq '.messages.matches | length')
    [ "$page_matches" -lt "$per_page" ] && break
    if [ "$fetch_all" = "true" ]; then
      local page_count=$(echo "$result" | jq -r '.messages.pagination.page_count // 1')
      [ "$page_count" -gt 100 ] && page_count=100; [ "$page" -ge "$page_count" ] && break
    else [ "$fetched" -ge "$count" ] && break; fi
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
      --all) fetch_all=true; shift ;; --md) output_format="md"; shift ;;
      --json) output_format="json"; shift ;;
      *) [[ "$1" =~ ^[0-9]+$ ]] && count="$1"; shift ;;
    esac
  done
  local cache=$(cat "$USERS_CACHE" 2>/dev/null || echo '{}')
  local raw=$(search_messages "$query" "$count" "$sort" "$fetch_all")
  echo "$raw" | jq --argjson cache "$cache" --arg q "$query" "$JQ_USER_HELPERS"'{
    total: .messages.total, query: $q, count: (.messages.matches | length),
    results: [.messages.matches[] | {
      date: (.ts | tonumber | strftime("%Y-%m-%d %H:%M:%S")),
      user: user_obj($cache; .user), channel: .channel.name,
      text: (.text | resolve_user_tags($cache)), url: .permalink}]}'
}

cmd_threads() {
  local input="$1"
  if [[ "$input" =~ ^https?:// ]]; then cmd_threads_single "$@"
  else cmd_threads_multiple "$@"; fi
}

cmd_threads_multiple() {
  local query="$1"; shift
  local sort="score" count="10" fetch_all=false output_format="json"
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --sort) shift; [ "$1" = "timestamp" ] && sort="timestamp" || sort="score"; shift ;;
      --all) fetch_all=true; shift ;; --md) output_format="md"; shift ;;
      --json) output_format="json"; shift ;;
      *) [[ "$1" =~ ^[0-9]+$ ]] && count="$1"; shift ;;
    esac
  done
  local cache=$(cat "$USERS_CACHE" 2>/dev/null || echo '{}')
  local raw_results=$(search_messages "$query" "$count" "$sort" "$fetch_all")
  local plan=$(echo "$raw_results" | jq --argjson max "$ACTIVITY_MAX_THREADS" '
    (.messages.matches // []) as $matches |
    ($matches | map({
      thread_ts: (if (.permalink // "") | contains("thread_ts=") then
        (.permalink | capture("thread_ts=(?<ts>[0-9.]+)") | .ts) else (.thread_ts // .ts) end),
      channel_id: (.channel.id // ""), channel_name: (.channel.name // ""), permalink: (.permalink // "")})
    | map(select(.channel_id != "" and .thread_ts != ""))
    | unique_by(.channel_id + ":" + .thread_ts)) as $unique |
    {total_matches: (.messages.total // 0), unique_total: ($unique | length),
     limited: (($unique | length) > $max), threads: ($unique[0:$max])}')

  local threads_file=$(mktemp)
  local thread_index=0
  while IFS= read -r thread_spec; do
    [ -z "$thread_spec" ] && continue
    thread_index=$((thread_index + 1)); [ "$thread_index" -gt 1 ] && sleep 0.3
    local channel_id=$(echo "$thread_spec" | jq -r '.channel_id')
    local channel_name=$(echo "$thread_spec" | jq -r '.channel_name')
    local thread_ts=$(echo "$thread_spec" | jq -r '.thread_ts')
    local permalink=$(echo "$thread_spec" | jq -r '.permalink')
    [ -z "$channel_id" ] || [ -z "$thread_ts" ] && continue
    local resp=$(slack_api "conversations.replies" "channel=$channel_id&ts=$thread_ts&limit=200")
    local ok=$(echo "$resp" | jq -r '.ok // false'); [ "$ok" != "true" ] && continue
    echo "$resp" | jq --arg permalink "$permalink" --arg channel_id "$channel_id" \
      --arg channel_name "$channel_name" --arg thread_ts "$thread_ts" \
      --argjson cache "$cache" "$JQ_USER_HELPERS"'{
      thread_ts: $thread_ts, channel: {id: $channel_id, name: $channel_name}, permalink: $permalink,
      parent: (.messages[0] as $p | if $p then {ts: $p.ts,
        date: ($p.ts | tonumber | strftime("%Y-%m-%d %H:%M:%S")),
        text: (($p.text // "") | resolve_user_tags($cache)),
        user: user_obj($cache; $p.user)} else null end),
      replies: (if (.messages | length) > 1 then (.messages[1:] | map({ts: .ts,
        date: (.ts | tonumber | strftime("%Y-%m-%d %H:%M:%S")),
        text: ((.text // "") | resolve_user_tags($cache)),
        user: user_obj($cache; .user)})) else [] end)}' >>"$threads_file"
  done < <(echo "$plan" | jq -c '.threads[]?')

  local summary=$(jq -n --arg q "$query" --argjson plan "$plan" --slurpfile threads "$threads_file" '{
    query: $q, total_matches: $plan.total_matches, unique_threads: ($threads | length),
    message_count: ([$threads[] | (if .parent then 1 else 0 end) + (.replies | length)] | add // 0),
    threads: $threads}')
  rm -f "$threads_file"

  if [ "$output_format" = "md" ]; then
    echo "$summary" | jq -r '
      def trim: gsub("\\r"; " ") | gsub("\\n"; " ") | gsub("[[:space:]]+"; " ");
      def pad($len): . + (" " * ($len - length));
      def short_user($u): if $u == null then "unknown" elif ($u.real_name // "") != "" then $u.real_name
        elif ($u.username // "") != "" then "@" + $u.username else $u.user_id // "unknown" end;
      if (.threads | length) == 0 then "No threads found."
      else "Threads: " + .query + "\nFound: " + (.unique_threads | tostring) + " threads, " + (.message_count | tostring) + " messages\n\n" +
        ([.threads[] | . as $thread |
          ([short_user(.parent.user)] + [.replies[] | short_user(.user)] | map(length) | max) as $max_name |
          "---\n#" + .channel.name + "\n" + .permalink + "\n" +
          ((short_user(.parent.user) | pad($max_name)) + " · " + .parent.date + " · " + (.parent.text | trim)) +
          (if (.replies | length) > 0 then "\n" + (.replies | map((short_user(.user) | pad($max_name)) + " · " + .date + " · " + (.text | trim)) | join("\n")) else "" end)
        ] | join("\n\n")) end'
  else echo "$summary"; fi
}

cmd_threads_single() {
  local url="$1"; shift
  local channel_id=$(echo "$url" | sed -n 's|.*archives/\([^/]*\)/.*|\1|p')
  local msg_ts=$(echo "$url" | sed -n 's|.*/p\([0-9]*\).*|\1|p')
  local timestamp="${msg_ts:0:10}.${msg_ts:10}"
  local parent_ts="$timestamp"
  local url_thread_ts=$(echo "$url" | sed -n 's|.*[?&]thread_ts=\([0-9.]*\).*|\1|p')
  if [ -n "$url_thread_ts" ]; then parent_ts="$url_thread_ts"
  else
    local msg_data=$(slack_api "conversations.history" "channel=$channel_id&latest=$timestamp&inclusive=true&limit=1")
    local thread_ts=$(echo "$msg_data" | jq -r '.messages[0].thread_ts // empty')
    local msg_actual_ts=$(echo "$msg_data" | jq -r '.messages[0].ts // empty')
    [ -n "$thread_ts" ] && [ "$thread_ts" != "$msg_actual_ts" ] && parent_ts="$thread_ts"
  fi
  local channel=$(lookup_channel "$channel_id")
  local cache=$(cat "$USERS_CACHE" 2>/dev/null || echo '{}')
  slack_api "conversations.replies" "channel=$channel_id&ts=$parent_ts" |
    jq --arg url "$url" --arg ts "$timestamp" --arg ch "$channel" --argjson cache "$cache" "$JQ_USER_HELPERS"'{
      . as $resp | (.messages[] | select(.ts == $ts)) as $msg | {
        url: $url, channel: $ch,
        date: ($msg.ts | tonumber | strftime("%Y-%m-%d %H:%M:%S")),
        user: user_obj($cache; $msg.user),
        text: ($msg.text | resolve_user_tags($cache)),
        thread: (if ($resp.messages | length) > 1 then {count: ($resp.messages | length),
          messages: [$resp.messages[] | {date: (.ts | tonumber | strftime("%Y-%m-%d %H:%M:%S")),
            user: user_obj($cache; .user), text: (.text | resolve_user_tags($cache)),
            is_parent: (.thread_ts == .ts)}]} else null end)}}'
}

refresh_users_cache
USER_CACHE_JSON=$(cat "$USERS_CACHE" 2>/dev/null || echo '{}')

case "$1" in
  search) shift; cmd_search "$@" ;; threads) shift; cmd_threads "$@" ;;
  *) echo "Error: Unknown command '$1'" >&2; show_help; exit 1 ;;
esac
