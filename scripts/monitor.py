from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse
from zoneinfo import ZoneInfo

import requests
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

SOURCE_URL = os.getenv("INFRON_FREE_MODELS_URL", "https://infron.ai/models?free=true")
FALLBACK_URL = "https://app.infron.ai/models?free=true"
TZ_NAME = os.getenv("REPORT_TIMEZONE", "Asia/Kolkata")
TELEGRAM_MAX = 3900
ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
SNAPSHOT = DATA_DIR / "free_models.json"
HISTORY = DATA_DIR / "history.json"
DEBUG_DIR = ROOT / "debug"

MODEL_PATH_RE = re.compile(r"^/models/([^/?#]+)/([^/?#]+?)/?$")
EXCLUDED_SUFFIXES = {"api-reference", "providers", "pricing", "playground"}


@dataclass(frozen=True)
class Model:
    id: str
    name: str
    url: str


def now_local() -> datetime:
    return datetime.now(ZoneInfo(TZ_NAME))


def load_json(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return default


def save_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def model_from_href(href: str, text: str, base: str) -> Model | None:
    absolute = urljoin(base, href)
    parsed = urlparse(absolute)
    match = MODEL_PATH_RE.match(parsed.path)
    if not match:
        return None
    publisher, slug = map(unquote, match.groups())
    if slug.lower() in EXCLUDED_SUFFIXES:
        return None
    model_id = f"{publisher}/{slug}"
    label = clean_text(text)
    # Remove navigation/card suffixes without changing the model's canonical id.
    label = re.sub(r"\s*[·|]\s*(API|Pricing|Providers).*?$", "", label, flags=re.I)
    if not label:
        label = model_id
    canonical = f"https://infron.ai/models/{publisher}/{slug}"
    return Model(id=model_id, name=label[:240], url=canonical)


def scrape_with_browser(url: str) -> list[Model]:
    DEBUG_DIR.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1200})
        page.set_default_timeout(30_000)
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)
            try:
                page.wait_for_load_state("networkidle", timeout=15_000)
            except PlaywrightTimeoutError:
                pass

            # Let infinite/lazy loading settle. Stop once scroll height is stable.
            stable = 0
            last_height = 0
            for _ in range(24):
                height = page.evaluate("document.body.scrollHeight")
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                page.wait_for_timeout(800)
                new_height = page.evaluate("document.body.scrollHeight")
                if new_height == last_height == height:
                    stable += 1
                    if stable >= 3:
                        break
                else:
                    stable = 0
                last_height = new_height

            # Collect model links. The free=true page is the authoritative filter.
            anchors = page.locator('a[href*="/models/"]').evaluate_all(
                "els => els.map(a => ({href: a.href, text: (a.innerText || a.textContent || '').trim()}))"
            )
            models: dict[str, Model] = {}
            for a in anchors:
                m = model_from_href(a.get("href", ""), a.get("text", ""), page.url)
                if m:
                    models[m.id] = m

            # Save debug evidence when the result looks suspicious.
            if not models:
                page.screenshot(path=str(DEBUG_DIR / "infron-empty.png"), full_page=True)
                (DEBUG_DIR / "infron-empty.html").write_text(page.content(), encoding="utf-8")
                raise RuntimeError("No model links found on Infron's free-model page; refusing to overwrite snapshot.")

            return sorted(models.values(), key=lambda x: x.id.lower())
        finally:
            browser.close()


def fetch_models() -> list[Model]:
    errors = []
    for url in dict.fromkeys([SOURCE_URL, FALLBACK_URL]):
        try:
            models = scrape_with_browser(url)
            if models:
                return models
        except Exception as exc:  # noqa: BLE001 - retain fallbacks and diagnostics
            errors.append(f"{url}: {exc}")
    raise RuntimeError("Failed to fetch Infron free models. " + " | ".join(errors))


def compare(previous: list[dict], current: list[Model]):
    old = {m["id"]: m for m in previous if isinstance(m, dict) and m.get("id")}
    new = {m.id: m for m in current}
    added = [new[mid] for mid in sorted(new.keys() - old.keys())]
    removed = [old[mid] for mid in sorted(old.keys() - new.keys())]
    changed = []
    for mid in sorted(new.keys() & old.keys()):
        before = old[mid]
        after = new[mid]
        if clean_text(before.get("name", "")) != after.name:
            changed.append({"id": mid, "before": before.get("name", mid), "after": after.name})
    return added, removed, changed


def history_events_since(history: dict, since_date: str):
    added, removed, renamed = {}, {}, {}
    for run in history.get("runs", []):
        if run.get("date", "") < since_date:
            continue
        for m in run.get("added", []):
            added[m["id"]] = m
        for m in run.get("removed", []):
            removed[m["id"]] = m
        for m in run.get("changed", []):
            renamed[m["id"]] = m
    return list(added.values()), list(removed.values()), list(renamed.values())


def fmt_models(items, prefix="•", limit=30):
    lines = []
    for item in items[:limit]:
        if isinstance(item, Model):
            name, mid = item.name, item.id
        else:
            name, mid = item.get("name") or item.get("before") or item.get("id"), item.get("id")
        lines.append(f"{prefix} {name}\n  `{mid}`")
    if len(items) > limit:
        lines.append(f"…and {len(items) - limit} more")
    return "\n".join(lines)


def daily_message(date_text: str, total: int, added, removed, changed):
    lines = [
        "🤖 *Infron Free Model Monitor*",
        f"📅 {date_text}",
        "",
        f"📊 Free models: *{total}*",
        f"🟢 Added: *{len(added)}*",
        f"🔴 Removed: *{len(removed)}*",
        f"🔄 Renamed/details changed: *{len(changed)}*",
    ]
    if added:
        lines += ["", "🟢 *NEW FREE MODELS*", fmt_models(added)]
    if removed:
        lines += ["", "🔴 *NO LONGER IN FREE LIST*", fmt_models(removed)]
    if changed:
        lines += ["", "🔄 *NAME CHANGES*"]
        for c in changed[:20]:
            lines.append(f"• {c['before']} → {c['after']}\n  `{c['id']}`")
    lines += ["", "🔗 https://infron.ai/models?free=true"]
    return "\n".join(lines)


def weekly_message(now: datetime, total: int, history: dict, today_added, today_removed, today_changed):
    # history does not yet contain today's run when this is called; merge today's events.
    since = (now.date() - timedelta(days=6)).isoformat()
    wa, wr, wc = history_events_since(history, since)
    for m in today_added:
        if m.id not in {x["id"] for x in wa}:
            wa.append(asdict(m))
    for m in today_removed:
        mid = m.get("id")
        if mid and mid not in {x["id"] for x in wr}:
            wr.append(m)
    for m in today_changed:
        if m["id"] not in {x["id"] for x in wc}:
            wc.append(m)

    return "\n".join([
        "📅 *Infron Weekly Free-Model Summary*",
        f"Week ending: {now.strftime('%d %B %Y')}",
        "",
        f"Current free models: *{total}*",
        f"🟢 Added this week: *{len(wa)}*",
        f"🔴 Removed this week: *{len(wr)}*",
        f"🔄 Renamed/changed: *{len(wc)}*",
        "",
        "🟢 *Added*\n" + (fmt_models(wa, limit=12) if wa else "None"),
        "",
        "🔴 *Removed*\n" + (fmt_models(wr, limit=12) if wr else "None"),
        "",
        "🔗 https://infron.ai/models?free=true",
    ])


def escape_md(text: str) -> str:
    # Markdown legacy mode only needs backslash for a few chars; IDs in code spans are safe.
    return text


def send_telegram(text: str, dry_run=False):
    if dry_run:
        print("\n--- TELEGRAM (dry run) ---\n" + text)
        return
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        raise RuntimeError("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are required to send Telegram messages.")

    chunks = []
    remaining = text
    while len(remaining) > TELEGRAM_MAX:
        cut = remaining.rfind("\n", 0, TELEGRAM_MAX)
        if cut < TELEGRAM_MAX // 2:
            cut = TELEGRAM_MAX
        chunks.append(remaining[:cut])
        remaining = remaining[cut:].lstrip("\n")
    chunks.append(remaining)

    endpoint = f"https://api.telegram.org/bot{token}/sendMessage"
    for chunk in chunks:
        resp = requests.post(endpoint, json={
            "chat_id": chat_id,
            "text": escape_md(chunk),
            "parse_mode": "Markdown",
            "disable_web_page_preview": True,
        }, timeout=30)
        if not resp.ok:
            raise RuntimeError(f"Telegram send failed: HTTP {resp.status_code}: {resp.text[:500]}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Monitor Infron free models and notify Telegram on changes.")
    parser.add_argument("--dry-run", action="store_true", help="Print messages instead of sending Telegram.")
    parser.add_argument("--force-notify", action="store_true", help="Send/print a daily report even when unchanged.")
    parser.add_argument("--weekly", choices=["auto", "yes", "no"], default="auto")
    args = parser.parse_args()

    now = now_local()
    current = fetch_models()
    previous_snapshot = load_json(SNAPSHOT, {"models": []})
    history = load_json(HISTORY, {"runs": []})
    previous_models = previous_snapshot.get("models", [])
    first_run = not previous_snapshot.get("checked_at") or not previous_models

    added, removed, changed = compare(previous_models, current)
    date_text = now.strftime("%d %B %Y")
    has_changes = bool(added or removed or changed)

    weekly_enabled = os.getenv("ENABLE_WEEKLY_SUMMARY", "true").strip().lower() not in {"0", "false", "no", "off"}
    is_sunday = now.weekday() == 6
    should_weekly = (args.weekly == "yes") or (args.weekly == "auto" and weekly_enabled and is_sunday)

    # Initial run establishes the baseline instead of declaring every model newly added.
    if first_run:
        print(f"Initial baseline created with {len(current)} free models. No change alert sent.")
        if args.force_notify:
            send_telegram(
                f"🤖 *Infron Free Model Monitor*\n📅 {date_text}\n\n✅ Baseline created.\nFree models: *{len(current)}*\n\n🔗 https://infron.ai/models?free=true",
                args.dry_run,
            )
    elif has_changes or args.force_notify:
        send_telegram(daily_message(date_text, len(current), added, removed, changed), args.dry_run)
    else:
        print(f"No changes detected. Current free models: {len(current)}. Telegram skipped.")

    if should_weekly and not first_run:
        send_telegram(weekly_message(now, len(current), history, added, removed, changed), args.dry_run)

    snapshot = {
        "checked_at": now.isoformat(),
        "source": SOURCE_URL,
        "count": len(current),
        "models": [asdict(m) for m in current],
    }
    save_json(SNAPSHOT, snapshot)

    run = {
        "date": now.date().isoformat(),
        "checked_at": now.isoformat(),
        "count": len(current),
        "added": [] if first_run else [asdict(m) for m in added],
        "removed": [] if first_run else removed,
        "changed": [] if first_run else changed,
    }
    runs = history.setdefault("runs", [])
    # One canonical run per local date; a manual rerun replaces that day's entry.
    runs[:] = [r for r in runs if r.get("date") != run["date"]]
    runs.append(run)
    runs.sort(key=lambda x: x.get("date", ""))
    # Keep one year of lightweight run history.
    history["runs"] = runs[-370:]
    save_json(HISTORY, history)

    print(json.dumps({
        "date": run["date"],
        "total": len(current),
        "added": len(added) if not first_run else 0,
        "removed": len(removed) if not first_run else 0,
        "changed": len(changed) if not first_run else 0,
        "weekly_sent": bool(should_weekly and not first_run),
        "telegram_change_alert": bool((has_changes or args.force_notify) and not first_run),
    }, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: {exc}", file=sys.stderr)
        raise
