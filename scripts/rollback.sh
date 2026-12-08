#!/usr/bin/env bash
# Khôi phục toàn bộ mã nguồn, config.json và dịch vụ launchd về đúng trạng thái của <tag>.
# Hỗ trợ an toàn đường dẫn dự án có dấu cách cuối ("Management scheduler Agent ").
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "Cách dùng: bash scripts/rollback.sh <tag> [--dry-run]" >&2
  exit 1
fi

TAG="$1"
DRY_RUN=0
if [[ "${2:-}" == "--dry-run" ]]; then
  DRY_RUN=1
elif [[ $# -ge 2 ]]; then
  echo "Tham số không hợp lệ: $2 (chỉ hỗ trợ --dry-run)" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
LAUNCH_DIR="$HOME/Library/LaunchAgents"
UID_NUM="$(id -u)"

if ! git -C "$ROOT_DIR" rev-parse --verify "refs/tags/$TAG" >/dev/null 2>&1; then
  echo "❌ Không tìm thấy git tag '$TAG' trong kho mã nguồn." >&2
  exit 1
fi

TAG_COMMIT="$(git -C "$ROOT_DIR" rev-list -n 1 "$TAG")"
TAG_EPOCH="$(git -C "$ROOT_DIR" show -s --format=%ct "$TAG_COMMIT")"

# Tìm bản backup gần nhất trước (hoặc tại) thời điểm tag; nếu tag cũ hơn mọi backup thì dùng bản backup đầu tiên.
BACKUP_ROOT="$ROOT_DIR/backups"
CHOSEN_BACKUP=""
FIRST_BACKUP=""
if [[ -d "$BACKUP_ROOT" ]]; then
  while IFS= read -r d; do
    [[ -z "$d" ]] && continue
    base="$(basename "$d")"
    [[ -z "$FIRST_BACKUP" ]] && FIRST_BACKUP="$d"
    if [[ "$base" =~ ^([0-9]{8})-([0-9]{6})$ ]]; then
      b_epoch="$(/usr/bin/python3 -c "from datetime import datetime; print(int(datetime.strptime('$base', '%Y%m%d-%H%M%S').timestamp()))" 2>/dev/null || echo 0)"
      if [[ "$b_epoch" -le "$TAG_EPOCH" ]]; then
        CHOSEN_BACKUP="$d"
      fi
    fi
  done < <(find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d | sort)
  if [[ -z "$CHOSEN_BACKUP" && -n "$FIRST_BACKUP" ]]; then
    CHOSEN_BACKUP="$FIRST_BACKUP"
  fi
fi

SERVICES=("com.huyhoang.workstudy" "com.huyhoang.ntfylistener" "com.huyhoang.discordbot")
HAS_DISCORD_AT_TAG=0
if git -C "$ROOT_DIR" cat-file -e "$TAG:launchd/com.huyhoang.discordbot.plist" 2>/dev/null; then
  HAS_DISCORD_AT_TAG=1
fi

DIRTY_TREE=0
if [[ -n "$(git -C "$ROOT_DIR" status --porcelain)" ]]; then
  DIRTY_TREE=1
fi

if [[ "$DRY_RUN" -eq 1 ]]; then
  echo "=== [DRY-RUN] KẾ HOẠCH ROLLBACK VỀ TAG: $TAG ($TAG_COMMIT) ==="
  echo "Thư mục dự án: \"$ROOT_DIR\""
  echo "1) launchctl bootout các dịch vụ đang chạy: ${SERVICES[*]} (gui/$UID_NUM)"
  if [[ "$DIRTY_TREE" -eq 1 ]]; then
    echo "2) git stash push -u -m \"pre-rollback-$TAG\" && git checkout \"$TAG\""
  else
    echo "2) Working tree sạch -> git checkout \"$TAG\""
  fi
  if [[ -n "$CHOSEN_BACKUP" ]]; then
    echo "3) Khôi phục config.json & plist từ bản sao lưu: \"$CHOSEN_BACKUP\""
  else
    echo "3) (Chưa có thư mục backups/ -> giữ config.json theo git tag \"$TAG\")"
  fi
  if [[ "$HAS_DISCORD_AT_TAG" -eq 1 ]]; then
    echo "4) launchctl bootstrap lại workstudy, ntfylistener (và discordbot nếu có plist)"
  else
    echo "4) launchctl bootstrap lại com.huyhoang.workstudy & com.huyhoang.ntfylistener"
  fi
  echo "5) Hoàn tất xem trước [DRY-RUN] — không có thay đổi nào được thực hiện."
  exit 0
fi

echo "=== BẮT ĐẦU ROLLBACK VỀ TAG: $TAG ($TAG_COMMIT) ==="

echo "[1/5] Dừng các dịch vụ launchd com.huyhoang.*..."
for svc in "${SERVICES[@]}"; do
  launchctl bootout "gui/$UID_NUM/$svc" >/dev/null 2>&1 || true
done

echo "[2/5] Chuyển mã nguồn git sang tag '$TAG'..."
if [[ "$DIRTY_TREE" -eq 1 ]]; then
  git -C "$ROOT_DIR" stash push -u -m "pre-rollback-$TAG-$(date +%Y%m%d-%H%M%S)"
fi
git -C "$ROOT_DIR" checkout "$TAG"

echo "[3/5] Khôi phục config.json & plist từ bản sao lưu..."
if [[ -n "$CHOSEN_BACKUP" ]]; then
  if [[ -f "$CHOSEN_BACKUP/config.json" && "$TAG" == "v1.4-baseline" ]]; then
    cp -p "$CHOSEN_BACKUP/config.json" "$ROOT_DIR/config.json"
  fi
  mkdir -p "$LAUNCH_DIR"
  for plist_name in com.huyhoang.workstudy.plist com.huyhoang.ntfylistener.plist; do
    if [[ -f "$CHOSEN_BACKUP/$plist_name" ]]; then
      cp -p "$CHOSEN_BACKUP/$plist_name" "$LAUNCH_DIR/$plist_name"
    fi
  done
  if [[ "$HAS_DISCORD_AT_TAG" -eq 1 && -f "$CHOSEN_BACKUP/com.huyhoang.discordbot.plist" ]]; then
    cp -p "$CHOSEN_BACKUP/com.huyhoang.discordbot.plist" "$LAUNCH_DIR/com.huyhoang.discordbot.plist"
  elif [[ "$HAS_DISCORD_AT_TAG" -eq 0 && -f "$LAUNCH_DIR/com.huyhoang.discordbot.plist" ]]; then
    rm -f "$LAUNCH_DIR/com.huyhoang.discordbot.plist"
  fi
fi

echo "[4/5] Nạp lại dịch vụ launchd tương ứng với tag '$TAG'..."
for plist_name in com.huyhoang.workstudy.plist com.huyhoang.ntfylistener.plist; do
  if [[ -f "$LAUNCH_DIR/$plist_name" ]]; then
    launchctl bootstrap "gui/$UID_NUM" "$LAUNCH_DIR/$plist_name" >/dev/null 2>&1 || true
  fi
done
if [[ "$HAS_DISCORD_AT_TAG" -eq 1 && -f "$LAUNCH_DIR/com.huyhoang.discordbot.plist" ]]; then
  launchctl bootstrap "gui/$UID_NUM" "$LAUNCH_DIR/com.huyhoang.discordbot.plist" >/dev/null 2>&1 || true
fi

echo "[5/5] TÓM TẮT ROLLBACK:"
echo "  - HEAD hiện tại: $(git -C "$ROOT_DIR" rev-parse --short HEAD) ($TAG)"
echo "  - Nguồn backup : ${CHOSEN_BACKUP:-không dùng}"
echo "  - Discord bot  : $([[ "$HAS_DISCORD_AT_TAG" -eq 1 ]] && echo "có trong tag" || echo "đã gỡ về chế độ v1.4")"
