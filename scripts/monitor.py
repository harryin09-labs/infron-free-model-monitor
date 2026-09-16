from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse
from zoneinfo import ZoneInfo

import requests
from playwright.sync_api import (
    sync_playwright,
    TimeoutError as PlaywrightTimeoutError,
)


# ============================================================
# CONFIGURATION
# ============================================================

SOURCE_URL = os.getenv(
    "INFRON_FREE_MODELS_URL",
    "https://infron.ai/models?free=true",
)

FALLBACK_URL = "https://app.infron.ai/models?free=true"

TZ_NAME = os.getenv(
    "REPORT_TIMEZONE",
    "Asia/Kolkata",
)

TELEGRAM_MAX = 3900

GITHUB_REPO_NAME = "infron-free-model-monitor"

GITHUB_REPO_URL = (
    "https://github.com/"
    "harryin09-labs/"
    "infron-free-model-monitor"
)

FOOTER = (
    "\n\n"
    "━━━━━━━━━━━━━━━━━━━━\n"
    "Sent By:- Github-"
    f"[{GITHUB_REPO_NAME}]({GITHUB_REPO_URL})"
)

ROOT = Path(__file__).resolve().parents[1]

DATA_DIR = ROOT / "data"

SNAPSHOT = DATA_DIR / "free_models.json"

HISTORY = DATA_DIR / "history.json"

DEBUG_DIR = ROOT / "debug"


# ============================================================
# MODEL URL DETECTION
# ============================================================

MODEL_PATH_RE = re.compile(
    r"^/models/([^/?#]+)/([^/?#]+?)/?$"
)

EXCLUDED_SUFFIXES = {
    "api-reference",
    "providers",
    "pricing",
    "playground",
    "uptime",
}


# ============================================================
# DATA MODEL
# ============================================================

@dataclass(frozen=True)
class Model:
    id: str
    name: str
    url: str


# ============================================================
# GENERAL HELPERS
# ============================================================

def now_local() -> datetime:
    return datetime.now(
        ZoneInfo(TZ_NAME)
    )


def load_json(path: Path, default):
    if not path.exists():
        return default

    try:
        return json.loads(
            path.read_text(
                encoding="utf-8"
            )
        )

    except (
        json.JSONDecodeError,
        OSError,
    ):
        return default


def save_json(
    path: Path,
    payload,
) -> None:

    path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    path.write_text(
        json.dumps(
            payload,
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )


def clean_text(
    text: str,
) -> str:

    return re.sub(
        r"\s+",
        " ",
        text or "",
    ).strip()


# ============================================================
# MODEL EXTRACTION
# ============================================================

def model_from_href(
    href: str,
    text: str,
    base: str,
) -> Model | None:

    absolute = urljoin(
        base,
        href,
    )

    parsed = urlparse(
        absolute
    )

    match = MODEL_PATH_RE.match(
        parsed.path
    )

    if not match:
        return None

    publisher, slug = map(
        unquote,
        match.groups(),
    )

    if (
        slug.lower()
        in EXCLUDED_SUFFIXES
    ):
        return None

    model_id = (
        f"{publisher}/{slug}"
    )

    label = clean_text(
        text
    )

    # Remove common card/navigation
    # suffixes from visible text.
    label = re.sub(
        r"\s*[·|]\s*"
        r"(API|Pricing|Providers|"
        r"Playground|Uptime).*?$",
        "",
        label,
        flags=re.I,
    )

    if not label:
        label = model_id

    canonical = (
        "https://infron.ai/models/"
        f"{publisher}/{slug}"
    )

    return Model(
        id=model_id,
        name=label[:240],
        url=canonical,
    )


# ============================================================
# BROWSER SCRAPER
# ============================================================

def scrape_with_browser(
    url: str,
) -> list[Model]:

    DEBUG_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    with sync_playwright() as p:

        browser = p.chromium.launch(
            headless=True
        )

        page = browser.new_page(
            viewport={
                "width": 1440,
                "height": 1200,
            }
        )

        page.set_default_timeout(
            30_000
        )

        try:

            print(
                f"Opening Infron: {url}"
            )

            page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=60_000,
            )

            try:

                page.wait_for_load_state(
                    "networkidle",
                    timeout=15_000,
                )

            except PlaywrightTimeoutError:
                pass

            page.wait_for_timeout(
                3000
            )

            # ------------------------------------------------
            # Try clicking possible "Load more" buttons.
            # ------------------------------------------------

            for _ in range(20):

                clicked = False

                possible_buttons = [
                    "Load more",
                    "Show more",
                    "View more",
                    "Load More",
                    "Show More",
                ]

                for text in possible_buttons:

                    try:

                        button = page.get_by_text(
                            text,
                            exact=True,
                        )

                        if (
                            button.count() > 0
                            and
                            button.first.is_visible()
                        ):

                            button.first.click(
                                timeout=3000
                            )

                            page.wait_for_timeout(
                                1000
                            )

                            clicked = True

                    except Exception:
                        pass

                if not clicked:
                    break

            # ------------------------------------------------
            # Scroll main page repeatedly.
            # ------------------------------------------------

            previous_count = 0
            unchanged_rounds = 0

            for _ in range(40):

                page.evaluate(
                    """
                    window.scrollTo(
                        0,
                        document.body.scrollHeight
                    );
                    """
                )

                page.wait_for_timeout(
                    700
                )

                # Also scroll internal scrollable
                # containers.
                page.evaluate(
                    """
                    () => {
                        const elements =
                            Array.from(
                                document.querySelectorAll('*')
                            );

                        for (const el of elements) {

                            const style =
                                window.getComputedStyle(el);

                            const scrollable =
                                (
                                    style.overflowY === 'auto'
                                    ||
                                    style.overflowY === 'scroll'
                                )
                                &&
                                el.scrollHeight
                                >
                                el.clientHeight + 100;

                            if (scrollable) {
                                el.scrollTop =
                                    el.scrollHeight;
                            }
                        }
                    }
                    """
                )

                page.wait_for_timeout(
                    700
                )

                current_count = (
                    page.locator(
                        'a[href*="/models/"]'
                    ).count()
                )

                if (
                    current_count
                    == previous_count
                ):
                    unchanged_rounds += 1
                else:
                    unchanged_rounds = 0

                previous_count = (
                    current_count
                )

                if (
                    unchanged_rounds >= 5
                    and
                    current_count > 0
                ):
                    break

            # Return to top.
            page.evaluate(
                "window.scrollTo(0, 0)"
            )

            # ------------------------------------------------
            # Extract all model links.
            # ------------------------------------------------

            anchors = (
                page.locator(
                    'a[href*="/models/"]'
                )
                .evaluate_all(
                    """
                    els => els.map(a => ({
                        href: a.href,
                        text:
                            (
                                a.innerText
                                ||
                                a.textContent
                                ||
                                ''
                            ).trim()
                    }))
                    """
                )
            )

            models: dict[
                str,
                Model
            ] = {}

            for anchor in anchors:

                model = model_from_href(
                    anchor.get(
                        "href",
                        "",
                    ),
                    anchor.get(
                        "text",
                        "",
                    ),
                    page.url,
                )

                if model:
                    models[
                        model.id
                    ] = model

            print(
                "Model links discovered: "
                f"{len(models)}"
            )

            # ------------------------------------------------
            # Fail-safe.
            # ------------------------------------------------

            if not models:

                page.screenshot(
                    path=str(
                        DEBUG_DIR
                        / "infron-empty.png"
                    ),
                    full_page=True,
                )

                (
                    DEBUG_DIR
                    / "infron-empty.html"
                ).write_text(
                    page.content(),
                    encoding="utf-8",
                )

                raise RuntimeError(
                    "No free model links "
                    "were found. "
                    "Snapshot was NOT "
                    "overwritten."
                )

            return sorted(
                models.values(),
                key=lambda x:
                    x.id.lower(),
            )

        finally:

            browser.close()


# ============================================================
# FETCH MODELS WITH FALLBACK
# ============================================================

def fetch_models() -> list[Model]:

    errors = []

    urls = list(
        dict.fromkeys(
            [
                SOURCE_URL,
                FALLBACK_URL,
            ]
        )
    )

    for url in urls:

        try:

            models = (
                scrape_with_browser(
                    url
                )
            )

            if models:
                return models

        except Exception as exc:

            errors.append(
                f"{url}: {exc}"
            )

            print(
                f"WARNING: {url}: {exc}"
            )

    raise RuntimeError(
        "Failed to fetch Infron "
        "free models. "
        + " | ".join(errors)
    )


# ============================================================
# COMPARE PREVIOUS VS CURRENT
# ============================================================

def compare(
    previous: list[dict],
    current: list[Model],
):

    old = {
        m["id"]: m
        for m in previous
        if (
            isinstance(m, dict)
            and
            m.get("id")
        )
    }

    new = {
        m.id: m
        for m in current
    }

    added = [
        new[mid]
        for mid in sorted(
            new.keys()
            -
            old.keys()
        )
    ]

    removed = [
        old[mid]
        for mid in sorted(
            old.keys()
            -
            new.keys()
        )
    ]

    changed = []

    for mid in sorted(
        new.keys()
        &
        old.keys()
    ):

        before = old[mid]

        after = new[mid]

        old_name = clean_text(
            before.get(
                "name",
                "",
            )
        )

        if (
            old_name
            !=
            after.name
        ):

            changed.append(
                {
                    "id": mid,
                    "before":
                        before.get(
                            "name",
                            mid,
                        ),
                    "after":
                        after.name,
                }
            )

    return (
        added,
        removed,
        changed,
    )


# ============================================================
# WEEKLY HISTORY
# ============================================================

def history_events_since(
    history: dict,
    since_date: str,
):

    added = {}
    removed = {}
    renamed = {}

    for run in history.get(
        "runs",
        [],
    ):

        if (
            run.get(
                "date",
                "",
            )
            <
            since_date
        ):
            continue

        for model in run.get(
            "added",
            [],
        ):
            added[
                model["id"]
            ] = model

        for model in run.get(
            "removed",
            [],
        ):
            removed[
                model["id"]
            ] = model

        for model in run.get(
            "changed",
            [],
        ):
            renamed[
                model["id"]
            ] = model

    return (
        list(
            added.values()
        ),
        list(
            removed.values()
        ),
        list(
            renamed.values()
        ),
    )


# ============================================================
# TELEGRAM MESSAGE FORMAT
# ============================================================

def fmt_models(
    items,
    prefix="•",
    limit=30,
):

    lines = []

    for item in items[:limit]:

        if isinstance(
            item,
            Model,
        ):

            name = item.name
            mid = item.id

        else:

            name = (
                item.get("name")
                or
                item.get("before")
                or
                item.get("id")
            )

            mid = item.get(
                "id"
            )

        lines.append(
            f"{prefix} {name}\n"
            f"  `{mid}`"
        )

    if len(items) > limit:

        lines.append(
            "…and "
            f"{len(items) - limit} "
            "more"
        )

    return "\n".join(
        lines
    )


# ============================================================
# DAILY MESSAGE
# ============================================================

def daily_message(
    date_text: str,
    total: int,
    added,
    removed,
    changed,
):

    lines = [

        "🤖 *INFRON FREE MODEL MONITOR*",

        f"📅 {date_text}",

        "",

        "━━━━━━━━━━━━━━━━━━━━",

        "📊 *SUMMARY*",

        "━━━━━━━━━━━━━━━━━━━━",

        "",

        (
            "📦 Total Free Models "
            f"Available: *{total}*"
        ),

        f"🟢 New Added: *{len(added)}*",

        (
            "🔴 Removed / "
            f"No Longer Free: *{len(removed)}*"
        ),

        (
            "🔄 Renamed / "
            f"Changed: *{len(changed)}*"
        ),
    ]

    if added:

        lines += [

            "",

            "━━━━━━━━━━━━━━━━━━━━",

            "🟢 *NEW FREE MODELS*",

            "━━━━━━━━━━━━━━━━━━━━",

            "",

            fmt_models(
                added
            ),
        ]

    if removed:

        lines += [

            "",

            "━━━━━━━━━━━━━━━━━━━━",

            "🔴 *REMOVED / "
            "NO LONGER FREE*",

            "━━━━━━━━━━━━━━━━━━━━",

            "",

            fmt_models(
                removed
            ),
        ]

    if changed:

        lines += [

            "",

            "━━━━━━━━━━━━━━━━━━━━",

            "🔄 *MODEL CHANGES*",

            "━━━━━━━━━━━━━━━━━━━━",

            "",
        ]

        for change in changed[:20]:

            lines.append(

                "• "
                f"{change['before']}"
                " → "
                f"{change['after']}"
                "\n"
                f"  `{change['id']}`"
            )

    if (
        not added
        and
        not removed
        and
        not changed
    ):

        lines += [

            "",

            "✅ No model-list "
            "changes detected.",
        ]

    lines += [

        "",

        "━━━━━━━━━━━━━━━━━━━━",

        "🔗 "
        "[View Infron Free Models]"
        "(https://infron.ai/models?free=true)",
    ]

    return (
        "\n".join(lines)
        +
        FOOTER
    )


# ============================================================
# FIRST BASELINE MESSAGE
# ============================================================

def baseline_message(
    date_text: str,
    total: int,
):

    message = "\n".join(
        [

            "🤖 *INFRON FREE MODEL MONITOR*",

            f"📅 {date_text}",

            "",

            "✅ Initial baseline created.",

            "",

            (
                "📦 Total Free Models "
                f"Available: *{total}*"
            ),

            "",

            (
                "Future runs will "
                "report only changes."
            ),

            "",

            "🔗 "
            "[View Infron Free Models]"
            "(https://infron.ai/models?free=true)",
        ]
    )

    return (
        message
        +
        FOOTER
    )


# ============================================================
# WEEKLY MESSAGE
# ============================================================

def weekly_message(
    now: datetime,
    total: int,
    history: dict,
    today_added,
    today_removed,
    today_changed,
):

    since = (
        now.date()
        -
        timedelta(
            days=6
        )
    ).isoformat()

    (
        weekly_added,
        weekly_removed,
        weekly_changed,
    ) = history_events_since(
        history,
        since,
    )

    existing_added = {
        item["id"]
        for item
        in weekly_added
    }

    for model in today_added:

        if (
            model.id
            not in
            existing_added
        ):

            weekly_added.append(
                asdict(model)
            )

    existing_removed = {
        item["id"]
        for item
        in weekly_removed
    }

    for model in today_removed:

        mid = model.get(
            "id"
        )

        if (
            mid
            and
            mid not in
            existing_removed
        ):

            weekly_removed.append(
                model
            )

    existing_changed = {
        item["id"]
        for item
        in weekly_changed
    }

    for model in today_changed:

        if (
            model["id"]
            not in
            existing_changed
        ):

            weekly_changed.append(
                model
            )

    lines = [

        "📅 *INFRON WEEKLY "
        "FREE-MODEL SUMMARY*",

        "",

        (
            "Week ending: "
            f"{now.strftime('%d %B %Y')}"
        ),

        "",

        "━━━━━━━━━━━━━━━━━━━━",

        "📊 *WEEKLY SUMMARY*",

        "━━━━━━━━━━━━━━━━━━━━",

        "",

        (
            "📦 Total Free Models "
            f"Available: *{total}*"
        ),

        (
            "🟢 Added This Week: "
            f"*{len(weekly_added)}*"
        ),

        (
            "🔴 Removed This Week: "
            f"*{len(weekly_removed)}*"
        ),

        (
            "🔄 Changed This Week: "
            f"*{len(weekly_changed)}*"
        ),

        "",

        "━━━━━━━━━━━━━━━━━━━━",

        "🟢 *ADDED THIS WEEK*",

        "━━━━━━━━━━━━━━━━━━━━",

        "",

        (
            fmt_models(
                weekly_added,
                limit=15,
            )
            if weekly_added
            else
            "None"
        ),

        "",

        "━━━━━━━━━━━━━━━━━━━━",

        "🔴 *REMOVED THIS WEEK*",

        "━━━━━━━━━━━━━━━━━━━━",

        "",

        (
            fmt_models(
                weekly_removed,
                limit=15,
            )
            if weekly_removed
            else
            "None"
        ),

        "",

        "🔗 "
        "[View Infron Free Models]"
        "(https://infron.ai/models?free=true)",
    ]

    return (
        "\n".join(lines)
        +
        FOOTER
    )


# ============================================================
# TELEGRAM
# ============================================================

def send_telegram(
    text: str,
    dry_run=False,
):

    if dry_run:

        print(
            "\n"
            "--- TELEGRAM DRY RUN ---"
            "\n"
            +
            text
        )

        return

    token = os.getenv(
        "TELEGRAM_BOT_TOKEN",
        "",
    ).strip()

    chat_id = os.getenv(
        "TELEGRAM_CHAT_ID",
        "",
    ).strip()

    if (
        not token
        or
        not chat_id
    ):

        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN "
            "and TELEGRAM_CHAT_ID "
            "are required."
        )

    chunks = []

    remaining = text

    while (
        len(remaining)
        >
        TELEGRAM_MAX
    ):

        cut = remaining.rfind(
            "\n",
            0,
            TELEGRAM_MAX,
        )

        if (
            cut
            <
            TELEGRAM_MAX // 2
        ):

            cut = (
                TELEGRAM_MAX
            )

        chunks.append(
            remaining[:cut]
        )

        remaining = (
            remaining[cut:]
            .lstrip("\n")
        )

    chunks.append(
        remaining
    )

    endpoint = (
        "https://api.telegram.org/"
        f"bot{token}/sendMessage"
    )

    for chunk in chunks:

        response = requests.post(

            endpoint,

            json={
                "chat_id":
                    chat_id,

                "text":
                    chunk,

                "parse_mode":
                    "Markdown",

                "disable_web_page_preview":
                    True,
            },

            timeout=30,
        )

        if not response.ok:

            raise RuntimeError(
                "Telegram send failed: "
                f"HTTP "
                f"{response.status_code}: "
                f"{response.text[:500]}"
            )

    print(
        "Telegram message sent "
        "successfully."
    )


# ============================================================
# MAIN
# ============================================================

def main() -> int:

    parser = argparse.ArgumentParser(

        description=(
            "Monitor Infron free models "
            "and notify Telegram."
        )
    )

    parser.add_argument(

        "--dry-run",

        action="store_true",

        help=(
            "Print Telegram messages "
            "instead of sending them."
        ),
    )

    parser.add_argument(

        "--force-notify",

        action="store_true",

        help=(
            "Send daily report even "
            "when nothing changed."
        ),
    )

    parser.add_argument(

        "--weekly",

        choices=[
            "auto",
            "yes",
            "no",
        ],

        default="auto",
    )

    args = parser.parse_args()

    now = now_local()

    print(
        "Starting Infron "
        "Free Model Monitor..."
    )

    print(
        f"Time: {now.isoformat()}"
    )

    # --------------------------------------------------------
    # Get current models.
    # --------------------------------------------------------

    current = fetch_models()

    total_free_models = len(
        current
    )

    print(
        "Total free models "
        "discovered: "
        f"{total_free_models}"
    )

    # --------------------------------------------------------
    # Load old data.
    # --------------------------------------------------------

    previous_snapshot = load_json(

        SNAPSHOT,

        {
            "models": []
        },
    )

    history = load_json(

        HISTORY,

        {
            "runs": []
        },
    )

    previous_models = (
        previous_snapshot.get(
            "models",
            [],
        )
    )

    first_run = (

        not previous_snapshot.get(
            "checked_at"
        )

        or

        not previous_models
    )

    # --------------------------------------------------------
    # Compare.
    # --------------------------------------------------------

    (
        added,
        removed,
        changed,
    ) = compare(
        previous_models,
        current,
    )

    has_changes = bool(
        added
        or
        removed
        or
        changed
    )

    date_text = now.strftime(
        "%d %B %Y"
    )

    # --------------------------------------------------------
    # Weekly summary logic.
    # --------------------------------------------------------

    weekly_enabled = (

        os.getenv(
            "ENABLE_WEEKLY_SUMMARY",
            "true",
        )
        .strip()
        .lower()

        not in
        {
            "0",
            "false",
            "no",
            "off",
        }
    )

    is_sunday = (
        now.weekday() == 6
    )

    should_weekly = (

        args.weekly == "yes"

        or

        (
            args.weekly == "auto"
            and
            weekly_enabled
            and
            is_sunday
        )
    )

    telegram_change_alert = False

    weekly_sent = False

    # --------------------------------------------------------
    # Telegram daily notification.
    # --------------------------------------------------------

    if first_run:

        print(
            "Initial baseline created "
            f"with {total_free_models} "
            "free models."
        )

        if args.force_notify:

            send_telegram(

                baseline_message(
                    date_text,
                    total_free_models,
                ),

                args.dry_run,
            )

            telegram_change_alert = True

    elif (
        has_changes
        or
        args.force_notify
    ):

        send_telegram(

            daily_message(
                date_text,
                total_free_models,
                added,
                removed,
                changed,
            ),

            args.dry_run,
        )

        telegram_change_alert = True

    else:

        print(
            "No changes detected. "
            "Current free models: "
            f"{total_free_models}. "
            "Telegram skipped."
        )

    # --------------------------------------------------------
    # Sunday weekly summary.
    # --------------------------------------------------------

    if (
        should_weekly
        and
        not first_run
    ):

        send_telegram(

            weekly_message(
                now,
                total_free_models,
                history,
                added,
                removed,
                changed,
            ),

            args.dry_run,
        )

        weekly_sent = True

    # --------------------------------------------------------
    # Save current snapshot.
    # --------------------------------------------------------

    snapshot = {

        "checked_at":
            now.isoformat(),

        "source":
            SOURCE_URL,

        "count":
            total_free_models,

        "models": [
            asdict(model)
            for model
            in current
        ],
    }

    save_json(
        SNAPSHOT,
        snapshot,
    )

    # --------------------------------------------------------
    # Save daily history.
    # --------------------------------------------------------

    run = {

        "date":
            now.date().isoformat(),

        "checked_at":
            now.isoformat(),

        "count":
            total_free_models,

        "added":
            (
                []
                if first_run
                else
                [
                    asdict(model)
                    for model
                    in added
                ]
            ),

        "removed":
            (
                []
                if first_run
                else
                removed
            ),

        "changed":
            (
                []
                if first_run
                else
                changed
            ),
    }

    runs = history.setdefault(
        "runs",
        [],
    )

    # Keep only one canonical
    # entry for each date.
    runs[:] = [

        item

        for item in runs

        if item.get(
            "date"
        )
        !=
        run["date"]
    ]

    runs.append(
        run
    )

    runs.sort(

        key=lambda item:
            item.get(
                "date",
                "",
            )
    )

    # Keep up to 370 days.
    history["runs"] = (
        runs[-370:]
    )

    save_json(
        HISTORY,
        history,
    )

    # --------------------------------------------------------
    # GitHub Actions output.
    # --------------------------------------------------------

    result = {

        "date":
            run["date"],

        "total_free_models":
            total_free_models,

        "added":
            (
                0
                if first_run
                else
                len(added)
            ),

        "removed":
            (
                0
                if first_run
                else
                len(removed)
            ),

        "changed":
            (
                0
                if first_run
                else
                len(changed)
            ),

        "weekly_sent":
            weekly_sent,

        "telegram_change_alert":
            telegram_change_alert,
    }

    print(
        json.dumps(
            result,
            indent=2,
        )
    )

    return 0


# ============================================================
# ENTRY POINT
# ============================================================

if __name__ == "__main__":

    try:

        raise SystemExit(
            main()
        )

    except Exception as exc:

        print(
            f"ERROR: {exc}",
            file=sys.stderr,
        )

        raise
