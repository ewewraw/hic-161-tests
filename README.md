# HTML-in-Canvas crash demos (Chrome 157–161)

Standalone, interactive pages that reproduce crashes and context losses with the
[HTML-in-Canvas API](https://github.com/WICG/html-in-canvas). The cases come from Paul Kinlan's
[html-in-canvas.page/crashes](https://html-in-canvas.page/crashes/) catalogue. Each one was
re-tested on Chrome 157–161, reduced to a minimal page, and traced to the failing `CHECK` in the
Chromium source.

**Live:** https://ewewraw.github.io/hic-161-tests/

## Demos

| Demo | What crashes | 157 | 158 | 159 | 160 | 161 |
|---|---|---|---|---|---|---|
| [01](01-view-transition-drawable-child.html) | `startViewTransition()` on a `drawable` child of a drawable canvas | ✗ | ✗ | ✗ | ✗ | ✗ |
| [02](02-iframe-remove-in-paint.html) | Removing any iframe inside a `paint` handler | ✗ | ✗ | ✗ | ok | ok |
| [03](03-iframe-move-in-paint.html) | Moving an iframe (remove + insert) inside `paint` | ✗ | ✗ | ✗ | ok | ok |
| [04](04-adopt-painted-canvas-after-await.html) | Inserting an iframe right after `await` on a paint (Paul's `adoptNode` case) | ✗ | ✗ | ✗ | ok | ok |
| [05](05-losecontext-in-paint.html) | `WEBGL_lose_context.loseContext()` inside `paint` | ✗ | ✗ | ok | ok | ok |
| [06](06-losecontext-stress-with-iframes.html) | `loseContext()` plus removing WebGL canvases that hold iframes, inside `paint` | ✗ | ✗ | ✗ | ok | ok |
| [07](07-opacity-in-drawn-iframe.html) | `opacity < 1` around a drawable canvas in an iframe that is itself drawn | ✗ | ok | ok | ok | ok |
| [08](08-android-willreadfrequently-context-loss.html) | Android only: `willReadFrequently` drawable canvas loses every 2D context | n/a | n/a | n/a | n/a | n/a |
| [09](09-android-float16-readback-context-loss.html) | Android only: float16 `getImageData()` loses float16 contexts | n/a | n/a | n/a | n/a | n/a |

✗ means a renderer crash. Results were measured with Chrome for Testing on Linux on 2026-12-04:
157.0.8103.78, 158.0.8127.107, 159.0.8154.33, 160.0.8195.7 and 161.0.8200.0. Demo 01 also crashes
on the 161.0.8201.0 snapshot (r1762626).

## Two root causes

1. **Script in `paint` runs inside the compositor commit** (demos 02–06). The `paint` event, and
   microtasks queued from it, are dispatched from `cc::LayerTreeHost::WillCommit` →
   `LocalFrameView::RunCanvasOnpaintSteps`. Anything that waits for the commit (detaching a frame,
   destroying a WebGL layer) hits `CHECK(!inside_will_commit_)` in
   `cc/trees/layer_tree_host.cc`. Note that code after `await` on a paint promise is still inside
   the commit.
2. **Extra compositor layers inside a drawable canvas subtree** (demos 01 and 07).
   `CHECK(!effect.IsInDrawableCanvasSubtree())` fails in
   `third_party/blink/renderer/platform/graphics/compositing/paint_artifact_compositor.cc`.

## Using the pages

- Each page renders an interactive canvas scene on load: click the buttons, type in the inputs.
- Red buttons trigger the crash ("Aw, Snap!" on affected versions); green buttons are controls.
  Reload the page between runs.
- The comment at the top of each HTML file says exactly what crashes. In the script, the crashing
  line is marked `// ⚠️ THIS IS WHERE IT BREAKS`.
- `?autorun=<button id>` presses a button on load, for example `01-view-transition-drawable-child.html?autorun=crash`.
- The log is kept in `localStorage`, so after a crash, reloading shows how far the run got.
- The WebGL demos (05, 06) need a GPU. On Chrome 159+ without one, start Chrome with
  `--enable-unsafe-swiftshader`.

## Tools

- `tools/gen_demos.py` generates every page and `demos.json`. Edit the generator rather than the
  HTML, then run `python3 tools/gen_demos.py`.
- `tools/harness.py` drives Chrome for Testing builds over the DevTools protocol, runs each case in
  a fresh browser, and records crashes, page logs and stderr. It needs Python with `websockets`, and
  builds in `$CFT_DIR/<version>/chrome-linux64/` (default `~/cft`):

  ```bash
  python3 -m http.server 8161 &
  python3 tools/harness.py out.json chrome cases.json 157.0.8103.78 161.0.8200.0
  ```

  `cases.json` is a list of `{"id", "url", "wait", "load", "flags"}` objects, for example
  `{"id": "01", "url": "/01-view-transition-drawable-child.html?autorun=crash", "wait": 3}`.

## Deploying

The site is plain static HTML at the repository root, with `.nojekyll`. Enable it in
**Settings → Pages → Build and deployment → Deploy from a branch → `main` / `(root)`**.
