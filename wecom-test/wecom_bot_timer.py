#!/usr/bin/env python3
"""Minimal WeCom group webhook sender and worktime timer."""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, time as day_time, timedelta
from typing import Iterable
from zoneinfo import ZoneInfo


DEFAULT_WEBHOOK_URL = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key="

STOP = False


@dataclass(frozen=True)
class Worktime:
    weekdays: set[int]
    start: day_time
    end: day_time
    timezone: ZoneInfo


def parse_hhmm(value: str) -> day_time:
    try:
        hour_text, minute_text = value.split(":", 1)
        hour = int(hour_text)
        minute = int(minute_text)
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError
        return day_time(hour=hour, minute=minute)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid HH:MM time: {value}") from exc


def parse_weekdays(value: str) -> set[int]:
    result: set[int] = set()
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start_text, end_text = part.split("-", 1)
            start = int(start_text)
            end = int(end_text)
            if start > end:
                raise argparse.ArgumentTypeError(f"invalid weekday range: {part}")
            result.update(range(start, end + 1))
        else:
            result.add(int(part))

    if not result or any(day < 1 or day > 7 for day in result):
        raise argparse.ArgumentTypeError("weekdays must use 1-7, where 1=Mon and 7=Sun")
    return result


def build_payload(message: str, msgtype: str) -> dict:
    if msgtype == "markdown":
        return {"msgtype": "markdown", "markdown": {"content": message}}
    return {"msgtype": "text", "text": {"content": message}}


def resolve_webhook_url(args: argparse.Namespace) -> str:
    webhook_url = args.webhook_url or os.getenv("WECOM_WEBHOOK_URL")
    bot_key = args.bot_key or os.getenv("WECOM_BOT_KEY")

    if webhook_url:
        return webhook_url
    if bot_key:
        return f"{DEFAULT_WEBHOOK_URL}{bot_key}"
    return ""


def send_message(webhook_url: str, payload: dict, timeout_seconds: int, dry_run: bool) -> dict:
    if dry_run:
        print(json.dumps({"dry_run": True, "payload": payload}, ensure_ascii=False, indent=2))
        return {"errcode": 0, "errmsg": "dry_run"}

    if not webhook_url:
        raise RuntimeError("missing WECOM_WEBHOOK_URL or WECOM_BOT_KEY")

    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        webhook_url,
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
            text = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"WeCom HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"WeCom request failed: {exc.reason}") from exc

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"WeCom returned non-JSON response: {text}") from exc

    if data.get("errcode") != 0:
        raise RuntimeError(f"WeCom returned error: {data}")

    print(json.dumps(data, ensure_ascii=False))
    return data


def now_in_worktime(now: datetime, worktime: Worktime) -> bool:
    weekday = now.isoweekday()
    current = now.time().replace(tzinfo=None)
    return weekday in worktime.weekdays and worktime.start <= current < worktime.end


def next_work_start(now: datetime, worktime: Worktime) -> datetime:
    for offset in range(0, 14):
        candidate_date = now.date() + timedelta(days=offset)
        if candidate_date.isoweekday() not in worktime.weekdays:
            continue
        candidate = datetime.combine(candidate_date, worktime.start, tzinfo=worktime.timezone)
        if candidate > now:
            return candidate
    raise RuntimeError("could not find next work start within 14 days")


def handle_stop(_signum: int, _frame: object) -> None:
    global STOP
    STOP = True


def log(message: str) -> None:
    print(f"[{datetime.now().isoformat(timespec='seconds')}] {message}", flush=True)


def sleep_interruptible(seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while not STOP:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(remaining, 1.0))


def run_loop(args: argparse.Namespace, webhook_url: str, payload: dict) -> int:
    worktime = Worktime(
        weekdays=parse_weekdays(args.weekdays),
        start=parse_hhmm(args.work_start),
        end=parse_hhmm(args.work_end),
        timezone=ZoneInfo(args.timezone),
    )
    interval_seconds = args.interval_minutes * 60
    sent_count = 0

    log(
        "timer started: "
        f"weekdays={args.weekdays}, worktime={args.work_start}-{args.work_end}, "
        f"interval={args.interval_minutes}min, timezone={args.timezone}"
    )

    while not STOP:
        current = datetime.now(worktime.timezone)
        if not now_in_worktime(current, worktime):
            next_start = next_work_start(current, worktime)
            wait_seconds = max(1.0, (next_start - current).total_seconds())
            log(f"outside worktime; next window starts at {next_start.isoformat(timespec='minutes')}")
            sleep_interruptible(min(wait_seconds, 300))
            continue

        try:
            send_message(webhook_url, payload, args.timeout_seconds, args.dry_run)
            sent_count += 1
            log(f"send ok; sent_count={sent_count}")
        except Exception as exc:
            log(f"send failed: {exc}")
            if args.fail_fast:
                return 1

        if args.max_sends and sent_count >= args.max_sends:
            log("max sends reached; exiting")
            return 0

        sleep_interruptible(interval_seconds)

    log("stopped")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Send WeCom group webhook messages once or every N minutes during worktime."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--once", action="store_true", help="send immediately and exit")
    mode.add_argument("--loop", action="store_true", help="send every interval during worktime")

    parser.add_argument("--webhook-url", help="full WeCom webhook URL")
    parser.add_argument("--bot-key", help="key parameter from the WeCom webhook URL")
    parser.add_argument("--message", default="WeCom webhook timer test", help="message content")
    parser.add_argument("--msgtype", choices=("text", "markdown"), default="text")
    parser.add_argument("--dry-run", action="store_true", help="print payload without HTTP request")
    parser.add_argument("--timeout-seconds", type=int, default=10)
    parser.add_argument("--fail-fast", action="store_true", help="exit loop after first send error")

    parser.add_argument("--interval-minutes", type=int, default=30)
    parser.add_argument("--work-start", default="09:00", help="workday start, HH:MM")
    parser.add_argument("--work-end", default="18:00", help="workday end, HH:MM")
    parser.add_argument("--weekdays", default="1-5", help="1=Mon ... 7=Sun, e.g. 1-5 or 1,3,5")
    parser.add_argument("--timezone", default="Asia/Shanghai")
    parser.add_argument("--max-sends", type=int, default=0, help="loop test guard; 0 means unlimited")
    return parser


def validate_args(args: argparse.Namespace) -> None:
    if args.interval_minutes <= 0:
        raise ValueError("--interval-minutes must be positive")
    if args.timeout_seconds <= 0:
        raise ValueError("--timeout-seconds must be positive")
    if args.max_sends < 0:
        raise ValueError("--max-sends must be zero or positive")
    start = parse_hhmm(args.work_start)
    end = parse_hhmm(args.work_end)
    if start >= end:
        raise ValueError("--work-start must be earlier than --work-end")
    parse_weekdays(args.weekdays)
    ZoneInfo(args.timezone)


def main(argv: Iterable[str] | None = None) -> int:
    signal.signal(signal.SIGINT, handle_stop)
    signal.signal(signal.SIGTERM, handle_stop)

    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        validate_args(args)
        webhook_url = resolve_webhook_url(args)
        payload = build_payload(args.message, args.msgtype)

        if args.once:
            send_message(webhook_url, payload, args.timeout_seconds, args.dry_run)
            return 0
        return run_loop(args, webhook_url, payload)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
