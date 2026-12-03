#!/usr/bin/env bash
# ==============================================================================
# Arffy AI-RJ Shared CLI Shell Library
# ==============================================================================

# Formatting and colors
if [ -t 1 ]; then
  C_RESET="\033[0m"
  C_BOLD="\033[1m"
  C_GREEN="\033[32m"
  C_BLUE="\033[34m"
  C_YELLOW="\033[33m"
  C_RED="\033[31m"
  C_CYAN="\033[36m"
else
  C_RESET=""
  C_BOLD=""
  C_GREEN=""
  C_BLUE=""
  C_YELLOW=""
  C_RED=""
  C_CYAN=""
fi

format_duration() {
  local total_seconds="${1:-0}"
  local mins=$((total_seconds / 60))
  local secs=$((total_seconds % 60))
  printf "%02d:%02d\n" "$mins" "$secs"
}

log_info() {
  echo -e "${C_CYAN}>> [INFO]${C_RESET} $*"
}

log_success() {
  echo -e "${C_GREEN}>> [SUCCESS]${C_RESET} $*"
}

log_warn() {
  echo -e "${C_YELLOW}>> [WARN]${C_RESET} $*"
}

log_error() {
  echo -e "${C_RED}>> [ERROR]${C_RESET} $*" >&2
}

check_tcp_port() {
  local host="${1:-127.0.0.1}"
  local port="${2:-8000}"
  local timeout_s="${3:-1}"

  if command -v nc &>/dev/null; then
    nc -z -w "$timeout_s" "$host" "$port" 2>/dev/null
    return $?
  elif (echo > /dev/tcp/"$host"/"$port") 2>/dev/null; then
    return 0
  else
    # Fallback to python
    python3 -c "import socket; s = socket.socket(); s.settimeout($timeout_s); exit(s.connect_ex(('$host', int($port))))" 2>/dev/null
    return $?
  fi
}
