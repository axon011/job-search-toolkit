"""Read a Telegram job-alert channel (optional `telegram` extra) -> a feed file triage reads.

Needs your own Telegram API credentials (https://my.telegram.org -> API development tools) in `.env`
as TELEGRAM_API_ID and TELEGRAM_API_HASH, and the channel name in `[telegram] channel`. The first run
asks for your phone number and a login code in the terminal; Telethon then keeps a session file
(gitignored). Only channels you are a member of can be read.

Feed line format (one posting per line), read by `jobkit triage` and `jobkit audit`:

    [2026-01-05 09:12] GOOD https://www.linkedin.com/jobs/view/123 | AI Engineer (m/w/d)

The tag is GOOD or SKIP from the shared title filter; SKIP lines stay in the file so the audit can
account for them.
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..companies import in_list
from ..filters import TitleFilter
from ..urls import URL_RE, jobid
from .common import ScanContext, SourceInfo

INFO = SourceInfo("telegram", "one Telegram job-alert channel you are a member of", needs="Telegram login",
                  extra="telegram", terms_note="read only channels you joined, with your own API id")

ALERT_HEADER = re.compile(r"^\W*(?:new\s+)?job\s+alert\W*$", re.I)


def extract_urls(text: str, button_urls=()) -> list[str]:
    urls = [u.rstrip('.,;:!?)>"\' ') for u in URL_RE.findall(text or "")] + list(button_urls)
    out, seen = [], set()
    for u in urls:
        if u and jobid(u) not in seen:
            seen.add(jobid(u))
            out.append(u)
    return out


def title_of(text: str) -> str:
    """The posting title: the first non-empty line that is not an alert header or a URL."""
    for line in (text or "").splitlines():
        s = line.strip().strip("*_ ")
        if not s or ALERT_HEADER.match(s) or URL_RE.search(s):
            continue
        return re.sub(r"\s+", " ", s)[:150]
    return ""


def company_of(text: str) -> str:
    m = re.search(r"^\W*(?:company|unternehmen|employer)\s*[:\-]\s*(.+)$", text or "", re.I | re.M)
    return m.group(1).strip()[:80] if m else ""


def message_lines(when: datetime, text: str, settings, button_urls=()) -> list[str]:
    """Feed lines for one channel message. Pure: tests drive it with sample message text."""
    title = title_of(text)
    company = company_of(text)
    if company and in_list(company, settings.lists["ghost_employers"]):
        return []
    v = TitleFilter.from_settings(settings).check(title)
    tag = "SKIP" if v.drop else "GOOD"
    stamp = when.strftime("%Y-%m-%d %H:%M")
    return [f"[{stamp}] {tag} {u} | {title}" for u in extract_urls(text, button_urls)]


def message_rows(when: datetime, text: str, button_urls=()) -> list[dict]:
    """Shared-shape rows for one channel message (the scan filters them like any other source)."""
    title, company = title_of(text), company_of(text)
    return [{"url": u, "title": title, "company": company, "location": "", "description": "",
             "refnr": "", "posted": when.date().isoformat(), "term": "telegram", "source": "telegram"}
            for u in extract_urls(text, button_urls)]


async def _messages(settings, since_hours: float, limit: int):
    """[(date, text, button urls)] from the configured channel, newest first, inside the window."""
    from telethon import TelegramClient
    api_id, api_hash = os.environ.get("TELEGRAM_API_ID"), os.environ.get("TELEGRAM_API_HASH")
    if not (api_id and api_hash):
        raise RuntimeError("set TELEGRAM_API_ID and TELEGRAM_API_HASH in .env")
    channel = settings.telegram["channel"]
    if not channel:
        raise RuntimeError("set [telegram] channel in config/settings.toml")
    session = str(settings.data_dir / settings.telegram["session_file"])
    cutoff = datetime.now(timezone.utc) - timedelta(hours=since_hours)
    out = []
    async with TelegramClient(session, int(api_id), api_hash) as client:
        async for msg in client.iter_messages(channel, limit=limit):
            if msg.date < cutoff:
                break
            buttons = [b.url for row in (msg.buttons or []) for b in row if getattr(b, "url", None)]
            out.append((msg.date, msg.text or msg.message or "", buttons))
    return out


def collect(ctx: ScanContext) -> list[dict]:
    import asyncio
    try:
        import telethon  # noqa: F401
    except ImportError:
        raise RuntimeError("telethon is not installed: pip install -e '.[telegram]'") from None
    msgs = asyncio.run(_messages(ctx.settings, ctx.since_days * 24, 300))
    return [r for when, text, buttons in msgs for r in message_rows(when, text, buttons)]


async def _read(settings, since_hours: int, limit: int):
    msgs = await _messages(settings, since_hours, limit)
    return [ln for when, text, buttons in msgs for ln in message_lines(when, text, settings, buttons)]


def run(settings, since_hours: int = 24, out=None, limit: int = 300, echo=print) -> int:
    try:
        import asyncio

        import telethon  # noqa: F401
    except ImportError:
        echo("telethon is not installed: pip install -e '.[telegram]'")
        return 1
    lines = asyncio.run(_read(settings, since_hours, limit))
    path = Path(out or settings.scans_dir / f"tg_{datetime.now().strftime('%Y%m%d_%H%M')}.txt")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    good = sum(" GOOD " in ln for ln in lines)
    echo(f"TELEGRAM {since_hours}h | {len(lines)} URLs ({good} GOOD) -> {path}")
    return 0
