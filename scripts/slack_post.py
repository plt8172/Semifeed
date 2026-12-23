#!/usr/bin/env python3
"""카드마다 Slack 메시지 하나를 보낸다: 카드 이미지 + 캡션 미리보기 + 버튼.

자동 게시(`config/semifeed.json`의 `auto_publish: true`, 기본):
    메시지에 "잠시 뒤 자동 게시" 안내와 [지금 게시][반려] 버튼을 달고, 보낸 메시지를
    state/autopost.json(자동 게시 대기열)에 적는다. 이 파일을 main에 푸시하면 Worker Cron이
    대기열을 읽어 `auto_publish_delay_minutes`가 지난 카드부터 한 장씩 게시한다.
    그 전에 [반려]를 누르면 게시하지 않는다.
수동 승인(`auto_publish: false` 또는 --manual): 예전처럼 [승인][반려]만 달고 대기열에 적지 않는다.

    SEMIFEED_SLACK_BOT_TOKEN=xoxb-... python3 scripts/slack_post.py cards/2026-10-19/381bbabb74.json [...]
    python3 scripts/slack_post.py --dry-run cards/...json   # 보낼 내용만 출력

카드 이미지는 파일 업로드 대신 GitHub raw URL을 Block Kit 이미지 블록으로 보여 준다.
Instagram도 같은 URL에서 이미지를 받아 가므로, Slack에서 보이는 이미지가 그대로 게시된다.
그래서 이 스크립트는 카드를 커밋·푸시한 뒤에 실행해야 하며, 보내기 전에 raw URL이 열리는지 확인한다.

버튼 value는 카드 경로 키("2026-10-19/381bbabb74")다. Worker는 이 키로
raw URL의 <id>.json(캡션)과 <id>.jpg(이미지)를 찾는다.
릴스(scripts/reel.py가 만든 <id>-reel.json, `type: "reel"`)도 같은 방식으로 보낸다. 미리보기는 표지(<id>-reel.jpg)이고
Worker는 <id>-reel.mp4를 릴스로 올린다.

필요한 Slack 권한: chat:write (봇이 채널에 초대돼 있어야 한다).
종료 코드: 0 = 전부 전송, 1 = 하나 이상 실패.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import CONFIG_PATH, ROOT, load_json, write_json  # noqa: E402

SLACK_API = os.environ.get("SLACK_API_BASE", "https://slack.com/api")
CAPTION_LIMIT = 2200  # Instagram 캡션 최대 길이
HASHTAG_LIMIT = 30  # Instagram 해시태그 최대 개수
PREVIEW_LIMIT = 2800  # Slack section 텍스트 최대 3000자
QUEUE_PATH = ROOT / "state" / "autopost.json"
QUEUE_KEEP_DAYS = 3  # Worker는 하루 지난 항목을 게시하지 않는다. 기록용으로 조금 더 남긴다.
STATUS_BLOCK_ID = "semifeed_status"  # Worker가 상태 줄을 바꿔 끼울 때 찾는 id


def card_key(card_path: Path) -> str:
    """cards/<날짜>/<id>.json → "<날짜>/<id>". Worker와 약속한 버튼 value 형식."""
    return f"{card_path.parent.name}/{card_path.stem}"


def raw_url(config: dict, key: str, ext: str) -> str:
    repo = config.get("github_repo", "plt8172/Semifeed")
    branch = config.get("github_branch", "main")
    return f"https://raw.githubusercontent.com/{repo}/{branch}/cards/{key}.{ext}"


def is_reel(card: dict) -> bool:
    return card.get("type") == "reel"


def validate(card: dict, image_path: Path) -> list[str]:
    errors = [f"missing field: {k}" for k in ("id", "headline", "caption", "link") if not card.get(k)]
    if is_reel(card) and not image_path.with_suffix(".mp4").is_file():
        errors.append(f"reel video not rendered: {image_path.with_suffix('.mp4')}")
    caption = card.get("caption", "")
    if len(caption) > CAPTION_LIMIT:
        errors.append(f"caption {len(caption)} chars > {CAPTION_LIMIT}")
    if caption.count("#") > HASHTAG_LIMIT:
        errors.append(f"more than {HASHTAG_LIMIT} hashtags")
    if not image_path.is_file():
        errors.append(f"image not rendered: {image_path}")
    return errors


def wait_until_public(url: str, attempts: int = 6, delay: float = 5.0) -> bool:
    """푸시 직후 raw CDN에 반영되기까지 잠깐 걸릴 수 있어 몇 번 다시 확인한다."""
    for attempt in range(attempts):
        try:
            request = urllib.request.Request(url, method="HEAD")
            with urllib.request.urlopen(request, timeout=15) as response:
                if response.status == 200:
                    return True
        except urllib.error.URLError:
            pass
        if attempt < attempts - 1:
            time.sleep(delay)
    return False


def build_message(channel: str, card: dict, key: str, image_url: str, auto_delay: int | None = None) -> dict:
    """auto_delay가 있으면 자동 게시 안내와 [지금 게시][반려], 없으면 [승인][반려]."""
    caption = card["caption"]
    if len(caption) > PREVIEW_LIMIT:
        caption = caption[: PREVIEW_LIMIT - 1] + "…"
    blocks = [
        {"type": "image", "image_url": image_url, "alt_text": card["headline"]},
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*캡션 미리보기*\n{caption}"}},
        {"type": "context", "elements": [{"type": "mrkdwn", "text": f"원문: <{card['link']}|{card.get('source') or '기사 링크'}> · {'🎬 릴스' if is_reel(card) else '카드'} `{key}`"}]},
    ]
    if auto_delay is not None:
        status = f"🤖 {auto_delay}분쯤 뒤부터 자동으로 게시됩니다 (여러 장이면 5분 간격). 올리지 않으려면 [반려]를 누르세요."
        blocks.append({"type": "context", "block_id": STATUS_BLOCK_ID, "elements": [{"type": "mrkdwn", "text": status}]})
    approve_label = "지금 게시" if auto_delay is not None else "승인"
    blocks.append({
        "type": "actions",
        "block_id": "semifeed_review",
        "elements": [
            {"type": "button", "action_id": "approve", "style": "primary", "value": key,
             "text": {"type": "plain_text", "text": approve_label}},
            {"type": "button", "action_id": "reject", "style": "danger", "value": key,
             "text": {"type": "plain_text", "text": "반려"}},
        ],
    })
    prefix = "자동 게시 예정" if auto_delay is not None else "게시 승인 요청"
    if is_reel(card):
        prefix += " (릴스)"
    return {
        "channel": channel,
        "text": f"{prefix}: {card['headline']}",  # 알림·접근성용 대체 텍스트
        "unfurl_links": False,
        "unfurl_media": False,
        "blocks": blocks,
    }


def enqueue(queue_path: Path, entries: list[dict], now: dt.datetime) -> None:
    """자동 게시 대기열에 추가한다. 같은 카드는 한 번만 두고, 오래된 항목은 지운다."""
    queue = load_json(queue_path, {"items": []})
    cutoff = now - dt.timedelta(days=QUEUE_KEEP_DAYS)
    new_keys = {e["key"] for e in entries}
    items = [
        item for item in queue.get("items", [])
        if item.get("key") not in new_keys and dt.datetime.fromisoformat(item["queued_at"].replace("Z", "+00:00")) >= cutoff
    ]
    queue["items"] = items + entries
    write_json(queue_path, queue)


def post_message(token: str, message: dict) -> dict:
    request = urllib.request.Request(
        f"{SLACK_API}/chat.postMessage",
        data=json.dumps(message).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("cards", nargs="+", type=Path, help="cards/<날짜>/<id>.json")
    parser.add_argument("--config", type=Path, default=CONFIG_PATH)
    parser.add_argument("--dry-run", action="store_true", help="보내지 않고 메시지 JSON만 출력")
    parser.add_argument("--skip-url-check", action="store_true", help="raw URL 공개 여부 확인 생략 (테스트용)")
    parser.add_argument("--manual", action="store_true", help="자동 게시 설정과 무관하게 [승인][반려]로 보낸다")
    parser.add_argument("--queue", type=Path, default=QUEUE_PATH, help="자동 게시 대기열 파일")
    args = parser.parse_args()

    config = load_json(args.config, {})
    auto_delay = None if args.manual or not config.get("auto_publish") else int(config.get("auto_publish_delay_minutes", 10))
    queued: list[dict] = []
    # 클라우드 환경을 여러 프로젝트가 같이 쓰므로 변수 이름에 프로젝트 이름을 붙인다.
    # 예전 이름 SLACK_BOT_TOKEN은 환경에서 지워질 때까지만 대신 읽는다.
    channel = os.environ.get("SEMIFEED_SLACK_CHANNEL_ID") or config.get("slack_channel_id")
    token = os.environ.get("SEMIFEED_SLACK_BOT_TOKEN") or os.environ.get("SLACK_BOT_TOKEN", "")
    if not args.dry_run and not token:
        print("SEMIFEED_SLACK_BOT_TOKEN 환경 변수가 없습니다.", file=sys.stderr)
        return 1

    failed = 0
    for card_path in args.cards:
        card = load_json(card_path, {})
        key = card_key(card_path)
        image_url = raw_url(config, key, "jpg")
        errors = validate(card, card_path.with_suffix(".jpg"))
        if not errors and not args.dry_run and not args.skip_url_check:
            for ext in ("jpg", "json", "mp4") if is_reel(card) else ("jpg", "json"):
                if not wait_until_public(raw_url(config, key, ext)):
                    errors.append(f"not public yet (push first?): {raw_url(config, key, ext)}")
        if errors:
            failed += 1
            print(f"[FAIL] {card_path}: " + "; ".join(errors), file=sys.stderr)
            continue

        message = build_message(channel, card, key, image_url, auto_delay)
        if args.dry_run:
            print(json.dumps(message, ensure_ascii=False, indent=2))
            continue
        try:
            result = post_message(token, message)
        except urllib.error.URLError as error:
            result = {"ok": False, "error": str(error)}
        if result.get("ok"):
            print(f"[ok  ] {card_path} -> ts {result.get('ts')}", file=sys.stderr)
            if auto_delay is not None:
                now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
                queued.append({"key": key, "channel": result.get("channel") or channel, "ts": result.get("ts"),
                               "queued_at": now.isoformat().replace("+00:00", "Z")})
        else:
            failed += 1
            print(f"[FAIL] {card_path}: slack error {result.get('error')}", file=sys.stderr)
    if queued:
        enqueue(args.queue, queued, dt.datetime.now(dt.timezone.utc))
        print(f"[auto] {len(queued)}장 자동 게시 대기열에 추가: {args.queue} (main에 푸시해야 게시됩니다)", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
