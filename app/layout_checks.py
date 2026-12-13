"""Geometry assertions shared by the desktop and HTTPS camera tests."""


def check_layout(page):
    original = page.viewport_size
    for w, h in [(1440, 900), (1024, 768), (768, 1024), (390, 844),
                 (360, 740), (320, 568), (844, 390)]:
        page.set_viewport_size(dict(width=w, height=h))
        page.evaluate('scrollTo(0, 0)')
        page.evaluate('new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done(true))))')
        page.evaluate('document.fonts.ready')
        boxes = page.evaluate("""() => {
            const box = s => document.querySelector(s).getBoundingClientRect().toJSON();
            return ['#stage', '#actions .primary', '#register', '#chooseField', '#rowMode'].map(box)
        }""")
        camera, action, panel, field, coins = boxes
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), (w, boxes)
        assert 0 <= camera['top'] < camera['bottom'] <= h, (w, camera)
        assert 0 < action['height'] and action['bottom'] <= h, (w, action)
        assert page.locator('#actions .primary').count() == 1
        for control in field, coins:
            assert control['top'] >= camera['bottom'] and control['width'] > 0, (w, control)
            assert control['right'] <= camera['right'] + 1, (w, control)
        if w <= 1180:
            assert camera['bottom'] <= action['top'] <= camera['bottom'] + 16, (w, boxes)
            assert action['right'] <= camera['right'] + 1
        else:
            assert action['left'] >= panel['left']
        if w < 700:
            assert panel['top'] >= action['bottom']
        else:
            assert panel['left'] >= camera['right']
    page.set_viewport_size(original)
    page.evaluate('scrollTo(0, 0)')
