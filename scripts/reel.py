#!/usr/bin/env python3
"""카드 하나를 숫자 릴스(1080×1920, 9:16 MP4)로 만든다. 디자인은 카드(photo 레이아웃)와 같다.

    python3 scripts/reel.py cards/2026-12-23/24a98f7e9d.json
    → 같은 폴더에 24a98f7e9d-reel.mp4, 24a98f7e9d-reel.jpg(표지·Slack 미리보기), 24a98f7e9d-reel.json(게시 정보)
    python3 scripts/reel.py --image some.jpg cards/...json   # 사진 파일을 직접 지정한다 (카드의 photo.file 대신)
    python3 scripts/reel.py --frames 0,3.5,12 cards/...json  # 영상 대신 그 시각의 정지 화면만 찍는다 (확인용)

카드 JSON에 `reel` 필드가 있어야 한다 (RUN.md 3-2):
    number       화면 가득 띄울 숫자 (예: "220억달러", "9%p"). 기사에 있는 숫자 그대로
    number_note  선택. 숫자 위 작은 글자 (예: "최대", "격차")
    hook         숫자 밑 첫 문장. 첫 3초 동안 보인다. 숫자가 무엇인지 한 줄로
    ending       마지막 문장. 공유·저장 이유 (예: "하이닉스 다니는 친구에게 보내 주세요")
    status       선택. "확정" | "전망" | "보도". 전망·보도면 출처 옆에 표시된다
    bullets      선택. 없으면 카드의 bullets
    caption      선택. 없으면 카드의 caption

제목·요약·출처·분류·날짜·사진은 카드 것을 그대로 쓴다. 게시 정보(<id>-reel.json)는 카드 JSON과 같은 모양이고
`type: "reel"`이 붙는다. Worker는 이 값을 보고 이미지 대신 릴스로 올린다.
소리는 나레이션 없이 낮은 배경음과, 요약이 나타날 때의 작은 효과음을 합성해 넣는다.
글자가 영역을 넘치면 영상을 만들지 않고 종료 코드 2로 끝낸다.
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import mimetypes
import os
import subprocess
import sys
import tempfile
import wave
from datetime import datetime
from pathlib import Path

import numpy as np
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, load_json, write_json  # noqa: E402

TEMPLATE = ROOT / "templates" / "reels" / "number.html"
FALLBACK_CHROMIUM = "/opt/pw-browsers/chromium"
WIDTH, HEIGHT, FPS = 1080, 1920, 30
SR = 48000
STATUS_SHOWN = {"전망", "보도"}

FILL_SCRIPT = """
(d) => {
  const set = (field, value) => {
    const el = document.querySelector(`[data-field="${field}"]`);
    if (el) el.textContent = value ?? '';
  };
  for (const k of ['headline', 'category', 'source', 'number', 'hook', 'ending']) set(k, d[k]);
  set('published-at', d.date);
  set('number-note', d.number_note);
  set('status', d.status);
  set('image-credit', d.image_credit);
  if (!d.status) {
    const s = document.querySelector('[data-field="status"]');
    s.previousSibling.textContent = '';
  }
  const note = document.querySelector('[data-field="number-note"]');
  if (!d.number_note) note.remove();
  document.querySelector('[data-field="bullets"]').replaceChildren(...d.bullets.map((t) => {
    const li = document.createElement('li');
    li.textContent = t;
    return li;
  }));
  const img = document.querySelector('[data-field="image"]');
  if (d.image) { img.src = d.image; img.hidden = false; }
}
"""

OVERFLOW_SCRIPT = """
() => {
  // 다 나타난 마지막 화면에서 잰다 (훅 동안에는 숫자를 아래로 옮겨 두어 높이가 다르게 잡힌다).
  window.seek(window.duration());
  const story = document.querySelector('.story');
  const h1 = document.querySelector('h1');
  const number = document.querySelector('.number');
  const problems = [];
  if (story.scrollHeight > story.clientHeight + 1) problems.push('본문 묶음');
  if (h1.scrollHeight > h1.clientHeight + 1) problems.push('제목');
  if (number.scrollWidth > story.clientWidth + 1) problems.push('숫자');
  window.seek(0);
  return problems;
}
"""


def display_date(value: str) -> str:
    try:
        return datetime.fromisoformat(value).strftime("%Y.%m.%d")
    except (TypeError, ValueError):
        return (value or "")[:10].replace("-", ".")


def data_uri(path: Path) -> str:
    mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
    return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}"


def reel_fields(card: dict, card_path: Path, image: Path | None) -> dict:
    reel = card.get("reel") or {}
    missing = [k for k in ("number", "hook", "ending") if not reel.get(k)]
    if missing:
        raise SystemExit(f"{card_path}: reel 필드에 {', '.join(missing)} 없음")
    if image is None and (card.get("photo") or {}).get("file"):
        candidate = card_path.parent / card["photo"]["file"]
        image = candidate if candidate.exists() else None
    status = reel.get("status") if reel.get("status") in STATUS_SHOWN else ""
    return {
        "headline": card["headline"],
        "bullets": reel.get("bullets") or card.get("bullets", []),
        "category": card.get("category", ""),
        "date": display_date(card.get("published_at", "")),
        "source": card.get("source", ""),
        "number": reel["number"],
        "number_note": reel.get("number_note", ""),
        "hook": reel["hook"],
        "ending": reel["ending"],
        "status": status,
        "image_credit": card.get("image_credit") or (card.get("photo") or {}).get("credit", ""),
        "image": data_uri(image) if image else "",
    }


def open_page(browser, fields: dict):
    page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)
    page.goto(TEMPLATE.as_uri())
    page.evaluate(FILL_SCRIPT, fields)
    page.evaluate("document.fonts.ready")
    page.wait_for_function("[...document.images].every((i) => i.hidden || i.complete)")
    page.evaluate("window.seek(0)")
    return page


def shot(page, t: float) -> bytes:
    page.evaluate(f"window.seek({t})")
    return page.locator(".reel").screenshot(type="jpeg", quality=90)


def reveal_times(page) -> list[float]:
    return page.evaluate("(() => { const x = layoutTimes(); return [...x.bullets, x.ending]; })()")


def synth_audio(duration: float, cues: list[float], out: Path) -> None:
    """낮은 화음 배경음 + 요약이 나타날 때 작은 '톡' 소리. 나레이션은 없다."""
    n = int(duration * SR)
    t = np.arange(n) / SR
    bed = np.zeros(n)
    for freq, gain in ((110.0, 0.5), (164.81, 0.35), (220.0, 0.3), (261.63, 0.18), (329.63, 0.12)):
        wobble = 1 + 0.002 * np.sin(2 * np.pi * 0.13 * t + freq)
        bed += gain * np.sin(2 * np.pi * freq * wobble * t)
    bed *= 0.75 + 0.25 * np.sin(2 * np.pi * 0.08 * t)
    # 한 극 저역 통과로 날카로운 성분을 줄인다.
    alpha = 1 - math.exp(-2 * math.pi * 900 / SR)
    smooth = np.empty_like(bed)
    acc = 0.0
    for i in range(0, n, 4800):
        chunk = bed[i:i + 4800]
        for j, v in enumerate(chunk):
            acc += alpha * (v - acc)
            smooth[i + j] = acc
    fade = np.minimum(1, np.minimum(t / 1.2, (duration - t) / 1.5))
    mix = 0.05 * smooth * fade
    tick_len = int(0.09 * SR)
    tt = np.arange(tick_len) / SR
    tick = 0.12 * np.sin(2 * np.pi * 1320 * tt) * np.exp(-tt * 55)
    for cue in cues:
        start = int(cue * SR)
        end = min(n, start + tick_len)
        if start < n:
            mix[start:end] += tick[: end - start]
    pcm = (np.clip(mix, -1, 1) * 32767).astype("<i2")
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


def render_video(page, duration: float, audio: Path, out: Path) -> None:
    frames = int(round(duration * FPS))
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "image2pipe", "-c:v", "mjpeg", "-framerate", str(FPS), "-i", "-",
        "-i", str(audio),
        "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-r", str(FPS),
        "-c:a", "aac", "-b:a", "128k", "-ar", str(SR), "-ac", "2",
        "-shortest", "-movflags", "+faststart", str(out),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for i in range(frames):
            proc.stdin.write(shot(page, i / FPS))
    finally:
        proc.stdin.close()
    if proc.wait() != 0:
        raise SystemExit(f"ffmpeg 실패: {out}")


def publish_record(card: dict, reel_id: str) -> dict:
    reel = card.get("reel") or {}
    keep = ("link", "source", "category", "published_at", "headline", "bullets", "photo")
    record = {"id": reel_id, "type": "reel", "card": card["id"]}
    record.update({k: card[k] for k in keep if k in card})
    record["caption"] = reel.get("caption") or card["caption"]
    record["reel"] = reel
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("cards", nargs="+", type=Path, help="cards/<날짜>/<id>.json (reel 필드 포함)")
    parser.add_argument("--image", type=Path, help="사진 파일 (카드 하나일 때만)")
    parser.add_argument("--frames", help="쉼표로 구분한 시각(초). 영상 대신 정지 화면을 <id>-reel.t<초>.jpg로 찍는다")
    args = parser.parse_args()
    if args.image and len(args.cards) > 1:
        parser.error("--image는 카드 하나에만 쓸 수 있다")

    status = 0
    with sync_playwright() as pw:
        launch = {"executable_path": FALLBACK_CHROMIUM} if Path(FALLBACK_CHROMIUM).exists() and not os.environ.get("PW_DEFAULT") else {}
        browser = pw.chromium.launch(**launch)
        for card_path in args.cards:
            card = load_json(card_path, {})
            reel_id = f"{card_path.stem}-reel"
            base = card_path.with_name(reel_id)
            page = open_page(browser, reel_fields(card, card_path, args.image))
            problems = page.evaluate(OVERFLOW_SCRIPT)
            if problems:
                print(f"{card_path}: text overflow ({', '.join(problems)})", file=sys.stderr)
                status = 2
                page.close()
                continue
            duration = page.evaluate("window.duration()")
            if args.frames:
                for t in (float(x) for x in args.frames.split(",")):
                    path = base.with_name(f"{reel_id}.t{t:g}.jpg")
                    path.write_bytes(shot(page, t))
                    print(path)
                page.close()
                continue
            base.with_suffix(".jpg").write_bytes(shot(page, 0))
            with tempfile.TemporaryDirectory() as tmp:
                audio = Path(tmp) / "audio.wav"
                synth_audio(duration, reveal_times(page), audio)
                render_video(page, duration, audio, base.with_suffix(".mp4"))
            write_json(base.with_suffix(".json"), publish_record(card, reel_id))
            page.close()
            size = base.with_suffix(".mp4").stat().st_size / 1e6
            print(f"{base}.mp4  {duration:.1f}s  {size:.1f}MB")
        browser.close()
    return status


if __name__ == "__main__":
    sys.exit(main())
