"""Test the offline HTML in a real headless browser; never contacts Azure.

Install Playwright and a Chromium browser. Use --browser chromium (default),
--browser msedge, or --browser chrome. Screenshots are optional local review files.
"""
import argparse,json,pathlib,re
from playwright.sync_api import sync_playwright,expect

CASE=pathlib.Path(__file__).resolve().parents[2]
parser=argparse.ArgumentParser();parser.add_argument('--browser',default='chromium',choices=['chromium','msedge','chrome']);parser.add_argument('--screenshots');args=parser.parse_args()
html=CASE/'interactive-timeline.html'
model=json.loads((CASE/'timeline'/'timeline-data.json').read_text(encoding='utf-8'))
checks=[]
def check(ok,label):
    assert ok,label
    checks.append(label)
screen=pathlib.Path(args.screenshots) if args.screenshots else None
if screen:screen.mkdir(parents=True,exist_ok=True)

with sync_playwright() as p:
    browser=p.chromium.launch(headless=True,**({'channel':args.browser} if args.browser!='chromium' else {}))
    page=browser.new_page(viewport={'width':1600,'height':1100},device_scale_factor=1)
    errors=[];remote=[]
    page.on('pageerror',lambda error:errors.append(str(error)))
    page.on('request',lambda request:remote.append(request.url) if request.url.startswith(('http:','https:')) else None)
    page.goto(html.as_uri());page.wait_for_load_state('networkidle')
    expect(page.locator('#go-clock')).to_have_text('T+130.190 s')
    check(page.locator('#go-line').count()==1,'GO line visible in default overview')
    check('GO' in page.locator('#detail-title').inner_text(),'GO evidence selected by default')
    embedded=page.locator('#migration-data').text_content();payload=json.loads(embedded)
    for run in model['runs']:
        source=[json.loads(x) for x in (CASE/run['source']).read_text(encoding='utf-8').splitlines()]
        check(payload['records'][run['version']]==source,run['version']+' embedded records exactly match source')
    check(sum(len(v) for v in payload['records'].values())==771,'All 771 original events embedded')
    check('10:36:32.493237' in page.locator('#detail-content').inner_text(),'GO UTC displayed exactly')
    if screen:page.screenshot(path=str(screen/'desktop-overview.png'),full_page=True)

    # Select a window using its keyboard-accessible button and inspect both sources.
    page.locator('#window-buttons [data-select-key="copy"]').click()
    expect(page.locator('#detail-title')).to_have_text('slot建立→初始複製核對完成')
    check('7.104 s' in page.locator('.duration').inner_text(),'Copy duration')
    check('T+0.302 s' in page.locator('#detail-content').inner_text(),'Copy start')
    check('T+7.406 s' in page.locator('#detail-content').inner_text(),'Copy end')
    check(page.locator('.raw pre').count()==2,'Both start and end JSON shown')
    check(page.locator('.raw a').first.get_attribute('href').endswith('#L2'),'Source line link')

    # Real chart interaction, not just the navigation buttons.
    page.locator('#chart [data-select-kind="interval"][data-select-key="long"]').click(position={'x':150,'y':14})
    check('120.177 s' in page.locator('.duration').inner_text(),'Click chart interval selects long transaction')
    page.locator('[data-view="cutover"]').click()
    check('切換階段' in page.locator('#view-status').inner_text(),'Cutover preset')
    check(page.locator('#go-line').count()==1,'GO remains visible in cutover view')
    check('11.000s' in page.locator('#pan-value').inner_text(),'Cutover view spans 11 seconds')
    if screen:page.screenshot(path=str(screen/'desktop-cutover.png'),full_page=True)

    page.locator('[data-run="v2"]').click()
    expect(page.locator('#go-clock')).to_have_text('T+125.001 s')
    check(page.locator('[data-view="cutover"]').get_attribute('aria-pressed')=='true','Switching run preserves cutover preset')
    check('10:58:55.422913' in page.locator('#detail-content').inner_text(),'Second run GO UTC')
    check('L627' in page.locator('#detail-content').inner_text() or 'route_switched' in page.locator('#detail-content').inner_text(),'Second run raw GO selected')
    page.locator('#focus-go').click()
    check(page.locator('#pan-value').inner_text()=='8.000s','Focus GO gives 8-second view')
    check(page.locator('#go-line').count()==1,'Focused GO is visible')
    page.locator('#zoom-in').click()
    check(page.locator('#pan-value').inner_text()=='4.400s','Zoom in')
    page.locator('#zoom-out').click()
    check(page.locator('#pan-value').inner_text()=='7.920s','Zoom out')
    page.locator('#pan').fill('0');page.locator('#pan').dispatch_event('input')
    check(page.locator('#go-line').count()==0,'Pan can move away from GO')
    check('GO在目前視窗之外' in page.locator('#chart').text_content(),'Offscreen GO is explicitly indicated')
    check(page.locator('#go-clock').inner_text()=='T+125.001 s','GO header remains visible while panning')
    page.locator('#focus-go').click();page.locator('#reset-view').click()
    check(page.locator('#pan').is_disabled(),'Full overview disables unnecessary panning')

    # Single-point evidence must never invent a duration.
    page.locator('#chart [data-select-kind="milestone"][data-select-key="go"]').focus()
    page.keyboard.press('Enter')
    check('不適用（單點確認）' in page.locator('.duration').inner_text(),'Keyboard-select GO; point has no duration')
    page.locator('#search').fill('900001')
    check(page.locator('.record-row').count()>0,'Search source JSON')
    page.locator('.record-row').first.click()
    check('900001' in page.locator('.raw pre').inner_text(),'Select an original record')
    page.locator('#search').fill('not-a-real-event-abcdef')
    check(page.locator('.empty').count()==1,'Empty search result')
    page.locator('#search').fill('')
    first=page.locator('.record-row').first.inner_text();page.locator('#next').click()
    check(page.locator('.record-row').first.inner_text()!=first,'Event pagination next')
    page.locator('#previous').click()
    check(page.locator('.record-row').first.inner_text()==first,'Event pagination previous')
    page.locator('[data-view="cutover"]').click();page.locator('#within').check()
    check('共 637 筆' not in page.locator('#record-status').inner_text(),'Window filter limits records')
    displayed=page.locator('.record-row').all_inner_texts()
    check(all(float(re.search(r'T\+(\d+\.\d+)',text).group(1))>=123 for text in displayed),'Window filter returns cutover events')
    page.locator('#within').uncheck()
    page.locator('[data-run="v1"]').click()
    check('共 134 筆' in page.locator('#record-status').inner_text(),'Switch run updates full event set')

    # Mobile containment and navigation.
    page.set_viewport_size({'width':390,'height':844})
    page.locator('#reset-view').click()
    check(page.evaluate('document.documentElement.scrollWidth <= innerWidth'),'No mobile document overflow')
    check(page.locator('#chart-scroll').evaluate('(e)=>e.scrollWidth>e.clientWidth'),'Dense chart scrolls within its own container')
    page.locator('#focus-go').click()
    go_within=page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => {const c=document.getElementById('chart-scroll').getBoundingClientRect(),g=document.getElementById('go-line').getBoundingClientRect();resolve(g.left>=c.left&&g.right<=c.right)}))")
    check(go_within,'Mobile focus scrolls to the visible GO line')
    page.locator('#reset-view').click()
    page.locator('#window-buttons [data-select-key="barrier"]').click()
    check('barrier' in page.locator('#detail-title').inner_text(),'Mobile selection reaches evidence panel')
    check(page.locator('#detail-title').evaluate('(e)=>e.getBoundingClientRect().top<200'),'Mobile selection scrolls to evidence')
    page.get_by_role('link',name='返回時間圖 ↑').click()
    check(page.locator('#timeline-title').evaluate('(e)=>e.getBoundingClientRect().top<200'),'Return to chart link')
    if screen:page.screenshot(path=str(screen/'mobile-overview.png'),full_page=True)
    check(not errors,'No browser JavaScript errors: '+str(errors))
    check(not remote,'Works offline without remote requests')
    browser.close()

result={'status':'PASS','browser':args.browser,'checks_passed':len(checks),'checks':checks,'raw_events':771,'offline':True}
(CASE/'timeline'/'interactive-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(result,ensure_ascii=True))
