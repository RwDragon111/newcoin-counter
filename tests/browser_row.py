"""End-to-end row calibration in Chromium, including a real server restart."""
import argparse
from contextlib import contextmanager
import hashlib
import math
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import cv2
from playwright.sync_api import expect, sync_playwright

from newcoin.io import save_image
from newcoin.ledger import Ledger
from tests.test_row import image, bad_rows


@contextmanager
def server(directory):
    env = {**os.environ, "NEWCOIN_SHEETS_ID": "", "NEWCOIN_GOOGLE_CREDENTIALS": ""}
    proc = subprocess.Popen([sys.executable, "-m", "newcoin.web", "--no-browser",
                             "--port", "0", "--data-dir", str(directory)], stdout=subprocess.PIPE,
                            text=True, env=env)
    try:
        url = proc.stdout.readline().strip()
        assert url.startswith("http://127.0.0.1:"), url
        yield url
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def run(executable, runs):
    with TemporaryDirectory() as temp, sync_playwright() as pw:
        work = Path(temp)
        profile = work / "calibration-row.npz"
        def digest():
            return hashlib.sha256(profile.read_bytes()).hexdigest()

        camera_file = work / "row.y4m"
        video_frame = cv2.cvtColor(image(), cv2.COLOR_BGR2YUV_I420).tobytes()
        with camera_file.open("wb") as stream:
            stream.write(b"YUV4MPEG2 W770 H460 F30:1 Ip A1:1 C420jpeg\n")
            for _ in range(4):
                stream.write(b"FRAME\n" + video_frame)
        browser = pw.chromium.launch(executable_path=executable, args=[
            "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
            "--use-file-for-fake-video-capture=" + str(camera_file),
        ])
        page = browser.new_page(permissions=["camera"], viewport={"width": 1280, "height": 880})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.set_default_timeout(8000)
        def upload(frame):
            path = work / "input.png"
            save_image(path, frame)
            page.locator("#photo").set_input_files(path)
            expect(page.locator("#workspace")).to_have_js_property("inert", False)
            expect(page.locator("#source")).to_have_text("Загруженное фото")

        def preview(frame, ok):
            upload(frame)
            with page.expect_response(lambda r: r.url.endswith("/api/row-preview")) as resp:
                page.locator("#rowPreview").click()
            assert resp.value.ok == ok, resp.value.text()[:250]
            if ok:
                assert resp.value.json()["annotation"].startswith("data:image/jpeg;base64,")
                expect(page.locator("#rowSave")).to_be_visible()
            else:
                expect(page.locator("#message")).not_to_be_empty()
                expect(page.locator("#rowSave")).to_be_hidden()

        with server(work) as url:
            page.goto(url)
            expect(page.locator("#rowControls")).to_be_visible()
            page.locator("#camera").click()
            expect(page.locator("#source")).to_have_text("Камера в эфире")
            page.locator("#rowPreview").click()
            expect(page.locator("#rowSave")).to_be_visible()
            assert not profile.exists()
            # Use the original PNG for a reproducible fixture geometry across browser builds.
            preview(image(), True)
            assert not profile.exists()
            page.locator("#rowSave").click()
            expect(page.locator("#message")).to_contain_text("Ряд сохранён")
            before = digest()
            for frame in bad_rows().values():
                preview(frame, False)
                assert digest() == before
            assert not Ledger(work/"journal.sqlite3").entries()

        with server(work) as url:
            page.goto(url)
            expect(page.locator("#profileStatus")).to_contain_text("откалибровано")
            positions = [(110,80),(440,110),(200,370),(630,330),(405,265)]
            upload(image(positions))
            page.locator("#analyze").click()
            expect(page.locator("#total")).to_have_text("38")
            upload(image(positions, backs=[2,4]))
            page.locator("#analyze").click()
            expect(page.locator("#issues")).to_contain_text("Эта сторона не проверена")
            expect(page.locator("#confirm")).to_be_disabled()
            page.locator("#calibrationTab").click()
            page.locator("#flipRow").check()
            preview(image(backs=range(5)), True)
            page.locator("#rowSave").click()
            expect(page.locator("#message")).to_contain_text("Ряд сохранён")
            assert digest() != before
            page.locator("#cashTab").click()
            upload(image(positions, backs=[2,4]))
            page.locator("#analyze").click()
            expect(page.locator("#total")).to_have_text("38")
            expect(page.locator("#issues")).to_contain_text("Сверьте разметку")
            times = page.evaluate("""async n => {
              const t=[];
              for(let i=0;i<n+3;i++){
                const start=performance.now();
                document.querySelector('#analyze').click();
                while(document.querySelector('#workspace').inert) await new Promise(requestAnimationFrame);
                await document.querySelector('#still').decode();
                await new Promise(requestAnimationFrame);
                await new Promise(requestAnimationFrame);
                if(document.querySelector('#total').textContent!=='38')throw Error('итог');
                if(i>=3)t.push(performance.now()-start);
              }
              return t.sort((a,b)=>a-b)
            }""", runs)
            page.locator("#manual").click()
            page.locator("#count1").fill("2")
            page.locator("#newHouse summary").click()
            page.locator("#houseCode").fill("H")
            page.locator("#houseName").fill("Учебный дом")
            page.locator("#houseSave").click()
            expect(page.locator("#house")).to_have_value("H")
            expect(page.locator("#workspace")).to_have_js_property("inert", False)
            page.locator("#operator").fill("Учебная касса")
            page.locator("#receipt").fill("T-1")
            page.locator("#note").fill("Контроль")
            page.locator("#checked").check()
            invalid = page.locator("#transaction :invalid").evaluate_all("els=>els.map(el=>[el.id,el.validationMessage])")
            assert not invalid, invalid
            page.locator("#confirm").click()
            expect(page.locator("#message")).to_contain_text("Записано")
            assert len(Ledger(work/"journal.sqlite3").entries()) == 1
        assert not errors, errors
        browser.close()
        print(f"Browser row flow OK. {runs} prepared images, "
              f"p50 {times[math.ceil(runs*.50)-1]:.1f}, p95 {times[math.ceil(runs*.95)-1]:.1f} ms")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser")
    parser.add_argument("--runs", type=int, default=100)
    args = parser.parse_args()
    run(args.browser, args.runs)
