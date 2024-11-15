#!/bin/bash

# slackcat - Slack Search Tool
# Minimal read-only Slack CLI for Claude Code

TOKEN="${SLACK_TOKEN:-}"
COOKIE="${SLACK_COOKIE:-}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CACHE_DIR="$SCRIPT_DIR/data"
mkdir -p "$CACHE_DIR"
USERS_CACHE="$CACHE_DIR/slackcat_users_cache.json"
CHANNELS_CACHE="$CACHE_DIR/slackcat_channels_cache.json"
CACHE_MAX_AGE=86400 # 24 hours
USER_CACHE_JSON="{}"
ACTIVITY_MAX_THREADS=200

# ============================================================================
# RATE LIMITS
# ============================================================================
# Browser session tokens (xoxc-/xoxd) are NOT subject to official API limits.
#
# Official Slack Apps (2026):  1 request/minute  (doesn't apply to us)
# Browser Sessions:            ~60+ requests/minute (tested 2026-02-01)
# Current slackcat:            ~200 requests/hour max (with 0.3s delays)
#
# The 2026 rate limit changes only affect official Slack apps distributed
# outside the Marketplace. Browser session tokens have separate, more lenient
# limits because they represent individual user activity, not app activity.
#
# Test results (2026-02-01):
#   - 60 consecutive API calls succeeded without rate limiting
#   - Current 0.3s delay between thread fetches is well within limits
# ============================================================================

# ============================================================================
# HELP
# ============================================================================

show_help() {
  cat <<'EOF'
slackcat - Slack Search Tool

Commands:
  search <query> [count] [--sort relevance|timestamp] [--all] [--json|--md] [-o file]
    count = number of individual MESSAGES (default: 20)

  threads <query|url> [count] [--sort relevance|timestamp] [--all] [--json|--md] [-o file]
    count = number of CONVERSATIONS/THREADS (default: 10)
    Note: each thread may contain multiple messages

  info <identifier> [-o file]

Basic Usage:
  slackcat search "database migration"       # 20 messages
  slackcat search "deployment" 50 --md       # 50 messages
  slackcat threads "sprint planning" --md    # 10 threads
  slackcat threads "api discussion" 20 --md  # 20 threads
  slackcat threads "https://example.slack.com/archives/C123/p1234567890"
  slackcat info "@alice"

Search Operators:
  in:#channel              Search in specific channel
  from:@user               Messages from specific user
  after:YYYY-MM-DD         Messages after date
  before:YYYY-MM-DD        Messages before date
  during:YYYY-MM           Messages during month
  has:link, has:file       Messages with links/files
  has:@me                  Messages mentioning you
  is:starred, is:pinned    Starred/pinned messages

  Combine: "term1 OR term2", "term1 term2" (AND), "-term" (NOT)

Examples:
  # Find recent discussions on a topic
  slackcat threads "docker migration" 20 --md

  # Search in specific channel with date range
  slackcat search "in:#engineering deployment after:2026-01-15" 30

  # Get team conversations about a feature
  slackcat threads "in:#frontend new-login-page" 15 --md

  # Find messages from team members about a bug
  slackcat search "from:@alice OR from:@bob login-error" 20

  # Save search results for review
  slackcat search "database migration" 50 -o migration-discussion.json
  slackcat threads "api redesign" 30 --md -o api-threads.md

Options:
  -o, --output FILE        Save results to file instead of stdout
  --all                    Fetch all results with pagination (max 10,000)
  --sort relevance         Sort by relevance (default)
  --sort timestamp         Sort chronologically
  --json / --md            Output format (json default)

Count Parameter:
  search:  number of messages (default: 20)
  threads: number of conversations (default: 10, each may have multiple messages)

Environment:
  SLACK_TOKEN              Your xoxc- token from browser
  SLACK_COOKIE             Your d=xoxd- cookie (URL-encoded)
  ACTIVITY_MAX_THREADS     Max threads to fetch (default: 200)

Rate Limits:
  Browser tokens: ~60+ req/min (tested 2026-02-01)
  Delays: 0.3s between threads, 3s between pages

Authentication:
  export SLACK_TOKEN='xoxc-...'
  export SLACK_COOKIE='d=xoxd-...'

Sample Outputs:

  search --json:
    {
      "total": 432,
      "query": "docker migration",
      "count": 2,
      "results": [{
        "date": "2026-01-15 10:23:45",
        "user": {"user_id": "U12345", "username": "alice", "real_name": "Alice Chen"},
        "channel": "engineering",
        "text": "Starting the docker migration this week, will update the docs",
        "url": "https://workspace.slack.com/archives/C123/p1234567890"
      }]
    }

  search --md:
    Search: docker migration
    Found: 2 of 432

    ---
    #engineering
    Alice Chen · 2026-01-15 10:23:45 · Starting the docker migration this week, will update the docs
    https://workspace.slack.com/archives/C123/p1234567890

    ---
    #engineering
    Bob Smith  · 2026-01-15 11:45:12 · Should we use Docker Compose or Kubernetes?
    https://workspace.slack.com/archives/C123/p1234567891

  threads --json:
    {
      "query": "database schema",
      "unique_threads": 1,
      "message_count": 3,
      "threads": [{
        "channel": {"name": "backend"},
        "permalink": "https://workspace.slack.com/archives/C456/p9876543210",
        "parent": {
          "date": "2026-01-20 14:30:00",
          "text": "Proposal for the new user table schema",
          "user": {"user_id": "U67890", "username": "bob", "real_name": "Bob Smith"}
        },
        "replies": [{
          "date": "2026-01-20 15:12:33",
          "text": "Looks good, should we add an index on email?",
          "user": {"user_id": "U11111", "username": "carol", "real_name": "Carol Lee"}
        }]
      }]
    }

  threads --md:
    Threads: database schema
    Found: 2 threads, 5 messages

    ---
    #backend
    https://workspace.slack.com/archives/C456/p9876543210
    Bob Smith · 2026-01-20 14:30:00 · Proposal for the new user table schema
    Carol Lee · 2026-01-20 15:12:33 · Looks good, should we add an index on email?
    Bob Smith · 2026-01-20 15:45:10 · Good catch, I'll add that index

    ---
    DM: Alice Chen
    https://workspace.slack.com/archives/D12345/p1234567890
    Alice Chen · 2026-01-21 09:00:00 · Hey, can you review the PR?
    Dave       · 2026-01-21 09:15:30 · Sure, looking at it now
EOF
}

if [ "$1" = "-h" ] || [ "$1" = "--help" ] || [ "$1" = "help" ] || [ -z "$1" ]; then
  show_help
  exit 0
fi

if [ -z "$TOKEN" ] || [ -z "$COOKIE" ]; then
  echo "Error: SLACK_TOKEN and SLACK_COOKIE must be set" >&2
  exit 1
fi

# ============================================================================
# CACHING
# ============================================================================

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
    .members
    | map(select(.deleted != true))
    | map({(.id): {id: .id, name: .name, real_name: (.profile.real_name // .real_name)}})
    | add
  ' >"$USERS_CACHE"
  
  USER_CACHE_JSON=$(cat "$USERS_CACHE")
}

lookup_channel() {
  local channel_id="$1"
  [ ! -f "$CHANNELS_CACHE" ] && echo "{}" >"$CHANNELS_CACHE"
  
  local cached=$(jq -r --arg id "$channel_id" '.[$id] // empty' "$CHANNELS_CACHE")
  if [ -n "$cached" ]; then
    echo "$cached"
    return
  fi
  
  local name=$(slack_api "conversations.info" "channel=$channel_id" | jq -r '.channel.name')
  jq --arg id "$channel_id" --arg name "$name" '. + {($id): $name}' "$CHANNELS_CACHE" >"$CHANNELS_CACHE.tmp"
  mv "$CHANNELS_CACHE.tmp" "$CHANNELS_CACHE"
  echo "$name"
}

# ============================================================================
# API HELPERS
# ============================================================================

slack_api() {
  local endpoint="$1"
  local extra_params="$2"
  curl -s -X POST "https://slack.com/api/$endpoint" \
    -H "Content-Type: application/x-www-form-urlencoded" \
    -b "$COOKIE" \
    -d "token=$TOKEN" \
    ${extra_params:+-d "$extra_params"}
}

# Single unified search function
search_messages() {
  local query="$1"
  local count="${2:-20}"
  local sort="${3:-score}"
  local fetch_all="${4:-false}"

  local per_page=100
  local matches_file=$(mktemp)
  local page=1
  local total=0
  local first_result=""

  # Fetch pages
  while true; do
    [ "$page" -gt 1 ] && sleep 3 && echo "Fetching page $page..." >&2

    local result=$(curl -s -X POST "https://slack.com/api/search.messages" \
      -H "Content-Type: application/x-www-form-urlencoded" \
      -b "$COOKIE" \
      -d "token=$TOKEN" \
      -d "query=$query" \
      -d "sort=$sort" \
      -d "sort_dir=desc" \
      -d "count=$per_page" \
      -d "page=$page")
    
    # Check for errors
    local is_ok=$(echo "$result" | jq -r '.ok // false')
    if [ "$is_ok" = "false" ]; then
      local error=$(echo "$result" | jq -r '.error // "unknown"')
      if [ "$error" = "rate_limited" ]; then
        echo "Rate limited! Waiting 60 seconds..." >&2
        sleep 60
        continue
      fi
      break
    fi
    
    [ -z "$first_result" ] && first_result="$result"
    echo "$result" | jq -c '.messages.matches[]?' >>"$matches_file"

    # Check if we should continue
    local fetched=$(wc -l < "$matches_file" | tr -d ' ')
    local page_matches=$(echo "$result" | jq '.messages.matches | length')

    # Stop if page returned less than per_page results (no more pages available)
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
  
  # Build final result
  local matches_json='[]'
  if [ -s "$matches_file" ]; then
    matches_json=$(jq -s ".[:${count}]" "$matches_file")
  fi
  rm -f "$matches_file"
  
  total=$(echo "$first_result" | jq -r '.messages.total // 0')
  jq -n \
    --arg q "$query" \
    --argjson total "$total" \
    --argjson matches "$matches_json" \
    '{ok: true, query: $q, messages: {total: $total, matches: $matches}}'
}

# ============================================================================
# JQ HELPERS
# ============================================================================

# Shared jq function for user name resolution
JQ_USER_HELPERS='
def user_obj($cache; $id):
  if $cache[$id] then
    {
      user_id: $id,
      username: ($cache[$id].name // $id),
      real_name: ($cache[$id].real_name // $cache[$id].name // $id)
    }
  else
    {user_id: $id, username: $id, real_name: $id}
  end;

def user_name($cache; $id):
  if $cache[$id].real_name then $cache[$id].real_name
  elif $cache[$id].name then "@" + $cache[$id].name
  else $id end;

def resolve_user_tags($cache):
  . as $text |
  [$text | scan("<@([A-Z0-9]+)>")] as $matches |
  if ($matches | length) > 0 then
    reduce $matches[] as $match (
      $text;
      ($match[0]) as $uid |
      if $cache[$uid].real_name then
        gsub("<@" + $uid + ">"; "@" + $cache[$uid].real_name)
      elif $cache[$uid].name then
        gsub("<@" + $uid + ">"; "@" + $cache[$uid].name)
      else . end
    )
  else $text end;
'

# ============================================================================
# COMMANDS
# ============================================================================

cmd_search() {
  local query="$1"
  shift

  local sort="score"
  local count="20"
  local fetch_all=false
  local output_file=""
  local output_format="json"

  while [[ $# -gt 0 ]]; do
    case "$1" in
      --sort) shift; [ "$1" = "timestamp" ] && sort="timestamp" || sort="score"; shift ;;
      --all) fetch_all=true; shift ;;
      --md) output_format="md"; shift ;;
      --json) output_format="json"; shift ;;
      -o|--output) shift; output_file="$1"; shift ;;
      *) [[ "$1" =~ ^[0-9]+$ ]] && count="$1"; shift ;;
    esac
  done

  local cache=$(cat "$USERS_CACHE" 2>/dev/null || echo '{}')
  local raw=$(search_messages "$query" "$count" "$sort" "$fetch_all")

  local json_result=$(echo "$raw" | jq --argjson cache "$cache" --arg q "$query" "$JQ_USER_HELPERS"'{
    total: .messages.total,
    query: $q,
    count: (.messages.matches | length),
    results: [
      .messages.matches[] | {
        date: (.ts | tonumber | strftime("%Y-%m-%d %H:%M:%S")),
        user: user_obj($cache; .user),
        channel: .channel.name,
        text: (.text | resolve_user_tags($cache)),
        url: .permalink
      }
    ]
  }')

  if [ "$output_format" = "md" ]; then
    local result=$(echo "$json_result" | jq -r '
      def trim: gsub("\\r"; " ") | gsub("\\n"; " ") | gsub("[[:space:]]+"; " ");
      def pad($len): . + (" " * ($len - length));

      (.results | map(.user.real_name | length) | max // 0) as $max_name |
      "Search: " + .query + "\n" +
      "Found: " + (.count | tostring) + " of " + (.total | tostring) + "\n\n" +
      ([.results[] |
        "---\n" +
        "#" + .channel + "\n" +
        (.user.real_name | pad($max_name)) + " · " + .date + " · " + (.text | trim) + "\n" +
        .url
      ] | join("\n\n"))
    ')
  else
    local result="$json_result"
  fi

  if [ -n "$output_file" ]; then
    echo "$result" > "$output_file"
    echo "Saved $(echo "$json_result" | jq '.count') results to $output_file" >&2
  else
    echo "$result"
  fi
}

cmd_threads() {
  local input="$1"
  
  # Auto-detect: URL vs search query
  if [[ "$input" =~ ^https?:// ]]; then
    cmd_threads_single "$@"
  else
    cmd_threads_multiple "$@"
  fi
}

cmd_threads_multiple() {
  local query="$1"
  shift

  local sort="score"
  local count="10"
  local fetch_all=false
  local output_format="json"
  local output_file=""
  
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --sort) shift; [ "$1" = "timestamp" ] && sort="timestamp" || sort="score"; shift ;;
      --all) fetch_all=true; shift ;;
      --md) output_format="md"; shift ;;
      --json) output_format="json"; shift ;;
      -o|--output) shift; output_file="$1"; shift ;;
      *) [[ "$1" =~ ^[0-9]+$ ]] && count="$1"; shift ;;
    esac
  done
  
  local cache=$(cat "$USERS_CACHE" 2>/dev/null || echo '{}')
  local max_threads="${ACTIVITY_MAX_THREADS:-200}"
  local raw_results=$(search_messages "$query" "$count" "$sort" "$fetch_all")
  
  # Extract unique threads
  local plan=$(echo "$raw_results" | jq --argjson max "$max_threads" '
    (.messages.matches // []) as $matches |
    ($matches
      | map({
          thread_ts: (
            if (.permalink // "") | contains("thread_ts=") then
              (.permalink | capture("thread_ts=(?<ts>[0-9.]+)") | .ts)
            else
              (.thread_ts // .ts)
            end
          ),
          channel_id: (.channel.id // ""),
          channel_name: (.channel.name // ""),
          permalink: (.permalink // "")
        })
      | map(select(.channel_id != "" and .thread_ts != ""))
      | unique_by(.channel_id + ":" + .thread_ts)
    ) as $unique |
    {
      total_matches: (.messages.total // 0),
      considered_matches: ($matches | length),
      unique_total: ($unique | length),
      limited: (($unique | length) > $max),
      threads: ($unique[0:$max])
    }
  ')
  
  local threads_file=$(mktemp)
  local thread_index=0
  
  # Fetch each thread
  while IFS= read -r thread_spec; do
    [ -z "$thread_spec" ] && continue
    thread_index=$((thread_index + 1))
    [ "$thread_index" -gt 1 ] && sleep 0.3
    
    local channel_id=$(echo "$thread_spec" | jq -r '.channel_id')
    local channel_name=$(echo "$thread_spec" | jq -r '.channel_name')
    local thread_ts=$(echo "$thread_spec" | jq -r '.thread_ts')
    local permalink=$(echo "$thread_spec" | jq -r '.permalink')
    
    [ -z "$channel_id" ] || [ -z "$thread_ts" ] && continue
    
    # Resolve DM channel names
    if [[ "$channel_name" =~ ^U[A-Z0-9]+ ]]; then
      local user_real_name=$(echo "$cache" | jq -r --arg uid "$channel_name" '.[$uid].real_name // empty')
      local user_name=$(echo "$cache" | jq -r --arg uid "$channel_name" '.[$uid].name // empty')
      [ -n "$user_real_name" ] && channel_name="DM: $user_real_name" || [ -n "$user_name" ] && channel_name="DM: @$user_name" || channel_name="DM: $channel_name"
    fi
    
    local resp=$(slack_api "conversations.replies" "channel=$channel_id&ts=$thread_ts&limit=200")
    local ok=$(echo "$resp" | jq -r '.ok // false')
    [ "$ok" != "true" ] && continue
    
    echo "$resp" | jq --arg permalink "$permalink" --arg channel_id "$channel_id" --arg channel_name "$channel_name" --arg thread_ts "$thread_ts" --argjson cache "$cache" "$JQ_USER_HELPERS"'{
        thread_ts: $thread_ts,
        channel: {id: $channel_id, name: $channel_name},
        permalink: $permalink,
        parent: (
          .messages[0] as $p |
          if $p then {
            ts: $p.ts,
            date: ($p.ts | tonumber | strftime("%Y-%m-%d %H:%M:%S")),
            text: (($p.text // "") | resolve_user_tags($cache)),
            user: user_obj($cache; $p.user)
          } else null end
        ),
        replies: (
          if (.messages | length) > 1 then
            (.messages[1:] | map({
              ts: .ts,
              date: (.ts | tonumber | strftime("%Y-%m-%d %H:%M:%S")),
              text: ((.text // "") | resolve_user_tags($cache)),
              user: user_obj($cache; .user)
            }))
          else [] end
        )
      }
    ' >>"$threads_file"
  done < <(echo "$plan" | jq -c '.threads[]?')
  
  # Build summary
  local summary=$(jq -n \
    --arg q "$query" \
    --argjson plan "$plan" \
    --slurpfile threads "$threads_file" \
    '{
      query: $q,
      total_matches: $plan.total_matches,
      considered_matches: $plan.considered_matches,
      unique_thread_candidates: $plan.unique_total,
      unique_threads: ($threads | length),
      message_count: ([$threads[] | (if .parent then 1 else 0 end) + (.replies | length)] | add // 0),
      limited: $plan.limited,
      threads: $threads
    }')
  
  rm -f "$threads_file"
  
  # Output
  if [ "$output_format" = "md" ]; then
    local result=$(echo "$summary" | jq -r '
      def trim: gsub("\\r"; " ") | gsub("\\n"; " ") | gsub("[[:space:]]+"; " ") | gsub("^[[:space:]]+|[[:space:]]+$"; "");
      def pad($len): . + (" " * ($len - length));
      def short_user($u):
        if $u == null then "unknown"
        elif ($u.real_name // "") != "" then $u.real_name
        elif ($u.username // "") != "" then "@" + $u.username
        else $u.user_id // "unknown" end;
      if (.threads | length) == 0 then
        "No threads found for query \"" + .query + "\"."
      else
        "Threads: " + .query + "\n" +
        "Found: " + (.unique_threads | tostring) + " threads, " + (.message_count | tostring) + " messages\n\n" +
        ([.threads[] |
          . as $thread |
          ([short_user(.parent.user)] + [.replies[] | short_user(.user)] | map(length) | max) as $max_name |
          "---\n" +
          (if .channel.name | startswith("DM:") then .channel.name else "#" + .channel.name end) + "\n" +
          .permalink + "\n" +
          ((short_user(.parent.user) | pad($max_name)) + " · " + .parent.date + " · " + (.parent.text | trim)) +
          (if (.replies | length) > 0 then
            "\n" + (.replies | map((short_user(.user) | pad($max_name)) + " · " + .date + " · " + (.text | trim)) | join("\n"))
           else "" end)
        ] | join("\n\n"))
      end
    ')
  else
    local result="$summary"
  fi
  
  if [ -n "$output_file" ]; then
    echo "$result" > "$output_file"
    echo "Saved $(echo "$summary" | jq '.unique_threads') threads to $output_file" >&2
  else
    echo "$result"
  fi
}

cmd_threads_single() {
  local url="$1"
  shift
  local output_file=""
  
  while [[ $# -gt 0 ]]; do
    case "$1" in
      -o|--output) shift; output_file="$1"; shift ;;
      *) shift ;;
    esac
  done
  
  local channel_id=$(echo "$url" | sed -n 's|.*archives/\([^/]*\)/.*|\1|p')
  local msg_ts=$(echo "$url" | sed -n 's|.*/p\([0-9]*\).*|\1|p')
  local timestamp="${msg_ts:0:10}.${msg_ts:10}"
  
  local parent_ts="$timestamp"
  local url_thread_ts=$(echo "$url" | sed -n 's|.*[?&]thread_ts=\([0-9.]*\).*|\1|p')
  
  if [ -n "$url_thread_ts" ]; then
    parent_ts="$url_thread_ts"
  else
    local msg_data=$(slack_api "conversations.history" "channel=$channel_id&latest=$timestamp&inclusive=true&limit=1")
    local thread_ts=$(echo "$msg_data" | jq -r '.messages[0].thread_ts // empty')
    local msg_actual_ts=$(echo "$msg_data" | jq -r '.messages[0].ts // empty')
    [ -n "$thread_ts" ] && [ "$thread_ts" != "$msg_actual_ts" ] && parent_ts="$thread_ts"
  fi
  
  local channel=$(lookup_channel "$channel_id")
  local cache=$(cat "$USERS_CACHE" 2>/dev/null || echo '{}')
  
  local result=$(slack_api "conversations.replies" "channel=$channel_id&ts=$parent_ts" |
    jq --arg url "$url" --arg ts "$timestamp" --arg ch "$channel" --argjson cache "$cache" "$JQ_USER_HELPERS"'{
        . as $resp |
        (.messages[] | select(.ts == $ts)) as $msg |
        {
          url: $url,
          channel: $ch,
          date: ($msg.ts | tonumber | strftime("%Y-%m-%d %H:%M:%S")),
          user: user_obj($cache; $msg.user),
          text: ($msg.text | resolve_user_tags($cache)),
          thread: (
            if ($resp.messages | length) > 1 then {
              count: ($resp.messages | length),
              messages: [
                $resp.messages[] | {
                  date: (.ts | tonumber | strftime("%Y-%m-%d %H:%M:%S")),
                  user: user_obj($cache; .user),
                  text: (.text | resolve_user_tags($cache)),
                  is_parent: (.thread_ts == .ts)
                }
              ]
            } else null end
          )
        }
      }
    ')
  
  if [ -n "$output_file" ]; then
    echo "$result" > "$output_file"
    echo "Saved thread to $output_file" >&2
  else
    echo "$result"
  fi
}

cmd_info() {
  local id="$1"
  shift
  local output_file=""
  
  while [[ $# -gt 0 ]]; do
    case "$1" in
      -o|--output) shift; output_file="$1"; shift ;;
      *) shift ;;
    esac
  done
  
  local result=""
  case "$id" in
    U*) result=$(slack_api "users.info" "user=$id" | jq '{type: "user", user_id: .user.id, username: .user.name, real_name: .user.real_name, email: .user.profile.email}') ;;
    @*) result=$(slack_api "users.list" | jq --arg u "${id#@}" '[.members[] | select(.name == $u or .profile.display_name == $u) | {type: "user", user_id: .id, username: .name, real_name: .real_name, email: .profile.email}] | .[0]') ;;
    C*|G*) result=$(slack_api "conversations.info" "channel=$id" | jq '{type: "channel", channel_id: .channel.id, name: .channel.name, is_private: .channel.is_private}') ;;
    \#*) result=$(slack_api "conversations.list" "types=public_channel,private_channel&limit=1000" | jq --arg n "${id#\#}" '[.channels[] | select(.name == $n) | {type: "channel", channel_id: .id, name: .name, is_private: .is_private}] | .[0]') ;;
    *) echo '{"error": "Invalid identifier"}' >&2; exit 1 ;;
  esac
  
  if [ -n "$output_file" ]; then
    echo "$result" > "$output_file"
    echo "Saved info to $output_file" >&2
  else
    echo "$result"
  fi
}

# ============================================================================
# MAIN
# ============================================================================

refresh_users_cache
USER_CACHE_JSON=$(cat "$USERS_CACHE" 2>/dev/null || echo '{}')

case "$1" in
  search) shift; cmd_search "$@" ;;
  threads) shift; cmd_threads "$@" ;;
  info) shift; cmd_info "$@" ;;
  *) echo "Error: Unknown command '$1'" >&2; show_help; exit 1 ;;
esac
