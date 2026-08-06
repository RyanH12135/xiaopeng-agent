"""第三轮调研前端检查：新场景（主动服务/事故/离车）+ 自动演示按钮 + 状态机图。"""
import asyncio
import sys

sys.path.insert(0, "tools")

from playwright.async_api import async_playwright

CHROME = r"C:/Program Files/Google/Chrome/Application/chrome.exe"


async def main():
    ok = True
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=CHROME)
        page = await browser.new_page(viewport={"width": 1440, "height": 900})
        page_errors = []
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        await page.goto("http://127.0.0.1:8001", wait_until="networkidle")

        # 1. 自动演示按钮存在
        btn = await page.locator("#auto-demo-btn").count()
        print(f"[1] 自动演示按钮 = {btn} (期望 1)")
        ok &= btn == 1

        # 2. 新场景按钮渲染
        for title in ["主动服务 · 雨天通勤", "碰撞事故处理", "离车后关怀"]:
            n = await page.locator(f"button.scenario-btn >> text={title}").count()
            print(f"[2] 场景按钮「{title}」 = {n}")
            ok &= n == 1

        # 3. 激活事故处理场景（规则路径快）→ 检查话术与流程
        await page.click("button.scenario-btn >> text=碰撞事故处理")
        await page.wait_for_selector("#planner-badge:not(.hidden)", timeout=25000)
        await page.wait_for_timeout(2500)
        chat = await page.locator("#chat-list").inner_text()
        ok &= "双闪" in chat
        print(f"[3] 事故场景话术含双闪引导: {'双闪' in chat}")
        # 紧急告警红色闪烁节点
        err = await page.locator("#flow .f-node.error").count()
        print(f"[3b] 流程条 error 节点 = {err}")

        # 4. 自动演示按钮点击（10 场景连跑，含 LLM 路径 + 确认流）
        await page.click("#auto-demo-btn")
        await page.wait_for_function(
            "document.querySelector('#auto-demo-btn').disabled === true", timeout=5000
        )
        await page.wait_for_function(
            "document.querySelector('#auto-demo-btn').disabled === false",
            timeout=300000,
        )
        chat2 = await page.locator("#chat-list").inner_text()
        ok &= "自动演示完成" in chat2
        print(f"[4] 自动演示完成: {'自动演示完成' in chat2}")

        await page.screenshot(path="E:/kaggle/xiaopeng-agent/tools/r3_final.png", full_page=True)
        await browser.close()

    print("\n页面 JS 错误:", page_errors if page_errors else "无")
    print("RESULT:", "PASS" if ok and not page_errors else "FAIL")
    sys.exit(0 if ok and not page_errors else 1)


asyncio.run(main())
