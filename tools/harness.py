#!/usr/bin/env python3
"""Run HTML-in-canvas repro cases against several Chrome for Testing builds via CDP.

usage: harness.py <out.json> <flavor: shell|chrome> <cases.json> [versions...]
cases.json: [{"id":..., "url": "/crashes/repro/x.html?autorun=a", "click": "a"|null, "wait": 6}]
"""
import asyncio, json, os, subprocess, sys, tempfile, time, shutil, re
import urllib.request
import websockets

# Chrome for Testing builds: $CFT_DIR/<version>/chrome-linux64/chrome (default ~/cft).
CFT = os.path.expanduser(os.environ.get('CFT_DIR', '~/cft'))
BASE = os.environ.get('BASE', 'http://127.0.0.1:8161')


def binary(version, flavor):
  if flavor == 'snap':
    return f'{CFT}/{version}/chrome-linux/chrome'
  if flavor == 'shell':
    return f'{CFT}/{version}/chrome-headless-shell-linux64/chrome-headless-shell'
  return f'{CFT}/{version}/chrome-linux64/chrome'


async def run_case(version, flavor, case, port):
  prof = tempfile.mkdtemp(prefix='cft-')
  args = [binary(version, flavor), f'--remote-debugging-port={port}', f'--user-data-dir={prof}',
          '--no-first-run', '--no-default-browser-check', '--enable-logging=stderr', '--v=0',
          '--autoplay-policy=no-user-gesture-required'] + (['--no-sandbox'] if flavor == 'snap' else []) + ['--window-size=900,900']
  if flavor in ('chrome', 'snap'):
    args.append('--headless=new')
  args += case.get('flags', [])
  errf = open(os.path.join(prof, 'stderr.txt'), 'w+')
  proc = subprocess.Popen(args + ['about:blank'], stdout=errf, stderr=subprocess.STDOUT)
  res = {'version': version, 'flavor': flavor, 'id': case['id'], 'crashed': False, 'console': [], 'events': []}
  try:
    ws_url = None
    for _ in range(100):
      try:
        tl = json.load(urllib.request.urlopen(f'http://127.0.0.1:{port}/json/list', timeout=1))
        pages = [t for t in tl if t['type'] == 'page']
        if pages:
          ws_url = pages[0]['webSocketDebuggerUrl']; break
      except Exception:
        pass
      await asyncio.sleep(0.1)
    if not ws_url:
      res['error'] = 'no devtools'; return res
    async with websockets.connect(ws_url, max_size=2**26) as ws:
      mid = 0
      pending = {}
      async def send(method, params=None):
        nonlocal mid
        mid += 1
        fut = asyncio.get_event_loop().create_future()
        pending[mid] = fut
        await ws.send(json.dumps({'id': mid, 'method': method, 'params': params or {}}))
        return await asyncio.wait_for(fut, 10)
      async def reader():
        try:
          async for raw in ws:
            m = json.loads(raw)
            if 'id' in m and m['id'] in pending:
              pending.pop(m['id']).set_result(m)
            elif m.get('method') == 'Inspector.targetCrashed':
              res['crashed'] = True
              res['events'].append(f"{time.time()-t0:.2f}s targetCrashed")
            elif m.get('method') == 'Runtime.consoleAPICalled':
              a = m['params']['args']
              res['console'].append(' '.join(str(x.get('value', x.get('description', ''))) for x in a)[:400])
            elif m.get('method') == 'Runtime.exceptionThrown':
              d = m['params']['exceptionDetails']
              res['console'].append('EXC ' + (d.get('exception', {}).get('description') or d.get('text', ''))[:400])
            elif m.get('method') == 'Log.entryAdded':
              e = m['params']['entry']
              res['console'].append(f"LOG[{e['level']}] {e['text'][:300]}")
        except Exception:
          pass
      t0 = time.time()
      rt = asyncio.create_task(reader())
      for d in ('Inspector.enable', 'Runtime.enable', 'Log.enable', 'Page.enable'):
        await send(d)
      await send('Page.navigate', {'url': BASE + case['url']})
      await asyncio.sleep(case.get('load', 1.5))
      if case.get('click') and not res['crashed']:
        try:
          await send('Runtime.evaluate', {'expression': f"document.getElementById('{case['click']}').click()"})
        except Exception as e:
          res['events'].append(f'click failed {e}')
      if case.get('eval') and not res['crashed']:
        try:
          r = await send('Runtime.evaluate', {'expression': case['eval'], 'awaitPromise': True})
          res['eval'] = r.get('result', {}).get('result', {}).get('value')
        except Exception as e:
          res['events'].append(f'eval failed {type(e).__name__}')
      waited = 0
      while waited < case.get('wait', 6) and not res['crashed']:
        await asyncio.sleep(0.25); waited += 0.25
      if not res['crashed']:
        try:
          r = await send('Runtime.evaluate', {'expression': "(document.getElementById('log')||{}).textContent||document.body.innerText.slice(-2000)"})
          res['log'] = (r['result']['result'].get('value') or '')[-3000:]
        except Exception as e:
          res['events'].append(f'readlog failed {type(e).__name__}')
      if case.get('click_test') and not res['crashed']:
        try:
          r = await send('Runtime.evaluate', {'expression': "JSON.stringify([...document.querySelectorAll('canvas button.counter')].map(b => { b.closest('canvas').scrollIntoView({block: 'center'}); const r = b.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; }))", 'returnByValue': True})
          pts = json.loads(r['result']['result']['value'])
          for x, y in pts:
            for t in ('mousePressed', 'mouseReleased'):
              await send('Input.dispatchMouseEvent', {'type': t, 'x': x, 'y': y, 'button': 'left', 'clickCount': 1})
          await asyncio.sleep(0.3)
          r = await send('Runtime.evaluate', {'expression': "[...document.querySelectorAll('canvas button.counter')].map(b => b.textContent).join(' | ')"})
          res['click_result'] = f"{len(pts)} buttons: " + r['result']['result'].get('value', '')
        except Exception as e:
          res['events'].append(f'click test failed {e}')
      if case.get('shot') and not res['crashed']:
        try:
          import base64
          r = await send('Page.captureScreenshot', {'format': 'png'})
          open(case['shot'].replace('{v}', version), 'wb').write(base64.b64decode(r['result']['data']))
        except Exception as e:
          res['events'].append(f'shot failed {e}')
      if res['crashed'] and case.get('relog'):
        try:
          await send('Page.navigate', {'url': BASE + case['url'].split('?')[0]})
          await asyncio.sleep(1.5)
          r = await send('Runtime.evaluate', {'expression': "document.getElementById('log').textContent"})
          res['postcrash_log'] = r['result']['result'].get('value')
        except Exception as e:
          res['events'].append(f'relog failed {type(e).__name__}')
      rt.cancel()
  except Exception as e:
    res['error'] = f'{type(e).__name__}: {e}'
  finally:
    proc.terminate()
    try:
      proc.wait(5)
    except Exception:
      proc.kill()
    errf.seek(0)
    err = errf.read()
    keep = [l for l in err.splitlines() if re.search(r'Check failed|CHECK|FATAL|NOTREACHED|crash|Crash|signal|DCHECK|lost|Lost|GPU|gpu', l)]
    res['stderr'] = keep[-25:]
    if res['crashed']:
      res['stderr_full'] = err[-60000:]
    errf.close()
    shutil.rmtree(prof, ignore_errors=True)
  return res


async def run_version(version, flavor, cases, port, out):
  for c in cases:
    for rep in range(c.get('reps', 1)):
      r = await run_case(version, flavor, c, port)
      r['rep'] = rep
      out.append(r)
      print(f"{version} {flavor} {c['id']} rep{rep}: {'CRASH' if r['crashed'] else 'ok'} {r.get('error','')}", flush=True)


async def main():
  outp, flavor, casesp = sys.argv[1:4]
  versions = sys.argv[4:] or ['157.0.8103.78', '158.0.8127.107', '159.0.8154.33', '160.0.8195.7', '161.0.8200.0']
  cases = json.load(open(casesp))
  out = []
  await asyncio.gather(*[run_version(v, flavor, cases, {'shell': 9300, 'chrome': 9400, 'snap': 9500}[flavor] + int(os.environ.get('PORT_OFF', 0)) + i, out) for i, v in enumerate(versions)])
  json.dump(out, open(outp, 'w'), indent=1)

asyncio.run(main())
