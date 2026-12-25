"""Playwright smoke/benchmark for the real Settings slot, with only synthetic data.

Pass the directories containing the Desktop React chunks and rolldown runtime.
All navigation and requests are intercepted; no live DSH instance is used.
"""
import argparse
import json
import statistics
import subprocess
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path('src/merged/manager/client.js')
FAKE_ORIGIN = 'http://manager-fixture.invalid/'
HTML = '<!doctype html><html lang="en"><meta charset="utf-8"><div id="app"></div></html>'
LOADER = '''
window.modules = {};
window.__ModuleLoader__ = {load({id, chunk, factory}) {
  modules[chunk || id] = factory((name) => {
    if (name.startsWith('./client.')) return modules[name.slice(2)];
    if (name === 'react') return window.fixtureReact;
    if (name === 'react-dom') return modules['client.react-dom.js'];
    throw Error(`Not in fixture: ${name}`);
  });
}};
'''
HARNESS = '''
const React = modules['client.react.js'];
const { createRoot } = modules['client.react-dom-client.js'];
const { flushSync } = modules['client.react-dom.js'];
let renderedRows = 0;
window.fixtureReact = {...React, createElement(type, props, ...children) {
  if (typeof props?.className === 'string' && /^ssm-row(?: |$)/.test(props.className)) renderedRows++;
  return React.createElement(type, props, ...children);
}};
let Section;
let rows, snapshot, root, requestLog;
const listeners = new Set();
const subscribe = (listen) => (listeners.add(listen), () => listeners.delete(listen));
const workspaces = {items: [{path: '/fixture/0', title: 'Fixture workspace'}]};
// Same selected-value contract as rc.4 bindSnapshotSelector: cache by
// immutable snapshot and keep the old selected identity when equal.
function useSessions(selector, equal = Object.is) {
  const committed = React.useRef({});
  const getSelected = React.useMemo(() => {
    let lastSnapshot, value;
    return () => {
      if (lastSnapshot === snapshot) return value;
      const next = selector(snapshot);
      lastSnapshot = snapshot;
      value = equal(committed.current.value, next) ? committed.current.value : next;
      return value;
    };
  }, [selector, equal]);
  const value = React.useSyncExternalStore(subscribe, getSelected);
  React.useEffect(() => { committed.current.value = value; }, [value]);
  return value;
}
const useWorkspaces = (selector) => selector(workspaces);
function publish(patch = {}) {
  snapshot = {...snapshot, byId: {...snapshot.byId, ...patch}};
  for (const listen of listeners) listen();
}
const now = 1800000000000;
function fixture(n) {
  const roots = n === 1494 ? 398 : Math.max(1, Math.round(n * 0.266));
  return Array.from({length:n}, (_, i) => {
    const child = i - roots;
    const parent = child < 308 ? 0 : child < 532 ? 1 : child % roots;
    return {id:`session-${i}`, title:i === roots ? 'Zebra child' : `Fixture ${i}`,
      cwd:`/fixture/${i < roots ? (i % 7) : parent % 7}`, createdAt:now-i*86400000,
      origin:i < roots ? null : 'subagent', parentId:i < roots ? null : `session-${parent}`,
      archived:false, running:false, sizeBytes:4096+i};
  });
}
function register() {
  modules['dsh-session-manager'].apply({get: () => null, effect: () => {},
    slots: {inject(_slot, start) { start(); }, register(spec, component) {
      if (spec.name === 'settings.section') Section = component;
    }}});
  if (!Section) throw Error('Manager Settings slot did not register');
}
const methods = {'agent-tools': () => ({available:true,tools:[{id:'session-delete',tool:'delete',enabled:false}]}),
  'set-agent-tool': ({enabled}) => ({available:true,tools:[{id:'session-delete',tool:'delete',enabled}]}),
  'list': () => ({sessions:rows}),
  'details': () => ({sizeBytes:42, stats:{turns:3}, files:[]}),
  'session-file-path': () => ({path:'/fixture/a/session.v4.jsonl.zstd'}),
  'archive': changeArchive(true), 'unarchive':changeArchive(false),
  'delete': ({sessionId}) => { rows = rows.filter(row => row.id !== sessionId); return {}; }};
function changeArchive(archived) {
  return ({sessionId}) => { rows = rows.map(row => row.id === sessionId ? {...row,archived} : row); return {}; };
}
window.fetch = async (url, options) => {
  const match = /^\\/session-manager\\/api\\/([a-z-]+)$/.exec(url);
  if (!match || !Object.hasOwn(methods, match[1]) || options.method !== 'POST') throw Error('Unexpected request: ' + url);
  const payload = JSON.parse(options.body);
  requestLog.push([match[1], payload]);
  return new Response(JSON.stringify({ok:true,value:methods[match[1]](payload)}));
};
Object.defineProperty(navigator, 'clipboard', {value:{writeText: async (value) => { window.copied = value; }}});
function mount(input, byId = {}) {
  if (root) root.unmount();
  rows = typeof input === 'number' ? fixture(input) : input;
  snapshot = {byId}; requestLog = []; renderedRows = 0;
  root = createRoot(document.querySelector('#app'));
  flushSync(() => root.render(React.createElement(Section, {useSessions,useWorkspaces})));
}
const all = (q, el=document) => Array.from(el.querySelectorAll(q));
const one = (q, el=document) => el.querySelector(q);
const rendered = () => all('.ssm-row');
const field = () => one('.ssm-search');
function input(value) {
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(field(), value);
  field().dispatchEvent(new Event('input', {bubbles:true}));
}
function until(predicate) {
  if (predicate()) return Promise.resolve();
  return new Promise((resolve,reject) => {
    const observer = new MutationObserver(() => {
      if (predicate()) { clearTimeout(timer); observer.disconnect(); resolve(); }
    });
    const timer = setTimeout(() => { observer.disconnect(); reject(Error('fixture did not reach expected DOM')); }, 3000);
    observer.observe(document.body, {subtree:true,childList:true,attributes:true,characterData:true});
  });
}
function readMeasure(start) {
  // Include synchronous style/layout, but not the wait for a display frame.
  void document.querySelector('#app').offsetHeight;
  return [+(performance.now()-start).toFixed(2), renderedRows];
}
function step(action) {
  renderedRows = 0;
  const start = performance.now();
  flushSync(action);
  return readMeasure(start);
}
async function bench(n) {
  if (root) { root.unmount(); root = undefined; }
  let start = performance.now();
  mount(n);
  await until(() => n ? one('.ssm-row') : one('.ssm-empty'));
  const result = {mount:readMeasure(start), rows:rendered().length, elements:all('.ssm-root *').length,
    mountRequests:requestLog.map(([method])=>method)};
  if (!n) return result;
  result.check = step(() => one('.ssm-row .ssm-check input').click());
  result.all = step(() => one('label.ssm-selectAll input').click());
  result.notice = step(() => publish({unused:{id:'unused',updatedAt:now}}));
  const tree = one('.ssm-treeBtn');
  result.tree = step(() => tree.click());
  step(() => tree.click());
  renderedRows = 0;
  start = performance.now();
  flushSync(() => input('z'));
  await until(() => rendered().length > 0 && rendered().length < 5 && rendered().some(row => row.textContent.includes('Zebra child')));
  result.search = readMeasure(start);
  return result;
}
'''


def page_for(browser, args, source):
    page = browser.new_page(viewport={'width': 1280, 'height': 900})
    page.on('pageerror', lambda error: print(f'Browser error: {error}', flush=True))
    page.route('**/*', lambda route: route.fulfill(status=200, content_type='text/html', body=HTML)
               if route.request.url == FAKE_ORIGIN else route.abort())
    page.goto(FAKE_ORIGIN, wait_until='networkidle')
    page.add_script_tag(content=LOADER)
    page.add_script_tag(path=args.runtime / 'client.rolldown-runtime.js')
    for suffix in ('react', 'react-dom', 'react-dom-client'):
        page.add_script_tag(path=args.react / f'client.{suffix}.js')
    page.add_script_tag(content=HARNESS)
    page.add_script_tag(content=source)
    page.evaluate('register()')
    return page


def verify(page):
    button = lambda name: page.get_by_role('button', name=name, exact=True)
    tab = lambda name: page.get_by_role('tab', name=name, exact=True)
    check = lambda name: page.get_by_role('checkbox', name=name, exact=True)
    visible = page.locator('.ssm-row')
    parent = visible.filter(has=page.locator('.ssm-rowSub[title="session-0"]'))
    tree = parent.locator('.ssm-treeBtn')
    page.evaluate('mount(1494, {"session-1":{id:"session-1",retainedBy:{mainView:1}}})')
    visible.first.wait_for()
    assert visible.count() == 100 and tree.get_attribute('aria-expanded') == 'false'
    assert page.evaluate('requestLog.map(x => x[0])') == ['list']
    assert page.get_by_text('1494 sessions', exact=True).count() == 1
    assert parent.count() == 1 and check('Fixture 1').count() == 0
    check('Select this page').check()
    assert page.locator('.ssm-row.on').count() == 99
    button('Next page').click()
    assert page.get_by_text('99 selected · 99 selected on other pages', exact=True).is_visible()
    check('Select this page').check()
    button('Delete selected').click()
    assert page.get_by_role('dialog').get_by_text('99 selected on other pages', exact=False).is_visible()
    assert 'including folded' in page.get_by_role('dialog').inner_text()
    assert not button('Confirm').is_enabled()
    button('Cancel').click()
    button('Clear selection').click()
    button('Previous page').click()
    tree.click()
    assert check('Zebra child').count() == 1
    check('Zebra child').check()
    tree.click()
    assert check('Zebra child').count() == 0 and not button('Archive').is_enabled()
    tree.click()
    assert not check('Zebra child').is_checked()
    tree.click()
    search = page.get_by_role('textbox')
    search.fill('zebra child')
    check('Zebra child').wait_for()
    assert visible.count() == 2 and check('Fixture 0').count() == 0
    context_parent = visible.filter(has=page.locator('.ssm-rowSub[title="session-0"]'))
    assert context_parent.locator('button[aria-label="Details"]').is_disabled()
    assert context_parent.locator('button[aria-label="Copy session file path"]').is_disabled()
    check('Select this page').check()
    assert page.locator('.ssm-row.on').count() == 1
    button('Archive').click()
    page.get_by_role('dialog').get_by_text('1 sessions will move', exact=False).wait_for()
    button('Confirm').click()
    page.get_by_text('1 succeeded, 0 failed').wait_for()
    tab('Archived').click()
    check('Zebra child').check()
    button('Unarchive').click()
    button('Confirm').click()
    page.get_by_text('No matching sessions').wait_for()
    assert page.evaluate('requestLog.filter(x => ["archive","unarchive"].includes(x[0]))') == [
        ['archive', {'sessionId':'session-398'}], ['unarchive', {'sessionId':'session-398'}]]
    search.fill('')
    tab('All conversations').click()
    tree.wait_for()
    assert tree.get_attribute('aria-expanded') == 'false'
    parent.locator('.ssm-titleCell').press('Enter')
    assert parent.locator('.ssm-rowTitle').get_attribute('class').endswith('expanded')
    parent.get_by_role('button', name='Details', exact=True).click()
    page.get_by_text('Turns', exact=True).wait_for()
    assert page.evaluate('step(() => publish({background:{id:"background",running:true}}))')[1] == 0
    time = parent.locator('.ssm-time').first
    old_time = time.get_attribute('title')
    assert page.evaluate('step(() => publish({"session-0":{id:"session-0",updatedAt:now+60000}}))')[1] == 1
    assert time.get_attribute('title') != old_time
    parent.get_by_role('button', name='Copy session file path').click()
    page.wait_for_function('window.copied === "/fixture/a/session.v4.jsonl.zstd"')
    check('Fixture 0').check()
    button('Delete selected').click()
    page.evaluate('flushSync(() => publish({"session-0":{id:"session-0",running:true}}))')
    page.get_by_text('1 of them are running', exact=False).wait_for()
    check('I understand the consequences. Confirm deletion').check()
    page.evaluate('flushSync(() => publish({"session-0":{id:"session-0",retainedBy:{mainView:1}},"session-1":{id:"session-1"}}))')
    assert not button('Confirm').is_enabled()
    button('Cancel').click()
    assert page.evaluate('requestLog.filter(x => x[0] === "delete").length') == 0
    tab('Tools').click()
    tool = page.locator('.ssm-toolsPanel input')
    tool.wait_for()
    assert not tool.is_checked()
    tool.click()
    page.wait_for_function('requestLog.some(([method, args]) => method === "set-agent-tool" && args.enabled === true)', timeout=3000)
    page.get_by_text('On', exact=True).wait_for()
    assert tool.is_checked()
    tab('All conversations').click()
    tab('Tools').click()
    assert page.evaluate('requestLog.filter(x => x[0] === "agent-tools").length') == 1
    # All 3,000 rows can be expanded and reached; only one page is mounted.
    page.evaluate('mount(fixture(3000).map(row => ({...row,title:"Wide search"})))')
    search.fill('wide search')
    page.get_by_text('3000 sessions', exact=True).wait_for()
    button('Flat list').click()
    next_page = button('Next page')
    for _ in range(29):
        assert visible.count() == 100
        next_page.click()
    assert visible.count() == 100 and not next_page.is_enabled()
    last = visible.last.locator('.ssm-check input')
    last.check()
    assert last.is_checked() and page.locator('.ssm-row.on').count() == 1
    print('Browser regressions passed: pagination, collapsed-tree search/selection, running/current guard, archive/unarchive, lazy tools, details, copy, notification isolation, 3,000 expanded rows.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--chrome', type=Path, required=True)
    parser.add_argument('--react', type=Path, required=True)
    parser.add_argument('--runtime', type=Path, required=True)
    parser.add_argument('--variant', choices=['baseline','candidate','both'], default='both')
    parser.add_argument('--baseline-ref', default='origin/main', help='Git ref for the unpatched client')
    parser.add_argument('--runs', type=int, default=5)
    parser.add_argument('--verify', action='store_true')
    args = parser.parse_args()
    if args.runs < 1:
        parser.error('--runs must be at least one')
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=args.chrome, headless=True)
        try:
            if args.verify:
                verify_page = page_for(browser, args, (ROOT / SOURCE).read_text(encoding='utf-8'))
                verify(verify_page)
                verify_page.close()
            print(f'Chromium {browser.version}; fixtures use Desktop React bundles', flush=True)
            variants = ('baseline','candidate') if args.variant == 'both' else (args.variant,)
            for variant in variants:
                source = (subprocess.check_output(['git', 'show', f'{args.baseline_ref}:{SOURCE.as_posix()}'], cwd=ROOT).decode('utf-8')
                          if variant == 'baseline' else (ROOT / SOURCE).read_text(encoding='utf-8'))
                page = page_for(browser, args, source)
                print('React', page.evaluate('React.version'), variant, flush=True)
                for n in (0,398,500,1494,3000):
                    page.evaluate('bench', n)  # warm up both implementations identically
                    samples = [page.evaluate('bench', n) for _ in range(args.runs)]
                    data = {key: {'ms':[sample[key][0] for sample in samples],
                                  'median':statistics.median(sample[key][0] for sample in samples),
                                  'rowRenders':[sample[key][1] for sample in samples]}
                            for key in ('mount','check','all','notice','search','tree') if key in samples[0]}
                    print(json.dumps({'variant':variant,'size':n,'rows':samples[0]['rows'],
                        'elements':samples[0]['elements'],'mountRequests':samples[0]['mountRequests'],**data}),flush=True)
                page.close()
        finally:
            browser.close()


if __name__ == '__main__':
    main()
