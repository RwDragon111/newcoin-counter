"""Сквозная проверка локальной кассы в Chromium на временной базе."""
import argparse
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import zipfile

import cv2
import numpy as np
from playwright.sync_api import expect, sync_playwright

from newcoin.io import save_image
from newcoin.ledger import Ledger
from tests.test_station import mixed_frame
from tests.test_vision import CORNERS, RADII, render


def check_station(url, folder, executable, screenshot, runs):
    empty, transform = render()
    save_image(folder / "field.png", empty)
    save_image(folder / "batch.png", mixed_frame())
    center = (450, 350)
    point = cv2.perspectiveTransform(np.float32([[center]]), transform)[0, 0]

    camera_file = folder / "camera.y4m"
    camera_frame = cv2.cvtColor(mixed_frame(), cv2.COLOR_BGR2YUV_I420).tobytes()
    with camera_file.open("wb") as stream:
        stream.write(b"YUV4MPEG2 W950 H750 F30:1 Ip A1:1 C420jpeg\n")
        for _ in range(3):
            stream.write(b"FRAME\n" + camera_frame)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=executable, headless=True,
            args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
                  "--use-file-for-fake-video-capture=" + str(camera_file)],
        )
        page = browser.new_page(viewport={"width": 1440, "height": 1000}, permissions=["camera"])
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.set_default_timeout(8000)
        page.goto(url)
        expect(page.locator("#connection")).to_have_text("Локальная касса")
        page.locator("#camera").click()
        expect(page.locator("#source")).to_have_text("Камера в эфире")
        page.locator("#calibrationTab").click()

        page.locator("#freeze").click()
        expect(page.locator("#source")).to_have_text("Снимок камеры")

        def upload(path):
            page.locator("#photo").set_input_files(path)
            expect(page.locator("#workspace")).to_have_js_property("inert", False)
            expect(page.locator("#still")).to_have_js_property("naturalWidth", 950)
            expect(page.locator("#source")).to_have_text("Загруженное фото")

        def point_at(x, y):
            box = page.locator("#still").bounding_box()
            page.locator("#still").click(position={"x": float(x) * box["width"] / 950,
                                                  "y": float(y) * box["height"] / 750})

        page.locator("#fieldMode").click()
        upload(folder / "field.png")
        for x, y in CORNERS:
            point_at(x, y)
        page.locator("#width").fill("300")
        page.locator("#height").fill("240")
        page.locator("#fieldSave").click()
        expect(page.locator("#message")).to_contain_text("Поле сохранено")
        for value, radius in RADII.items():
            for side in ("front", "back"):
                frame, _ = render([(center, radius, side == "front", 0)])
                path = folder / f"sample-{value}-{side}.png"
                save_image(path, frame)
                upload(path)
                page.locator("#denom").select_option(str(value))
                page.locator("#side").select_option(side)
                point_at(*point)
                with page.expect_response(lambda response: response.url.endswith("/api/sample")) as saved:
                    page.locator("#sampleSave").click()
                assert saved.value.ok, saved.value.text()
                expect(page.locator("#message")).to_contain_text("Образец сохранён")

        page.locator("#cashTab").click()
        upload(folder / "batch.png")
        page.locator("#analyze").click()
        expect(page.locator("#total")).to_have_text("38")
        expect(page.locator("#issues")).to_contain_text("Сверьте разметку")
        samples = page.evaluate("""async runs => {
            const timings = [];
            for (let i=0; i<runs+3; i++) {
                const t=performance.now();
                document.querySelector('#analyze').click();
                while(document.querySelector('#workspace').inert)
                    await new Promise(requestAnimationFrame);
                await document.querySelector('#still').decode();
                await new Promise(requestAnimationFrame);
                await new Promise(requestAnimationFrame);
                if(document.querySelector('#total').textContent !== '38') throw Error('Ошибочный итог');
                if(i>=3) timings.push(performance.now()-t);
            }
            return timings.sort((a,b)=>a-b);
        }""", runs)
        page.locator("#newHouse summary").click()
        page.locator("#houseCode").fill("H01")
        page.locator("#houseName").fill("Северный дом")
        page.locator("#houseSave").click()
        expect(page.locator("#house")).to_have_value("H01")
        page.locator("#receipt").fill("Я-001")
        page.locator("#operator").fill("Кассир")
        page.locator("#checked").check()
        if screenshot:
            page.screenshot(path=screenshot, full_page=True)
        page.locator("#confirm").click()
        expect(page.locator("#message")).to_contain_text("Записано")
        page.locator("#manual").click()
        page.locator("#count2").fill("3")
        page.locator("#receipt").fill("Я-002")
        page.locator("#direction").select_option("выдача")
        page.locator("#note").fill("Контрольный пересчёт")
        page.locator("#checked").check()
        page.locator("#confirm").click()
        expect(page.locator("#message")).to_contain_text("Записано")
        page.reload()
        page.locator("#journalTab").click()
        rows = page.locator("#journalRows tr")
        expect(rows).to_have_count(3)
        expect(rows.first).to_contain_text("Я-002")
        with page.expect_download() as download:
            page.locator("#export").click()
        with zipfile.ZipFile(download.value.path()) as archive:
            assert len(archive.namelist()) == 3
            assert "Я-002" in archive.read("operations.csv").decode("utf-8-sig")
        page.set_viewport_size({"width": 360, "height": 800})
        for button in ("cashTab", "calibrationTab", "journalTab"):
            page.locator("#" + button).click()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), button
        assert not errors, errors
        browser.close()
        print(json.dumps({"runs": runs, "p50_ms": samples[math.ceil(runs*.50)-1],
                          "p95_ms": samples[math.ceil(runs*.95)-1], "max_ms": samples[-1],
                          "verified": ["camera-preview", "calibration-10-samples", "photo", "auto-confirm",
                                       "manual-confirm", "historical-sqlite", "reload", "csv", "mobile"]}))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser")
    parser.add_argument("--screenshot")
    parser.add_argument("--runs", type=int, default=100)
    args = parser.parse_args()
    with TemporaryDirectory() as temp:
        folder = Path(temp)
        ledger = Ledger(folder / "journal.sqlite3")
        ledger.add_house("OLD", "Ранее созданный дом")
        ledger.confirm("OLD-1", 1, "OLD", "приход", [1, 0, 0, 0, 0], "Кассир", "вручную", "Проверка")
        env = {**os.environ, "NEWCOIN_SHEETS_ID": "", "NEWCOIN_GOOGLE_CREDENTIALS": ""}
        server = subprocess.Popen([sys.executable, "-m", "newcoin.web", "--data-dir", temp, "--port", "0",
                                   "--no-browser"], stdout=subprocess.PIPE, text=True, env=env)
        try:
            url = server.stdout.readline().strip()
            assert url.startswith("http://127.0.0.1:"), url
            check_station(url, folder, args.browser, args.screenshot, args.runs)
        finally:
            server.terminate()
            server.wait(timeout=10)


if __name__ == "__main__":
    main()
