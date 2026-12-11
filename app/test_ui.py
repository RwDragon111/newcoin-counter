import os
from playwright.sync_api import sync_playwright
from pathlib import Path
import sys
import statistics
import json
import time

url='http://127.0.0.1:'+os.getenv('COIN_TEST_PORT','17840')+'/?test'
with sync_playwright() as p:
 b=p.chromium.launch(channel='chrome',headless=True)
 context=b.new_context(viewport={'width':1366,'height':768}, accept_downloads=True)
 page=context.new_page()
 page.set_default_timeout(4000)
 page.on('pageerror', lambda e: print('ERROR',e))
 page.on('console', lambda m: print('Console',m.text[:250]) if m.type=='error' else None)
 def click(s):page.locator(s).click()
 def until(expr):
  for _ in range(120):
   if page.evaluate(expr):return
   page.wait_for_timeout(40)
  raise ValueError(expr)
 def wait(m):
  try:until('mode==="'+m+'" && !busy')
  except:
   print(page.locator('body').inner_text())
   raise
 def report(name):
  print(name, page.evaluate("({counts,mode,ms:result?.latency,message:document.querySelector('#message').textContent})"))

 page.goto(url)
 report('start')
 click('#demo')
 until("source==='demo'")
 click('.primary')
 wait('setup')
 report('setup')
 click('.primary')
 until("profile && mode==='idle'")
 click('.primary')
 wait('review')
 report('review')
 assert page.evaluate("counts.join(',')==='2,2,2,2,2' && needCheck")
 click('[aria-label="Добавить 20"]')
 click('[aria-label="Добавить 20"]')
 assert page.evaluate("sum(counts)===116")
 click('.primary')
 if page.locator('dialog').is_visible():click('dialog .primary')
 wait('done')
 click('#log')
 with page.expect_download() as download:click('dialog .primary')
 csv=Path(download.value.path()).read_text(encoding="utf-8-sig")
 assert ';116;' in csv
 print('CSV',csv)
 click('#close')
 page.reload()
 assert page.evaluate("read('profile:demo').sizes.length===5 && read('demo-log').length===1 && historyRows().length===0")
 print('Restart OK')
 page.set_viewport_size({'width':390,'height':840})
 report('mobile')
 b.close()
