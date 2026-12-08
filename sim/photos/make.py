"""Makes each photo of the world's set (sim/photos/index.md) from its drawing: <name>.svg rendered
in Chrome to <name>.jpg, 1200 by 900. Run once, and again only when a drawing changes:
.venv/bin/python -m sim.photos.make"""
import asyncio
from pathlib import Path

from playwright.async_api import async_playwright

from sim.people import CHROME

HERE = Path(__file__).parent


async def main():
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=CHROME, headless=True)
        page = await browser.new_page(viewport={"width": 1200, "height": 900})
        for svg in sorted(HERE.glob("*.svg")):
            await page.set_content(f'<body style="margin:0">{svg.read_text()}</body>')
            await page.screenshot(path=svg.with_suffix(".jpg"), type="jpeg", quality=85)
            print(svg.with_suffix(".jpg").name)
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
