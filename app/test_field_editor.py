"""Run with the isolated counter.py --verify server and Chrome."""
import tempfile
from io import BytesIO

from PIL import Image
from playwright.sync_api import sync_playwright
from demo import images
from test_vision import cv, np

url = 'http://127.0.0.1:17840/?test'


def scene():
    frame = np.full((1080, 1920, 3), 232, np.uint8)
    a = np.arange(8)*np.pi/4+np.pi/8
    for x, width in [(260, 240), (576, 144), (1100, 192)]:
        pts = np.c_[np.cos(a), np.sin(a)]*width/(2*np.cos(np.pi/8))
        cv.fillConvexPoly(frame, np.int32(pts+[x,530]), (129,190,219))
    return cv.imencode('.jpg', frame)[1].tobytes()


def point(page, u, v, move=False):
    box = page.locator('#stage').bounding_box()
    w,h = page.evaluate('[editing.width,editing.height]')
    scale = min(box['width']/w, box['height']/h)
    x = box['x']+box['width']/2+(u-.5)*w*scale
    y = box['y']+box['height']/2+(v-.5)*h*scale
    (page.mouse.move if move else page.mouse.click)(x, y)


def test():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d, sync_playwright() as p:
        def launch():
            context = p.chromium.launch_persistent_context(d,channel='chrome',headless=True,
                        viewport={'width':1280,'height':900})
            page = context.new_page()
            page.set_default_timeout(5000)
            page.goto(url)
            return context,page
        def photo(data):
            page.set_input_files('#file',dict(name='field.jpg',mimeType='image/jpeg',buffer=data))
            page.locator("canvas").wait_for(state='visible')
        context,page = launch()
        photo(images()[8])
        page.click('#actions .primary')
        page.get_by_text('Сохранить ряд',exact=True).wait_for()
        page.click('#actions .primary')
        page.reload()
        photo(scene())
        page.click('#chooseField')
        area = page.locator('#stage').bounding_box()
        panel = page.locator('#zoneEditor').bounding_box()
        assert panel['x']>=area['x']+area['width']
        page.mouse.click(area['x']+60,area['y']+5)
        assert page.evaluate('!editing.points.length')
        point(page,.9,.9)
        point(page,.899,.898)
        point(page,.899,.896)
        point(page,.898,.896)
        assert page.is_disabled('#saveField')
        page.click('#repeatField')
        for uv in ((.1,.1),(.9,.9),(.9,.1),(.1,.9)):point(page,*uv)
        assert page.is_disabled('#saveField')
        page.click('#repeatField')
        point(page,.9,.9)
        point(page,.3,.1,True)
        assert page.evaluate('zone()[0]===0 && editing.points.length===1 && anchor.children.length===2')
        page.keyboard.press('Escape')
        assert page.evaluate('!editing && zone()[0]===0')
        page.click('#settings')
        page.get_by_role('button',name='Отступы рабочей зоны').click()
        assert not page.is_visible('dialog')
        page.locator('#margins input[type=range]').first.fill('54')
        assert page.locator('#margins input[type=number]').first.input_value()=='54'
        page.click('#repeatField')
        for uv in ((.9,.9),(.12,.9),(.48,.1),(.9,.1)):point(page,*uv)
        assert page.evaluate('zone()[0]===0 && editing.points.length===4')
        page.click('#saveField')
        saved = page.evaluate('zone()')
        assert np.allclose(saved['points'],[[90,90],[12,90],[48,10],[90,10]],atol=.4),saved
        context.close()
        context,page = launch()
        photo(scene())
        assert page.evaluate('zone()')==saved
        page.click('#actions .primary')
        page.get_by_text('Заново',exact=True).wait_for()
        assert page.evaluate("sum(counts)===10 && result.coins.length===2 && result.coins.some(edgeCoin)")
        assert page.is_disabled('#chooseField')
        page.reload()
        page.set_viewport_size({'width':390,'height':844})
        image = Image.new('RGB',(1120,700),'white')
        exif = image.getexif()
        exif[274] = 6
        buf = BytesIO()
        image.save(buf,'JPEG',exif=exif)
        photo(buf.getvalue())
        page.click('#chooseField')
        assert page.evaluate('editing.width===700 && editing.height===1120')
        assert page.evaluate("""editor.getBoundingClientRect().top>=stage.getBoundingClientRect().bottom
                 && document.documentElement.scrollWidth<=innerWidth""")
        point(page,.05,.85)
        point(page,.05,.15)
        point(page,.35,.15)
        point(page,.35,.85)
        assert np.allclose(page.evaluate('editing.draft.points'),[[5,85],[5,15],[35,15],[35,85]],atol=1),page.evaluate('editing.draft')
        page.click('#cancelField')
        assert page.evaluate('zone()')==saved
        context.close()
        print('Chrome OK: letterbox, polygon, crossing, tiny, hover, cancel, slider, restart, EXIF, crop 10 + edge warning')


if __name__=='__main__':
    test()
