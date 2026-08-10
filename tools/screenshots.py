"""用系统 Chrome 对 8 个场景自动截图，供 docs/运行效果说明.md 使用。
用法: .venv/Scripts/python tools/screenshots.py [--base http://127.0.0.1:8001] [--out docs/screenshots]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

CHROME = r"C:/Program Files/Google/Chrome/Application/chrome.exe"

# 场景 id -> 输出文件名（与 docs/运行效果说明.md 保持一致）
# 覆盖大赛要求：至少 4 场景 = 2 车主 + 2 Robotaxi（1-3/6-8 车主，4-5 Robotaxi）
SCENES = [
    ("driver_fatigue_highway", "scene1_fatigue.png"),
    ("family_trip", "scene2_child_safety.png"),
    ("low_battery_charging", "scene3_charging.png"),
    ("robotaxi_dest_change", "scene4_dest_change.png"),
    ("passenger_unwell", "scene5_passenger_unwell.png"),
    ("proactive_commute", "scene6_proactive_commute.png"),
    ("post_crash", "scene7_post_crash.png"),
    ("departure_care", "scene8_departure_care.png"),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8001")
    ap.add_argument("--out", default="docs/screenshots")
    args = ap.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, headless=True)
        page = browser.new_page(viewport={"width": 1680, "height": 1000})

        # 等场景按钮渲染出来
        page.goto(args.base, wait_until="networkidle")
        page.wait_for_selector(".scenario-btn", timeout=15000)

        for i, (scene_id, filename) in enumerate(SCENES, start=1):
            print(f"[{i}/{len(SCENES)}] 场景 {scene_id} -> {filename}")
            # 强制隐藏可能残留的确认卡片：全屏遮罩会拦截 reset/场景按钮点击
            page.evaluate(
                "document.getElementById('confirm-overlay').classList.add('hidden')"
            )
            # 先重置，清空上一场景残留的工具/计划/告警，避免等待条件被提前满足
            page.click("#reset-btn")
            page.wait_for_timeout(600)
            page.click(f'.scenario-btn[data-id="{scene_id}"]')

            # 等待: 工具面板渲染出结果，或确认卡片弹出（场景4）
            page.wait_for_function(
                """() => {
                    const tools = document.querySelectorAll('#tool-list .tool-item');
                    const confirm = document.getElementById('confirm-overlay');
                    return tools.length > 0 || (confirm && !confirm.classList.contains('hidden'));
                }""",
                timeout=60000,
            )
            # 等面板完全渲染
            page.wait_for_timeout(1200)
            page.screenshot(path=str(out_dir / filename))

        browser.close()
    print("完成。截图已写入", out_dir.resolve())
    return 0


if __name__ == "__main__":
    sys.exit(main())
