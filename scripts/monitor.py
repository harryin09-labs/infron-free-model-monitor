from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests


# ============================================================
# CONFIG
# ============================================================

API_URL = "https://llm.onerouter.pro/v1/models"
MARKETPLACE_URL = "https://infron.ai/models?free=true"

TZ_NAME = os.getenv("REPORT_TIMEZONE", "Asia/Kolkata")

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
SNAPSHOT_FILE = DATA_DIR / "free_models.json"
HISTORY_FILE = DATA_DIR / "history.json"

GITHUB_REPO_NAME = "infron-free-model-monitor"
GITHUB_REPO_URL = (
    "https://github.com/harryin09-labs/"
    "infron-free-model-monitor"
)

TELEGRAM_MAX_LENGTH = 3900

FOOTER = (
    "\n\n"
    "━━━━━━━━━━━━━━━━━━━━\n"
    "Sent By:- Github-"
    f"[{GITHUB_REPO_NAME}]({GITHUB_REPO_URL})"
)


# ============================================================
# DATA MODEL
# ============================================================

@dataclass(frozen=True)
class Model:
    id: str
    name: str
    url: str


# ============================================================
# HELPERS
# ============================================================

def now_local() -> datetime:
    return datetime.now(ZoneInfo(TZ_NAME))


def load_json(path: Path, default):
    if not path.exists():
        return default

    try:
        return json.loads(
            path.read_text(encoding="utf-8")
        )
    except (json.JSONDecodeError, OSError):
        return default


def save_json(path: Path, data) -> None:
    path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    path.write_text(
        json.dumps(
            data,
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )


def clean_text(value) -> str:
    if value is None:
        return ""

    return str(value).strip()


def to_float(value):
    if value is None:
        return None

    try:
        if isinstance(value, str):
            value = value.replace("$", "").strip()

        return float(value)

    except (TypeError, ValueError):
        return None


# ============================================================
# FREE MODEL DETECTION
# ============================================================

def is_zero_price(value) -> bool:
    number = to_float(value)

    return (
        number is not None
        and number == 0
    )


def pricing_indicates_free(item: dict) -> bool:
    """
    Detect zero-cost models from common pricing fields.
    The API schema may vary between models/providers,
    so this checks several likely structures.
    """

    pricing = item.get("pricing")

    if isinstance(pricing, dict):

        possible_input_keys = (
            "prompt",
            "input",
            "input_price",
            "prompt_price",
        )

        possible_output_keys = (
            "completion",
            "output",
            "output_price",
            "completion_price",
        )

        input_values = [
            pricing.get(key)
            for key
            in possible_input_keys
            if key in pricing
        ]

        output_values = [
            pricing.get(key)
            for key
            in possible_output_keys
            if key in pricing
        ]

        if input_values and output_values:
            if (
                any(is_zero_price(v) for v in input_values)
                and
                any(is_zero_price(v) for v in output_values)
            ):
                return True

        # Some APIs expose one generic price.
        for key in (
            "price",
            "cost",
        ):
            if (
                key in pricing
                and
                is_zero_price(pricing.get(key))
            ):
                return True

    # Top-level pricing fields.
    direct_pairs = (
        ("input_price", "output_price"),
        ("prompt_price", "completion_price"),
        ("input", "output"),
        ("prompt", "completion"),
    )

    for input_key, output_key in direct_pairs:

        if (
            input_key in item
            and
            output_key in item
            and
            is_zero_price(item.get(input_key))
            and
            is_zero_price(item.get(output_key))
        ):
            return True

    return False


def model_is_free(item: dict) -> bool:
    model_id = clean_text(
        item.get("id")
    ).lower()

    model_name = clean_text(
        item.get("name")
        or item.get("display_name")
    ).lower()

    # Strongest rule.
    if model_id.endswith(":free"):
        return True

    # Some Infron free models currently do NOT have :free
    # in the model ID, so also inspect explicit metadata.
    for key in (
        "free",
        "is_free",
        "isFree",
    ):
        if item.get(key) is True:
            return True

    # Detect zero-cost pricing.
    if pricing_indicates_free(item):
        return True

    # Weak fallback.
    if (
        "(free)" in model_name
        or model_name.endswith(" free")
    ):
        return True

    return False


# ============================================================
# FETCH MODELS FROM OFFICIAL API
# ============================================================

def fetch_models() -> list[Model]:
    api_key = os.getenv(
        "INFRON_API_KEY",
        "",
    ).strip()

    if not api_key:
        raise RuntimeError(
            "INFRON_API_KEY is missing. "
            "Add it in GitHub Repository → "
            "Settings → Secrets and variables → Actions."
        )

    print("Fetching Infron model list...")

    response = requests.get(
        API_URL,
        headers={
            "Authorization": (
                f"Bearer {api_key}"
            ),
            "Accept": "application/json",
            "User-Agent": (
                "infron-free-model-monitor/1.0"
            ),
        },
        timeout=60,
    )

    if not response.ok:
        raise RuntimeError(
            "Infron models API failed: "
            f"HTTP {response.status_code} "
            f"{response.text[:500]}"
        )

    payload = response.json()

    rows = payload.get("data")

    if not isinstance(rows, list):
        raise RuntimeError(
            "Unexpected Infron API response. "
            "Expected a 'data' list."
        )

    print(
        f"Total models returned by API: "
        f"{len(rows)}"
    )

    free_models: dict[str, Model] = {}

    for item in rows:

        if not isinstance(item, dict):
            continue

        model_id = clean_text(
            item.get("id")
        )

        if not model_id:
            continue

        if not model_is_free(item):
            continue

        name = clean_text(
            item.get("name")
            or item.get("display_name")
            or model_id
        )

        if "/" in model_id:
            publisher, slug = (
                model_id.split("/", 1)
            )

            model_url = (
                "https://infron.ai/models/"
                f"{publisher}/{slug}"
            )

        else:
            model_url = MARKETPLACE_URL

        free_models[model_id] = Model(
            id=model_id,
            name=name,
            url=model_url,
        )

    if not free_models:
        raise RuntimeError(
            "The Infron API returned zero "
            "detectable free models. "
            "Snapshot was NOT overwritten."
        )

    print(
        "Total free models discovered: "
        f"{len(free_models)}"
    )

    return sorted(
        free_models.values(),
        key=lambda model:
            model.id.lower(),
    )


# ============================================================
# COMPARE MODELS
# ============================================================

def compare_models(
    previous: list[dict],
    current: list[Model],
):
    old = {
        item["id"]: item
        for item in previous
        if (
            isinstance(item, dict)
            and item.get("id")
        )
    }

    new = {
        item.id: item
        for item in current
    }

    added_ids = (
        new.keys() - old.keys()
    )

    removed_ids = (
        old.keys() - new.keys()
    )

    common_ids = (
        new.keys() & old.keys()
    )

    added = [
        new[mid]
        for mid in sorted(added_ids)
    ]

    removed = [
        old[mid]
        for mid in sorted(removed_ids)
    ]

    changed = []

    for mid in sorted(common_ids):

        old_name = clean_text(
            old[mid].get("name")
        )

        new_name = clean_text(
            new[mid].name
        )

        if old_name != new_name:
            changed.append(
                {
                    "id": mid,
                    "before": old_name,
                    "after": new_name,
                }
            )

    return (
        added,
        removed,
        changed,
    )


# ============================================================
# TELEGRAM FORMATTING
# ============================================================

def format_model_list(
    models,
    limit=25,
):
    lines = []

    for model in models[:limit]:

        if isinstance(model, Model):

            name = model.name
            model_id = model.id

        else:

            name = (
                model.get("name")
                or model.get("before")
                or model.get("id")
            )

            model_id = model.get("id")

        lines.append(
            f"• {name}\n"
            f"  `{model_id}`"
        )

    if len(models) > limit:

        lines.append(
            f"…and {len(models) - limit} more"
        )

    return "\n".join(lines)


def build_daily_message(
    now: datetime,
    total: int,
    added,
    removed,
    changed,
):
    lines = [
        "🤖 *INFRON FREE MODEL MONITOR*",
        f"📅 {now.strftime('%d %B %Y')}",
        "",
        "━━━━━━━━━━━━━━━━━━━━",
        "📊 *SUMMARY*",
        "━━━━━━━━━━━━━━━━━━━━",
        "",
        (
            "📦 Total Free Models "
            f"Available Now: *{total}*"
        ),
        f"🟢 New Added: *{len(added)}*",
        (
            "🔴 Removed / No Longer Free: "
            f"*{len(removed)}*"
        ),
        (
            "🔄 Renamed / Changed: "
            f"*{len(changed)}*"
        ),
    ]

    if added:

        lines.extend(
            [
                "",
                "━━━━━━━━━━━━━━━━━━━━",
                "🟢 *NEW FREE MODELS*",
                "━━━━━━━━━━━━━━━━━━━━",
                "",
                format_model_list(
                    added
                ),
            ]
        )

    if removed:

        lines.extend(
            [
                "",
                "━━━━━━━━━━━━━━━━━━━━",
                "🔴 *REMOVED / NO LONGER FREE*",
                "━━━━━━━━━━━━━━━━━━━━",
                "",
                format_model_list(
                    removed
                ),
            ]
        )

    if changed:

        lines.extend(
            [
                "",
                "━━━━━━━━━━━━━━━━━━━━",
                "🔄 *RENAMED / CHANGED*",
                "━━━━━━━━━━━━━━━━━━━━",
                "",
            ]
        )

        for item in changed[:25]:

            lines.append(
                f"• {item['before']}"
                f" → {item['after']}\n"
                f"  `{item['id']}`"
            )

    if (
        not added
        and not removed
        and not changed
    ):
        lines.extend(
            [
                "",
                "✅ No model-list changes detected.",
            ]
        )

    lines.extend(
        [
            "",
            "━━━━━━━━━━━━━━━━━━━━",
            (
                "🔗 [View Infron Free Models]"
                f"({MARKETPLACE_URL})"
            ),
        ]
    )

    return (
        "\n".join(lines)
        + FOOTER
    )


def build_baseline_message(
    now: datetime,
    total: int,
):
    return (
        "\n".join(
            [
                "🤖 *INFRON FREE MODEL MONITOR*",
                f"📅 {now.strftime('%d %B %Y')}",
                "",
                "✅ Baseline created successfully.",
                "",
                (
                    "📦 Total Free Models "
                    f"Available Now: *{total}*"
                ),
                "",
                (
                    "Future runs will report "
                    "new and removed free models."
                ),
                "",
                "━━━━━━━━━━━━━━━━━━━━",
                (
                    "🔗 [View Infron Free Models]"
                    f"({MARKETPLACE_URL})"
                ),
            ]
        )
        + FOOTER
    )


# ============================================================
# WEEKLY REPORT
# ============================================================

def collect_weekly_changes(
    history: dict,
    start_date: str,
):
    weekly_added = {}
    weekly_removed = {}
    weekly_changed = {}

    for run in history.get(
        "runs",
        [],
    ):

        if run.get("date", "") < start_date:
            continue

        for item in run.get(
            "added",
            [],
        ):
            weekly_added[
                item["id"]
            ] = item

        for item in run.get(
            "removed",
            [],
        ):
            weekly_removed[
                item["id"]
            ] = item

        for item in run.get(
            "changed",
            [],
        ):
            weekly_changed[
                item["id"]
            ] = item

    return (
        list(weekly_added.values()),
        list(weekly_removed.values()),
        list(weekly_changed.values()),
    )


def build_weekly_message(
    now: datetime,
    total: int,
    history: dict,
    today_added,
    today_removed,
    today_changed,
):
    start_date = (
        now.date()
        - timedelta(days=6)
    ).isoformat()

    (
        weekly_added,
        weekly_removed,
        weekly_changed,
    ) = collect_weekly_changes(
        history,
        start_date,
    )

    # Include today's changes.
    added_ids = {
        item["id"]
        for item in weekly_added
    }

    for model in today_added:
        if model.id not in added_ids:
            weekly_added.append(
                asdict(model)
            )

    removed_ids = {
        item["id"]
        for item in weekly_removed
    }

    for model in today_removed:
        model_id = model.get("id")

        if (
            model_id
            and model_id not in removed_ids
        ):
            weekly_removed.append(
                model
            )

    changed_ids = {
        item["id"]
        for item in weekly_changed
    }

    for item in today_changed:
        if (
            item["id"]
            not in changed_ids
        ):
            weekly_changed.append(
                item
            )

    net_change = (
        len(weekly_added)
        - len(weekly_removed)
    )

    lines = [
        "📅 *INFRON WEEKLY FREE-MODEL SUMMARY*",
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
            f"Available Now: *{total}*"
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
        (
            "📈 Net Change: "
            f"*{net_change:+d}*"
        ),
    ]

    if weekly_added:

        lines.extend(
            [
                "",
                "━━━━━━━━━━━━━━━━━━━━",
                "🟢 *ADDED THIS WEEK*",
                "━━━━━━━━━━━━━━━━━━━━",
                "",
                format_model_list(
                    weekly_added,
                    limit=20,
                ),
            ]
        )

    if weekly_removed:

        lines.extend(
            [
                "",
                "━━━━━━━━━━━━━━━━━━━━",
                "🔴 *REMOVED THIS WEEK*",
                "━━━━━━━━━━━━━━━━━━━━",
                "",
                format_model_list(
                    weekly_removed,
                    limit=20,
                ),
            ]
        )

    lines.extend(
        [
            "",
            "━━━━━━━━━━━━━━━━━━━━",
            (
                "🔗 [View Infron Free Models]"
                f"({MARKETPLACE_URL})"
            ),
        ]
    )

    return (
        "\n".join(lines)
        + FOOTER
    )


# ============================================================
# TELEGRAM SENDER
# ============================================================

def send_telegram(
    message: str,
    dry_run=False,
):
    if dry_run:

        print(
            "\n--- TELEGRAM DRY RUN ---\n"
        )

        print(message)

        return

    token = os.getenv(
        "TELEGRAM_BOT_TOKEN",
        "",
    ).strip()

    chat_id = os.getenv(
        "TELEGRAM_CHAT_ID",
        "",
    ).strip()

    if not token:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN is missing."
        )

    if not chat_id:
        raise RuntimeError(
            "TELEGRAM_CHAT_ID is missing."
        )

    endpoint = (
        "https://api.telegram.org/"
        f"bot{token}/sendMessage"
    )

    chunks = []

    remaining = message

    while (
        len(remaining)
        >
        TELEGRAM_MAX_LENGTH
    ):

        cut = remaining.rfind(
            "\n",
            0,
            TELEGRAM_MAX_LENGTH,
        )

        if cut < 1000:
            cut = TELEGRAM_MAX_LENGTH

        chunks.append(
            remaining[:cut]
        )

        remaining = (
            remaining[cut:]
            .lstrip()
        )

    chunks.append(remaining)

    for chunk in chunks:

        response = requests.post(
            endpoint,
            json={
                "chat_id": chat_id,
                "text": chunk,
                "parse_mode": "Markdown",
                "disable_web_page_preview": True,
            },
            timeout=30,
        )

        if not response.ok:
            raise RuntimeError(
                "Telegram send failed: "
                f"HTTP {response.status_code} "
                f"{response.text[:500]}"
            )

    print(
        "Telegram message sent successfully."
    )


# ============================================================
# MAIN
# ============================================================

def main() -> int:
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--force-notify",
        action="store_true",
        help=(
            "Send Telegram even when "
            "there are no changes."
        ),
    )

    parser.add_argument(
        "--dry-run",
        action="store_true",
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
        "Starting Infron Free Model Monitor"
    )

    print(
        f"Local time: {now.isoformat()}"
    )

    current_models = fetch_models()

    total_free_models = len(
        current_models
    )

    previous_snapshot = load_json(
        SNAPSHOT_FILE,
        {
            "models": [],
        },
    )

    previous_models = (
        previous_snapshot.get(
            "models",
            [],
        )
    )

    history = load_json(
        HISTORY_FILE,
        {
            "runs": [],
        },
    )

    first_run = not bool(
        previous_snapshot.get(
            "checked_at"
        )
    )

    (
        added,
        removed,
        changed,
    ) = compare_models(
        previous_models,
        current_models,
    )

    has_changes = bool(
        added
        or removed
        or changed
    )

    weekly_enabled = (
        os.getenv(
            "ENABLE_WEEKLY_SUMMARY",
            "true",
        )
        .strip()
        .lower()
        not in {
            "false",
            "0",
            "no",
            "off",
        }
    )

    is_sunday = (
        now.weekday() == 6
    )

    should_send_weekly = (
        args.weekly == "yes"
        or (
            args.weekly == "auto"
            and weekly_enabled
            and is_sunday
        )
    )

    telegram_change_alert = False
    weekly_sent = False

    # ========================================================
    # DAILY TELEGRAM
    # ========================================================

    if first_run:

        print(
            "Initial API baseline created."
        )

        if args.force_notify:

            send_telegram(
                build_baseline_message(
                    now,
                    total_free_models,
                ),
                dry_run=args.dry_run,
            )

            telegram_change_alert = True

    elif (
        has_changes
        or args.force_notify
    ):

        send_telegram(
            build_daily_message(
                now,
                total_free_models,
                added,
                removed,
                changed,
            ),
            dry_run=args.dry_run,
        )

        telegram_change_alert = True

    else:

        print(
            "No changes detected. "
            f"Current free models: "
            f"{total_free_models}. "
            "Telegram skipped."
        )

    # ========================================================
    # WEEKLY TELEGRAM
    # ========================================================

    if (
        should_send_weekly
        and not first_run
    ):

        send_telegram(
            build_weekly_message(
                now,
                total_free_models,
                history,
                added,
                removed,
                changed,
            ),
            dry_run=args.dry_run,
        )

        weekly_sent = True

    # ========================================================
    # SAVE SNAPSHOT
    # ========================================================

    snapshot_payload = {
        "checked_at": (
            now.isoformat()
        ),
        "source": API_URL,
        "count": total_free_models,
        "models": [
            asdict(model)
            for model
            in current_models
        ],
    }

    save_json(
        SNAPSHOT_FILE,
        snapshot_payload,
    )

    # ========================================================
    # SAVE HISTORY
    # ========================================================

    today_record = {
        "date": (
            now.date().isoformat()
        ),
        "checked_at": (
            now.isoformat()
        ),
        "count": (
            total_free_models
        ),
        "added": (
            []
            if first_run
            else [
                asdict(model)
                for model in added
            ]
        ),
        "removed": (
            []
            if first_run
            else removed
        ),
        "changed": (
            []
            if first_run
            else changed
        ),
    }

    runs = history.setdefault(
        "runs",
        [],
    )

    # One record per day.
    runs[:] = [
        run
        for run in runs
        if (
            run.get("date")
            != today_record["date"]
        )
    ]

    runs.append(
        today_record
    )

    runs.sort(
        key=lambda x:
            x.get("date", "")
    )

    history["runs"] = (
        runs[-370:]
    )

    save_json(
        HISTORY_FILE,
        history,
    )

    # ========================================================
    # ACTION LOG OUTPUT
    # ========================================================

    result = {
        "date": (
            today_record["date"]
        ),
        "total_free_models": (
            total_free_models
        ),
        "added": (
            0
            if first_run
            else len(added)
        ),
        "removed": (
            0
            if first_run
            else len(removed)
        ),
        "changed": (
            0
            if first_run
            else len(changed)
        ),
        "weekly_sent": (
            weekly_sent
        ),
        "telegram_change_alert": (
            telegram_change_alert
        ),
    }

    print(
        json.dumps(
            result,
            indent=2,
        )
    )

    return 0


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
