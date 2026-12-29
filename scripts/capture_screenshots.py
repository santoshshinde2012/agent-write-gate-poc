"""Capture 2x HiDPI screenshots of the live Streamlit Review Console."""

from __future__ import annotations

import time
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT_DIR = Path(__file__).resolve().parents[1] / "docs" / "images"
OUT_DIR.mkdir(parents=True, exist_ok=True)
UI_URL = "http://127.0.0.1:8501"

VIEWS = [
    ("overview", "01-experiment-scorecard-shadow-burn-in.png"),
    ("diff", "02-semantic-diff-blast-radius-gate.png"),
    ("drift", "03-concurrent-drift-and-idempotent-replay.png"),
    ("audit", "04-delta-lake-audit-explorer.png"),
]


def main() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path="/usr/bin/google-chrome",
            headless=True,
            args=["--no-sandbox", "--disable-gpu"],
        )
        context = browser.new_context(
            viewport={"width": 1500, "height": 1020},
            device_scale_factor=2,
        )
        page = context.new_page()

        for view_key, filename in VIEWS:
            url = f"{UI_URL}/?view={view_key}"
            page.goto(url, wait_until="networkidle", timeout=60000)
            # Wait for Streamlit metrics and dataframes to finish rendering
            page.wait_for_selector('[data-testid="stMetric"]', timeout=30000)
            time.sleep(2.0)
            # Hide Streamlit top deploy toolbar for clean screenshot
            page.add_style_tag(
                content="header[data-testid='stHeader'] { visibility: hidden; height: 0; } .block-container { padding-top: 1rem !important; }"
            )
            time.sleep(0.5)
            out_path = OUT_DIR / filename
            page.screenshot(path=str(out_path), full_page=True)
            print(f"Captured {out_path} ({out_path.stat().st_size} bytes)")

        browser.close()


if __name__ == "__main__":
    main()
