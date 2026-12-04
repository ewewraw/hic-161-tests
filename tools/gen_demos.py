#!/usr/bin/env python3
"""Generates the demo pages in the repository root: one standalone, interactive page per HTML-in-canvas crash.

Every page renders its canvas scene on load (drawable children are live, clickable HTML). The demo
buttons then trigger the crash against that scene. The exact line that crashes carries a
`// ⚠️ THIS IS WHERE IT BREAKS:` comment.
"""
import html, json, os

# Pages are written to the repository root (the parent of tools/), which GitHub Pages serves.
OUT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.makedirs(OUT, exist_ok=True)
V = ['157', '158', '159', '160', '161']

# ---------------------------------------------------------------------------------------------
# Shared JS, identical in every page.
# ---------------------------------------------------------------------------------------------
HELPERS = r"""
// -------------------------------------------------------------------------------------------
// Shared helpers (identical in every demo)
// -------------------------------------------------------------------------------------------
const logEl = document.getElementById('log');
const LOG_KEY = 'hic-crash-log:' + location.pathname;
const startTime = performance.now();
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// Appends a line to the on-page log. The log is mirrored to localStorage so that it can be shown
// again after the renderer crashes and the page is reloaded.
function log(text) {
  const line = `${Math.round(performance.now() - startTime)} ms  ${text}`;
  logEl.textContent += line + '\n';
  console.log(line);
  try { localStorage.setItem(LOG_KEY, logEl.textContent); } catch {}
}

// If the previous run ended while RUNNING, the renderer died during it: show that run's log.
(function showLogOfCrashedRun() {
  try {
    const previous = localStorage.getItem(LOG_KEY);
    localStorage.removeItem(LOG_KEY);
    if (previous && /RUNNING/.test(previous) && !/DONE/.test(previous)) {
      logEl.textContent = '--- The previous run never finished: the tab crashed. Its log: ---\n' + previous + '--- end ---\n';
    }
  } catch {}
})();

log(navigator.userAgent.match(/Chrome\/[\d.]+/)?.[0] ?? navigator.userAgent);
if (!('requestPaint' in HTMLCanvasElement.prototype)) {
  log('HTML-in-canvas is not available in this browser (chrome://flags/#canvas-draw-element).');
}

// Draws every drawable child of a 2D canvas on each paint event, stacked top to bottom.
// drawElementImage() also moves each child's hit-test region to where it is drawn, so buttons
// and inputs inside the canvas stay clickable and every interaction repaints the canvas.
function render2d(canvas, ctx = canvas.getContext('2d')) {
  canvas.addEventListener('paint', () => {
    ctx.reset();
    let y = 0;
    for (const child of canvas.querySelectorAll(':scope > [drawable]')) {
      ctx.drawElementImage(child, 0, y, child.offsetWidth, child.offsetHeight);
      y += child.offsetHeight + 8;
    }
  });
  canvas.requestPaint();
  return ctx;
}

// Runs `callback` inside the next paint event of `canvas`, after the canvas has drawn.
// Paint events are dispatched while the compositor commits a frame (cc::LayerTreeHost::WillCommit),
// which is the window most of these crashes need.
function onNextPaint(canvas, callback) {
  canvas.addEventListener('paint', callback, { once: true });
  canvas.requestPaint();
}

// Resolves inside the next paint event. Code after `await nextPaint(canvas)` runs in a microtask of
// that event, so it is STILL inside the compositor commit.
const nextPaint = (canvas) => new Promise((resolve) => onNextPaint(canvas, resolve));

// "Clicked N times" buttons inside the canvases count clicks, to show that hit testing works.
document.addEventListener('click', (event) => {
  const button = event.target.closest('button.counter');
  if (!button) return;
  button.dataset.clicks = Number(button.dataset.clicks ?? 0) + 1;
  button.textContent = `Clicked ${button.dataset.clicks} times`;
});

// Wires a demo button. Every run changes the scene (nodes are removed, moved or lost), so all demo
// buttons are disabled afterwards: reload the page to try another case.
function onButton(id, run) {
  document.getElementById(id).addEventListener('click', async () => {
    for (const button of document.querySelectorAll('#actions button')) button.disabled = true;
    log(`RUNNING "${id}"`);
    try {
      await run();
      await sleep(1500);
      log('DONE: the tab survived. Reload the page to run another case.');
    } catch (error) {
      log(`DONE: threw ${error.name}: ${error.message}`);
    }
  });
}

// ?autorun=<button id> presses that button shortly after load.
addEventListener('load', () => {
  const id = new URLSearchParams(location.search).get('autorun');
  if (id) setTimeout(() => document.getElementById(id)?.click(), 500);
});
"""

# WebGL helper, only included by the WebGL demos.
GL_HELPER = r"""
// -------------------------------------------------------------------------------------------
// WebGL helper: shows the first drawable child of a WebGL 2 canvas as a textured quad
// -------------------------------------------------------------------------------------------
const VERTEX_SHADER = `#version 300 es
  out vec2 uv;
  void main() {
    vec2 corner = vec2(gl_VertexID & 1, gl_VertexID >> 1);   // 0..1 square, no vertex buffer needed
    uv = vec2(corner.x, 1.0 - corner.y);                       // row 0 of an element texture is its top
    gl_Position = vec4(corner * 2.0 - 1.0, 0.0, 1.0);
  }`;
const FRAGMENT_SHADER = `#version 300 es
  precision mediump float;
  in vec2 uv;
  uniform sampler2D element;
  out vec4 color;
  void main() { color = texture(element, uv); }`;

function createProgram(gl) {
  const program = gl.createProgram();
  for (const [type, source] of [[gl.VERTEX_SHADER, VERTEX_SHADER], [gl.FRAGMENT_SHADER, FRAGMENT_SHADER]]) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    gl.attachShader(program, shader);
  }
  gl.linkProgram(program);
  return program;
}

// On every paint event: upload the element with texElementSubImage2D(), draw it in the top-left
// corner, and call updateElementGeometry() so the browser knows where it is (keeps it clickable).
function renderGL(canvas) {
  const gl = canvas.getContext('webgl2');
  if (!gl) {
    log('No WebGL 2 here. On Chrome 159+ without a GPU, start Chrome with --enable-unsafe-swiftshader.');
    return null;
  }
  const element = canvas.querySelector(':scope > [drawable]');
  const program = createProgram(gl);
  const texture = gl.createTexture();
  gl.bindTexture(gl.TEXTURE_2D, texture);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);

  canvas.addEventListener('paint', () => {
    if (gl.isContextLost()) return;
    const size = canvas.getElementImageDefaultSize(element);
    const width = Math.ceil(size.width), height = Math.ceil(size.height);
    gl.bindTexture(gl.TEXTURE_2D, texture);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, width, height, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
    gl.texElementSubImage2D(gl.TEXTURE_2D, 0, 0, 0, element);

    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.clearColor(0.88, 0.92, 1, 1);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.viewport(0, canvas.height - height, width, height);
    gl.useProgram(program);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);

    canvas.updateElementGeometry(element, { canvasTransform: new DOMMatrix() });
  });
  canvas.addEventListener('webglcontextlost', () => log(`webglcontextlost on #${canvas.id}`));
  canvas.requestPaint();
  return gl;
}
"""

# Interactive drawable child used by most demos.
def card(title='Drawable child', extra=''):
    return f'''<div class="card" drawable>
      <b>{title}</b>: live HTML inside the canvas{extra}<br>
      <button class="counter">Clicked 0 times</button>
      <input placeholder="Type here" size="12">
    </div>'''

PAGE = """<!doctype html>
<!--
  HTML-in-Canvas crash demo: %%TITLE%%

  WHAT CRASHES
%%COMMENT%%

  STATUS (Chrome for Testing on Linux, measured 2026-12-04)
    %%STATUS%%

  HOW TO USE
    The canvas scene renders on load and is interactive (click the buttons, type in the inputs).
    Red buttons trigger the crash ("Aw, Snap!" on affected versions); green buttons are controls
    that should never crash. Search the script for "THIS IS WHERE IT BREAKS" to find the exact line.
    ?autorun=<button id> presses a button on load. The log survives a crash (localStorage).
-->
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%%TITLE%%</title>
<style>
  body { font: 15px/1.5 system-ui, sans-serif; margin: 20px auto; max-width: 780px; padding: 0 16px; }
  h1 { font-size: 21px; line-height: 1.3; }
  h2 { font-size: 17px; margin-top: 1.4em; }
  .status { display: inline-block; padding: 2px 8px; border-radius: 6px; font-weight: 600; background: %%BADGE_BG%%; color: #fff; }
  table { border-collapse: collapse; margin: 8px 0; }
  td, th { border: 1px solid #8886; padding: 3px 12px; text-align: center; }
  td.x { background: #c62828; color: #fff; } td.ok { background: #2e7d32; color: #fff; } td.na { background: #777; color: #fff; }
  code, pre { font: 13px/1.45 ui-monospace, monospace; }
  pre.stack { background: #8881; padding: 8px; border-radius: 6px; overflow-x: auto; }
  #actions button { font: inherit; min-height: 40px; padding: 6px 14px; margin: 4px 6px 4px 0; border-radius: 6px; cursor: pointer; }
  #actions button.crash { border: 2px solid #c62828; }
  #actions button.control { border: 2px solid #2e7d32; }
  #log { white-space: pre-wrap; border: 1px solid #8886; border-radius: 8px; padding: 8px; min-height: 5em; }
  #scene { display: flex; flex-wrap: wrap; gap: 12px; align-items: flex-start; margin: 8px 0; }
  canvas { display: block; border: 1px solid #8886; background: #fff; }
  iframe { border: 1px solid #8886; }
  .card { box-sizing: border-box; width: 280px; padding: 8px 10px; border-radius: 8px; background: #fff3e0; color: #2a2116; font: 14px/1.4 system-ui, sans-serif; }
  .card.alt { background: #e3f2fd; }
  .card button, .card input { font: inherit; margin-top: 4px; }
  .note { color: #666; font-size: 13px; }
  a { color: inherit; }
</style>
<p><a href="./">← all demos</a></p>
<h1>%%TITLE%%</h1>
<p><span class="status">%%BADGE%%</span></p>

<h2>Scene <span class="note">(rendered on load and interactive: click the buttons, type in the inputs)</span></h2>
<div id="scene">
%%MARKUP%%
</div>

<h2>Run</h2>
<p id="actions">%%BUTTONS%%</p>
<pre id="log"></pre>

<h2>What crashes</h2>
%%DESCRIPTION%%

<h2>Versions</h2>
<table><tr><th>157</th><th>158</th><th>159</th><th>160</th><th>161</th></tr><tr>%%CELLS%%</tr></table>

<h2>Crash signature</h2>
<pre class="stack">%%STACK%%</pre>

<script>
%%HELPERS%%
// -------------------------------------------------------------------------------------------
// This demo
// -------------------------------------------------------------------------------------------
%%SCRIPT%%
</script>
</html>
"""

COMMIT_NOTE = """    Root cause: the `paint` event, and microtasks queued from it, are dispatched from
    cc::LayerTreeHost::WillCommit -> LocalFrameView::WillCommit -> RunPostLifecycleSteps ->
    RunCanvasOnpaintSteps (core/frame/local_frame_view.cc). Anything that waits for the commit
    then hits CHECK(!inside_will_commit_) in LayerTreeHost::WaitForCommitCompletion."""

DEMOS = []
def demo(**kw): DEMOS.append(kw)

# ---------------------------------------------------------------------------------------------
demo(slug='01-view-transition-drawable-child',
  title='startViewTransition() on a drawable child of a drawable canvas',
  states=['x', 'x', 'x', 'x', 'x'],
  comment="""    Calling Element.startViewTransition() on an element that has the `drawable` attribute and is a
    child of <canvas content="drawable"> crashes the renderer on the next frame.
    CHECK: third_party/blink/renderer/platform/graphics/compositing/paint_artifact_compositor.cc:1357
           Check failed: !effect.IsInDrawableCanvasSubtree().
    The view transition's old/new snapshots are composited as foreign layers inside the drawable
    canvas subtree; PaintArtifactCompositor requires every layer under a canvas drawable to be merged
    into the drawable's own layer, and CHECK-fails.
    Not crashing: startViewTransition() on the canvas itself or on a non-drawable grandchild.""",
  description="""<p>Calling <code>child.startViewTransition()</code> crashes the renderer in <code>PaintArtifactCompositor::Update()</code>. Here <code>child</code> has the <code>drawable</code> attribute and is a child of <code>&lt;canvas content="drawable"&gt;</code>.</p>
<p>The transition's old and new snapshots are composited as <em>foreign layers</em>. Inside a drawable canvas subtree, every layer must be merged into the canvas drawable's own layer, and a release <code>CHECK</code> enforces that rule. <b>It still crashes in 161</b>, including the 161.0.8201.0 tip snapshot, and no WPT covers it.</p>
<p>Controls: the same transition started on the canvas itself, or on a non-drawable grandchild, does not crash.</p>""",
  stack="""FATAL: paint_artifact_compositor.cc:1357  Check failed: !effect.IsInDrawableCanvasSubtree().
  blink::PaintArtifactCompositor::Update()
  blink::LocalFrameView::PushPaintArtifactToCompositor()
  blink::LocalFrameView::RunPaintLifecyclePhase()
  blink::LocalFrameView::UpdateLifecyclePhasesInternal()
  ...
  cc::ProxyMain::BeginMainFrame()""",
  markup=f"""  <canvas id="canvas" content="drawable" width="300" height="110">
    {card('Drawable child', ' <span id="grandchild">(non-drawable grandchild)</span>')}
  </canvas>""",
  buttons=[('crash', 'crash', 'Crash: startViewTransition() on the drawable child'),
           ('on-canvas', 'control', 'Control: on the canvas itself'),
           ('on-grandchild', 'control', 'Control: on a non-drawable grandchild')],
  script="""const canvas = document.getElementById('canvas');
const child = canvas.querySelector('.card');
const grandchild = document.getElementById('grandchild');
render2d(canvas);

// The transition swaps the card colour, so a surviving tab shows a visible change.
const swapColour = () => child.classList.toggle('alt');

onButton('crash', async () => {
  log('child.startViewTransition() on the drawable child');
  // ⚠️ THIS IS WHERE IT BREAKS: the transition's snapshot layers are created inside the drawable canvas
  // subtree; the next frame CHECK-fails in PaintArtifactCompositor::Update().
  await child.startViewTransition(swapColour).finished;
});

onButton('on-canvas', async () => {
  log('canvas.startViewTransition() on the canvas itself');
  await canvas.startViewTransition(swapColour).finished;
});

onButton('on-grandchild', async () => {
  log('grandchild.startViewTransition() on a non-drawable grandchild');
  await grandchild.startViewTransition(swapColour).finished;
});""")

# ---------------------------------------------------------------------------------------------
demo(slug='02-iframe-remove-in-paint',
  title='Removing an iframe inside a paint event handler',
  states=['x', 'x', 'x', 'ok', 'ok'],
  comment=f"""    Removing ANY iframe from the document inside a canvas `paint` handler, or in a microtask queued
    from it, crashes the tab. The iframe does not need to be a canvas child, and nothing has to be
    drawn.
    CHECK: cc/trees/layer_tree_host.cc  Check failed: !inside_will_commit_.
    Stack: Document::Shutdown -> DocumentAnimations::DetachCompositorTimelines ->
           cc::AnimationHost::DetachAnimationTimeline -> LayerTreeHost::WaitForCommitCompletion
{COMMIT_NOTE}
    Fixed in 160: cc/animation/animation_host.cc defers timeline removal when InWillCommit()
    (WPT onpaint-remove-iframe-crash.tentative.html). 159 still crashes, so it is a merge candidate.""",
  description="""<p>Inside a canvas <code>paint</code> handler, removing <b>any</b> iframe in the document crashes the tab. It doesn't need to be a canvas child, and nothing needs to be drawn. The same happens in a microtask of the handler.</p>
<p>Why: <code>paint</code> is dispatched while the compositor is inside <code>LayerTreeHost::WillCommit</code>. Detaching the frame shuts its document down, which detaches its compositor animation timeline. That write waits for the commit and hits <code>CHECK(!inside_will_commit_)</code>.</p>
<p><b>Fixed in 160.</b> <b>159, the current beta, still crashes</b>, so this is a merge candidate.</p>""",
  stack="""FATAL: layer_tree_host.cc:547  Check failed: !inside_will_commit_.
  cc::LayerTreeHost::WaitForCommitCompletion()
  cc::AnimationTimeline::ClearAnimations()
  cc::AnimationHost::RemoveAnimationTimeline()
  cc::AnimationHost::DetachAnimationTimeline()
  blink::DocumentAnimations::DetachCompositorTimelines()
  blink::Document::Shutdown()
  blink::LocalDOMWindow::FrameDestroyed()
  blink::LocalFrame::DetachImpl()""",
  markup=f"""  <canvas id="canvas" content="drawable" width="300" height="110">
    {card()}
  </canvas>
  <iframe id="frame" width="200" height="110"
          srcdoc="<body style='margin:8px;font:14px system-ui;background:#fff8c4'>An ordinary iframe, <b>not</b> inside the canvas. <button>click</button></body>"></iframe>""",
  buttons=[('crash', 'crash', 'Crash: remove the iframe in paint'),
           ('microtask', 'crash', 'Crash: remove it in a microtask of paint'),
           ('control', 'control', 'Control: remove it after setTimeout(0)')],
  script="""const canvas = document.getElementById('canvas');
const frame = document.getElementById('frame');
render2d(canvas);

onButton('crash', () => {
  onNextPaint(canvas, () => {
    log('removing the iframe inside the paint event');
    // ⚠️ THIS IS WHERE IT BREAKS: detaching the frame shuts its document down during the compositor commit.
    frame.remove();
  });
});

onButton('microtask', () => {
  onNextPaint(canvas, () => {
    queueMicrotask(() => {
      log('removing the iframe in a microtask of the paint event');
      // ⚠️ THIS IS WHERE IT BREAKS: microtasks of the paint event still run inside the compositor commit.
      frame.remove();
    });
  });
});

onButton('control', () => {
  onNextPaint(canvas, () => {
    setTimeout(() => {
      log('removing the iframe in a new task, after the commit');
      frame.remove();
    }, 0);
  });
});""")

# ---------------------------------------------------------------------------------------------
demo(slug='03-iframe-move-in-paint',
  title='Moving an iframe (remove + insert) inside a paint event handler',
  states=['x', 'x', 'x', 'ok', 'ok'],
  comment=f"""    Re-parenting an attached iframe with append()/prepend() inside a `paint` handler crashes the
    tab. A move is a remove plus an insert; the remove detaches the frame and shuts its document down
    while the compositor is inside WillCommit (same CHECK as demo 02).
    CHECK: cc/trees/layer_tree_host.cc  Check failed: !inside_will_commit_.
{COMMIT_NOTE}
    Not crashing: Element.moveBefore() of the same iframe (state-preserving move, no detach).
    Fixed in 160, together with demo 02.""",
  description="""<p>Moving an attached iframe with <code>append()</code> or <code>prepend()</code> inside <code>paint</code> crashes the tab. A move is a remove plus an insert. The remove detaches the frame and shuts its document down during the compositor commit, which hits the same <code>CHECK(!inside_will_commit_)</code> as demo 02.</p>
<p>Control: <code>moveBefore()</code>, the state-preserving move, doesn't detach the frame and doesn't crash. <b>Fixed in 160.</b></p>""",
  stack="""FATAL: layer_tree_host.cc  Check failed: !inside_will_commit_.
  cc::LayerTreeHost::WaitForCommitCompletion()
  cc::AnimationHost::DetachAnimationTimeline()
  blink::Document::Shutdown()
  blink::LocalFrame::DetachImpl()   (the iframe is removed as the first half of the move)""",
  markup=f"""  <canvas id="canvas" content="drawable" width="300" height="110">
    {card()}
  </canvas>
  <div id="slot-a" class="note">Slot A:<br>
    <iframe id="frame" width="200" height="90"
            srcdoc="<style>@keyframes spin{{to{{transform:rotate(360deg)}}}} i{{display:inline-block;width:16px;height:16px;background:tomato;animation:spin 1s linear infinite}}</style><body style='margin:8px;font:14px system-ui;background:#fff8c4'><i></i> An animated iframe</body>"></iframe>
  </div>
  <div id="slot-b" class="note">Slot B (move target):<br></div>""",
  buttons=[('crash', 'crash', 'Crash: append() the iframe to slot B in paint'),
           ('control', 'control', 'Control: moveBefore() it to slot B in paint')],
  script="""const canvas = document.getElementById('canvas');
const frame = document.getElementById('frame');
const slotB = document.getElementById('slot-b');
render2d(canvas);

onButton('crash', () => {
  onNextPaint(canvas, () => {
    log('slotB.append(iframe) inside the paint event');
    // ⚠️ THIS IS WHERE IT BREAKS: append() first removes the attached iframe, detaching its frame during the commit.
    slotB.append(frame);
  });
});

onButton('control', () => {
  onNextPaint(canvas, () => {
    log('slotB.moveBefore(iframe, null) inside the paint event');
    slotB.moveBefore(frame, null);   // atomic move: the frame is never detached
  });
});""")

# ---------------------------------------------------------------------------------------------
demo(slug='04-adopt-painted-canvas-after-await',
  title='adoptNode() of a painted canvas into a new iframe, right after awaiting paint',
  states=['x', 'x', 'x', 'ok', 'ok'],
  comment=f"""    Paul Kinlan's "adoptNode() of a painted drawable canvas crashes" case. adoptNode() itself is NOT
    the cause: the code runs after `await nextPaint(canvas)`, i.e. in a microtask of the paint event,
    still inside LayerTreeHost::WillCommit. Inserting a new iframe without src commits its
    about:blank document synchronously, which shuts the initial empty document down -> same CHECK as 02.
    CHECK: cc/trees/layer_tree_host.cc  Check failed: !inside_will_commit_.
    Stack: WebLocalFrameImpl::CommitNavigation -> FrameLoader::CommitNavigation ->
           FrameLoader::DetachDocument -> Document::Shutdown -> DetachCompositorTimelines
{COMMIT_NOTE}
    Control: the same steps after `await sleep(0)` (a new task) do not crash. Fixed in 160.""",
  description="""<p>This is Paul's "adoptNode of a painted canvas" crash. <b><code>adoptNode()</code> is not the cause.</b> The demo awaits a paint, then creates an iframe and adopts the canvas into it. Code after <code>await</code> runs in a microtask of the <code>paint</code> event, while the compositor is still inside <code>WillCommit</code>. Inserting the new iframe commits its <code>about:blank</code> document, which shuts down the initial empty document and hits the <code>CHECK(!inside_will_commit_)</code>.</p>
<p>This is a common trap: <code>await new Promise(r =&gt; canvas.onpaint = r)</code> leaves you inside the commit. <b>Fixed in 160.</b></p>""",
  stack="""FATAL: layer_tree_host.cc  Check failed: !inside_will_commit_.
  cc::LayerTreeHost::WaitForCommitCompletion()
  cc::AnimationHost::RemoveAnimationTimeline()
  blink::DocumentAnimations::DetachCompositorTimelines()
  blink::Document::Shutdown()
  blink::FrameLoader::DetachDocument()
  blink::FrameLoader::CommitNavigation()""",
  markup=f"""  <canvas id="canvas" content="drawable" width="300" height="110">
    {card('Painted canvas', ' (will be adopted)')}
  </canvas>
  <div id="frame-slot" class="note">The new iframe goes here.</div>""",
  buttons=[('crash', 'crash', 'Crash: await paint, then insert iframe + adoptNode()'),
           ('control', 'control', 'Control: same steps after a new task')],
  script="""const canvas = document.getElementById('canvas');
const frameSlot = document.getElementById('frame-slot');
render2d(canvas);

// Moves the canvas into a brand-new same-origin iframe.
function adoptIntoNewIframe() {
  const frame = document.createElement('iframe');
  frame.width = 330;
  frame.height = 140;
  log('inserting a new iframe (no src, so about:blank commits synchronously)');
  // ⚠️ THIS IS WHERE IT BREAKS (when called inside the commit): inserting the iframe commits about:blank and
  // shuts its initial empty document down.
  frameSlot.append(frame);
  log('adoptNode() of the canvas into the iframe');
  frame.contentDocument.body.append(frame.contentDocument.adoptNode(canvas));
}

onButton('crash', async () => {
  await nextPaint(canvas);   // resumes in a microtask of the paint event: still inside the commit
  adoptIntoNewIframe();
});

onButton('control', async () => {
  await nextPaint(canvas);
  await sleep(0);            // leave the paint event: a new task, after the commit
  adoptIntoNewIframe();
});""")

# ---------------------------------------------------------------------------------------------
demo(slug='05-losecontext-in-paint',
  title='WEBGL_lose_context.loseContext() inside a paint event handler',
  states=['x', 'x', 'ok', 'ok', 'ok'],
  comment=f"""    Calling WEBGL_lose_context.loseContext() on ANY WebGL canvas (drawable or a plain unrelated one,
    with or without texElementSubImage2D uploads) inside a `paint` handler, or a microtask of it,
    crashes the tab. Paul's conclusion "needs an element texture" is wrong: it is about timing.
    CHECK: cc/trees/layer_tree_host.cc  Check failed: !inside_will_commit_.
    Stack: WebGLLoseContext::loseContext -> WebGLRenderingContextBase::ForceLostContext ->
           DestroyContext -> DrawingBuffer::BeginDestruction -> cc::TextureLayer::ClearTexture ->
           LayerTreeHost::WaitForCommitCompletion
{COMMIT_NOTE}
    Fixed in the 159 release (CfT 159.0.8154.33): DrawingBuffer::ClearCcLayer defers disposal when
    in_will_commit(). The 159.0.8154.0 branch-point snapshot still crashes.
    NOTE: Chrome 159+ needs a GPU, or --enable-unsafe-swiftshader, for WebGL in VMs/headless.""",
  description="""<p>Calling <code>loseContext()</code> on <b>any</b> WebGL canvas inside a <code>paint</code> handler, or in a microtask of it, crashes the tab. The canvas can be drawable or a plain, unrelated one, with or without element textures. Paul's guess that it needs an element texture is wrong; only the timing matters. Destroying the context clears a <code>cc::TextureLayer</code>, which waits for the commit and hits <code>CHECK(!inside_will_commit_)</code>.</p>
<p><b>Fixed in the 159 release.</b> The left canvas shows its HTML child through WebGL (<code>texElementSubImage2D</code>) and stays clickable through <code>updateElementGeometry</code>. On 159+ without a GPU, start Chrome with <code>--enable-unsafe-swiftshader</code>.</p>""",
  stack="""FATAL: layer_tree_host.cc:530  Check failed: !inside_will_commit_.
  cc::LayerTreeHost::WaitForCommitCompletion()
  cc::TextureLayer::SetTransferableResourceInternal()
  cc::TextureLayer::ClearTexture()
  blink::DrawingBuffer::BeginDestruction()
  blink::WebGLRenderingContextBase::DestroyContext()
  blink::WebGLRenderingContextBase::ForceLostContext()
  blink::WebGLLoseContext::loseContext()""",
  markup=f"""  <canvas id="gl-canvas" content="drawable" width="300" height="110">
    {card('WebGL-drawn child')}
  </canvas>
  <div class="note">Plain WebGL canvas, not drawable:<br><canvas id="plain-gl" width="140" height="80"></canvas></div>""",
  buttons=[('crash', 'crash', 'Crash: loseContext() in paint'),
           ('other', 'crash', 'Crash: lose the plain WebGL canvas in paint'),
           ('microtask', 'crash', 'Crash: loseContext() in a microtask of paint'),
           ('control', 'control', 'Control: loseContext() after setTimeout(0)')],
  helpers_extra=GL_HELPER,
  script="""const glCanvas = document.getElementById('gl-canvas');
const gl = renderGL(glCanvas);

// A plain, non-drawable WebGL canvas filled with green. It has nothing to do with HTML-in-canvas.
const plainCanvas = document.getElementById('plain-gl');
const plainGl = plainCanvas.getContext('webgl2');
plainGl?.clearColor(0.3, 0.75, 0.4, 1);
plainGl?.clear(plainGl.COLOR_BUFFER_BIT);
plainCanvas.addEventListener('webglcontextlost', () => log('webglcontextlost on #plain-gl'));

onButton('crash', () => {
  onNextPaint(glCanvas, () => {
    log('loseContext() on the drawable WebGL canvas inside its paint event');
    // ⚠️ THIS IS WHERE IT BREAKS: destroying the context clears its cc::TextureLayer during the compositor commit.
    gl.getExtension('WEBGL_lose_context').loseContext();
  });
});

onButton('other', () => {
  onNextPaint(glCanvas, () => {
    log('loseContext() on the unrelated plain WebGL canvas, inside the drawable canvas paint event');
    // ⚠️ THIS IS WHERE IT BREAKS: any WebGL canvas crashes; it is the timing, not the element texture.
    plainGl.getExtension('WEBGL_lose_context').loseContext();
  });
});

onButton('microtask', () => {
  onNextPaint(glCanvas, () => {
    queueMicrotask(() => {
      log('loseContext() in a microtask of the paint event');
      // ⚠️ THIS IS WHERE IT BREAKS: microtasks of the paint event still run inside the compositor commit.
      gl.getExtension('WEBGL_lose_context').loseContext();
    });
  });
});

onButton('control', () => {
  onNextPaint(glCanvas, () => {
    setTimeout(() => {
      log('loseContext() in a new task, after the commit');
      gl.getExtension('WEBGL_lose_context').loseContext();
    }, 0);
  });
});""")

# ---------------------------------------------------------------------------------------------
gl_cards = '\n'.join(f'''  <canvas id="gl-{i}" content="drawable" width="300" height="160">
    {card(f'WebGL canvas {i}')}
    <iframe drawable width="120" height="40" srcdoc="<body style='margin:4px;font:12px system-ui'>iframe {i}</body>"></iframe>
  </canvas>''' for i in range(4))
demo(slug='06-losecontext-stress-with-iframes',
  title='loseContext() + removing WebGL canvases that contain iframes, inside paint',
  states=['x', 'x', 'x', 'ok', 'ok'],
  comment=f"""    Based on Paul's /crashes/repro/lose-context-stress.html: four drawable WebGL 2 canvases, each with
    a drawable card and a same-origin iframe child. Inside one paint event, every context is lost and
    every other canvas is removed (with its iframe).
    Two crashes stack up: loseContext() in paint (demo 05, fixed in 159) and removing iframes in paint
    (demo 02, fixed in 160). That is why this one still crashes on 159.
    CHECK: cc/trees/layer_tree_host.cc  Check failed: !inside_will_commit_.
{COMMIT_NOTE}""",
  description="""<p>A stress version based on Paul's repro. Four drawable WebGL canvases each hold an interactive card, drawn through WebGL, and an iframe. Inside one <code>paint</code> event, every context is lost and every other canvas is removed, together with its iframe.</p>
<p>It combines two bugs: <code>loseContext()</code> in paint (demo 05, fixed in 159) and iframe removal in paint (demo 02, fixed in 160). That's why it <b>still crashes on 159</b>. On 159+ without a GPU, start Chrome with <code>--enable-unsafe-swiftshader</code>.</p>""",
  stack="""FATAL: layer_tree_host.cc  Check failed: !inside_will_commit_.
  157/158: ... DrawingBuffer::BeginDestruction <- WebGLLoseContext::loseContext           (demo 05)
  159:     ... AnimationHost::DetachAnimationTimeline <- Document::Shutdown <- LocalFrame::DetachImpl   (demo 02)""",
  markup=gl_cards,
  buttons=[('crash', 'crash', 'Crash: lose all + remove half, inside paint'),
           ('control', 'control', 'Control: same, after setTimeout(0)')],
  helpers_extra=GL_HELPER,
  script="""const canvases = [0, 1, 2, 3].map((i) => document.getElementById(`gl-${i}`));
const contexts = canvases.map(renderGL);

function loseAllAndRemoveHalf() {
  canvases.forEach((canvas, i) => {
    log(`loseContext() on #${canvas.id}` + (i % 2 ? ' and removing it (with its iframe)' : ''));
    // ⚠️ THIS IS WHERE IT BREAKS on 157/158 (inside the commit): loseContext() clears a cc::TextureLayer.
    contexts[i].getExtension('WEBGL_lose_context').loseContext();
    // ⚠️ THIS IS WHERE IT BREAKS on 159 (inside the commit): removing the canvas detaches its iframe child.
    if (i % 2) canvas.remove();
  });
}

onButton('crash', () => {
  onNextPaint(canvases[0], loseAllAndRemoveHalf);
});

onButton('control', () => {
  onNextPaint(canvases[0], () => setTimeout(loseAllAndRemoveHalf, 0));
});""")

# ---------------------------------------------------------------------------------------------
INNER_DOC = ("<body style='margin:6px;font:13px system-ui;background:#f1f8e9'>"
             "Framed page. <div id='wrap' style='display:inline-block'>"
             "<canvas id='inner' content='drawable' width='170' height='60' style='border:1px solid #8886;vertical-align:middle'>"
             "<div drawable style='width:160px;background:#cfe8ff;padding:4px'>Inner drawable <button>btn</button></div>"
             "</canvas></div>"
             "<script>const c=document.getElementById('inner'),x=c.getContext('2d');"
             "c.onpaint=()=>{x.reset();const e=c.firstElementChild;x.drawElementImage(e,0,0,e.offsetWidth,e.offsetHeight)};"
             "c.requestPaint();</script></body>")
demo(slug='07-opacity-in-drawn-iframe',
  title='opacity < 1 around a drawable canvas inside an iframe that is itself drawn into a canvas',
  states=['x', 'ok', 'ok', 'ok', 'ok'],
  comment="""    The outer page draws a same-origin iframe into a canvas with drawElementImage(). The framed page
    contains <div id="wrap"><canvas content="drawable">…</canvas></div>. Setting opacity < 1 on #wrap
    gives the inner canvas an opacity effect node inside the OUTER drawable canvas subtree, which is
    given its own compositor layer.
    CHECK: paint_artifact_compositor.cc:1307 (157)  Check failed: !effect.IsInDrawableCanvasSubtree().
    Same CHECK as demo 01. Crashes only in 157; fixed in 158. visibility:hidden never crashed.""",
  description="""<p>The outer canvas draws an iframe. Inside that iframe is another drawable canvas. Setting <code>opacity: .5</code> on the box around the inner canvas creates an opacity effect inside the outer drawable subtree. That effect gets its own compositor layer and hits the same <code>CHECK(!effect.IsInDrawableCanvasSubtree())</code> as demo 01.</p>
<p><b>Crashes only in 157; fixed in 158.</b> Kept as a regression check.</p>""",
  stack="""FATAL: paint_artifact_compositor.cc:1307  Check failed: !effect.IsInDrawableCanvasSubtree().
  blink::PaintArtifactCompositor::Update()
  blink::LocalFrameView::PushPaintArtifactToCompositor()
  blink::LocalFrameView::RunPaintLifecyclePhase()""",
  markup=f"""  <canvas id="outer" content="drawable" width="320" height="110">
    <iframe id="frame" drawable width="300" height="90" srcdoc="{html.escape(INNER_DOC)}"></iframe>
  </canvas>""",
  buttons=[('crash', 'crash', 'Crash: opacity .5 around the inner canvas'),
           ('control', 'control', 'Control: visibility: hidden instead')],
  script="""const outer = document.getElementById('outer');
const frame = document.getElementById('frame');
render2d(outer);   // the outer canvas draws the whole iframe

// The box around the inner drawable canvas, inside the framed document.
const innerWrap = () => frame.contentDocument.getElementById('wrap');

onButton('crash', () => {
  log('opacity: .5 on the box around the inner drawable canvas');
  // ⚠️ THIS IS WHERE IT BREAKS (157): the opacity effect gets its own layer inside the outer drawable
  // subtree; the next frame CHECK-fails in PaintArtifactCompositor::Update().
  innerWrap().style.opacity = '0.5';
  outer.requestPaint();
});

onButton('control', () => {
  log('visibility: hidden on the same box');
  innerWrap().style.visibility = 'hidden';
  outer.requestPaint();
});""")

# ---------------------------------------------------------------------------------------------
LOST_COUNTER = '<p class="note">contextlost events so far: <output id="lost-count">0</output></p>'
demo(slug='08-android-willreadfrequently-context-loss',
  title='[Android only] drawElementImage() into a willReadFrequently canvas loses every 2D context',
  states=['na', 'na', 'na', 'na', 'na'],
  comment="""    NOT a renderer crash, and NOT reproducible on desktop Linux (software or SwiftShader).
    Reported by Paul Kinlan on Chrome 159 / Android 10: after one drawElementImage() into a
    <canvas content=drawable> made with getContext('2d', {willReadFrequently: true}), every 2D context
    on the page (including unrelated plain canvases) fires contextlost, then again about every 500 ms.
    A second getImageData() on an accelerated drawable canvas (which switches it to CPU after
    kFallbackToCPUAfterReadbacks = 2) was reported to do the same.
    Source hypothesis (unverified): canvas_rendering_context_2d.cc:991-995 forces content=drawable
    canvases onto the SharedImage path even for CPU raster; a failure on that rarely used mappable
    SharedImage backing loses SharedGpuContext, which every 2D canvas shares. The ~500 ms period
    matches kTryRestoreContextInterval = 500ms (base_rendering_context_2d.h). Needs chrome://gpu + a GPU log.
    Why the willReadFrequently canvas is drawn on a click and not on load: the context options are the
    trigger, and a canvas keeps the options of its first getContext() call.""",
  description="""<p><b>Android only; not a renderer crash.</b> On Chrome 159 for Android, Paul saw the following after a single <code>drawElementImage()</code> into a drawable canvas created with <code>willReadFrequently: true</code>: <b>every</b> 2D canvas on the page, including unrelated plain ones, fires <code>contextlost</code>, then does so again about every 500 ms. Repeated <code>getImageData()</code> on a drawable canvas is reported to do the same.</p>
<p>It doesn't reproduce on desktop Linux. Hypothesis from the source, unverified: drawable canvases are forced onto a SharedImage backing even for CPU raster. If that fails, the shared GPU context is lost, and the 500 ms restore interval explains the repeat. Run this on a phone and collect <code>chrome://gpu</code>.</p>
<p class="note">The scene loads with a normal drawable canvas and a plain canvas. The <code>willReadFrequently</code> canvas is drawn only when you press the button, because its context options are the trigger.</p>""",
  stack="""(no crash) Expected on affected devices:
  contextlost on the drawable canvases AND on the unrelated plain canvas, repeating every ~500 ms.
  Desktop Linux 157-161: no loss.""",
  markup=f"""  <div class="note">Normal drawable canvas:<br>
    <canvas id="normal" content="drawable" width="300" height="110">{card('Normal 2D context')}</canvas></div>
  <div class="note">willReadFrequently canvas (drawn on click):<br>
    <canvas id="frequent" content="drawable" width="300" height="110">{card('willReadFrequently context')}</canvas></div>
  <div class="note">Plain canvas, not drawable:<br><canvas id="plain" width="120" height="60"></canvas></div>
  {LOST_COUNTER}""",
  buttons=[('frequent', 'crash', 'Run: draw into the willReadFrequently canvas'),
           ('reads', 'crash', 'Run: getImageData() ×10 on the normal canvas')],
  script="""const normal = document.getElementById('normal');
const frequent = document.getElementById('frequent');
const plain = document.getElementById('plain');
const lostCount = document.getElementById('lost-count');

const normalCtx = render2d(normal);
const plainCtx = plain.getContext('2d');
plainCtx.fillStyle = '#7e57c2';
plainCtx.fillRect(0, 0, plain.width, plain.height);

// Count context losses on every canvas, including the unrelated plain one.
for (const canvas of [normal, frequent, plain]) {
  canvas.addEventListener('contextlost', () => { lostCount.value = Number(lostCount.value) + 1; log(`contextlost on #${canvas.id}`); });
  canvas.addEventListener('contextrestored', () => log(`contextrestored on #${canvas.id}`));
}

onButton('frequent', async () => {
  log('getContext("2d", { willReadFrequently: true }) + drawElementImage()');
  // ⚠️ THIS IS WHERE IT BREAKS (Android): drawing into the CPU-backed (willReadFrequently) drawable canvas
  // loses every 2D context on the page, then again about every 500 ms.
  render2d(frequent, frequent.getContext('2d', { willReadFrequently: true }));
  await sleep(3000);
  log(`contextlost events after 3 s: ${lostCount.value}`);
});

onButton('reads', async () => {
  for (let i = 1; i <= 10; i++) {
    // ⚠️ THIS IS WHERE IT BREAKS (Android): from the 2nd read the canvas falls back to CPU, which is reported
    // to lose every 2D context on the page.
    const pixel = normalCtx.getImageData(20, 20, 1, 1).data;
    log(`read ${i}: rgba(${pixel.join(',')})`);
    await sleep(300);
  }
  log(`contextlost events: ${lostCount.value}`);
});""")

# ---------------------------------------------------------------------------------------------
demo(slug='09-android-float16-readback-context-loss',
  title='[Android only] float16 getImageData() on a drawable float16 canvas loses float16 contexts',
  states=['na', 'na', 'na', 'na', 'na'],
  comment="""    NOT a renderer crash, and NOT reproducible on desktop Linux.
    Reported by Paul Kinlan on Chrome 159 / Android (/hdr-glow/): a drawable 2D canvas with
    {colorType: 'float16', colorSpace: 'display-p3'} that draws elements with CSS colours above 1.0;
    ctx.getImageData(x, y, 1, 1, {pixelFormat: 'rgba-float16'}) loses every float16 2D context on the
    page shortly after each read. Not isolated yet; probably the same family as demo 08
    (SharedImage-backed drawable canvas + readback on the shared GPU context).""",
  description="""<p><b>Android only; not a renderer crash.</b> A drawable float16 / Display P3 2D canvas draws an element whose CSS colour is above 1.0. It then reads pixels with <code>getImageData(..., {pixelFormat: 'rgba-float16'})</code>. On Chrome 159 for Android, every float16 2D context on the page was lost shortly after each read.</p>
<p>It hasn't been isolated, and it doesn't reproduce on desktop: values read back correctly as <code>1.50, 0.20, 0.20</code>. It's probably in the same family as demo 08. The canvas renders on load, which is the "no readback" control.</p>""",
  stack="""(no crash) Expected on affected devices: contextlost on float16 canvases after each read.
  Desktop Linux 157-161: reads return 1.50,0.20,0.20,1.00 with no loss.""",
  markup=f"""  <canvas id="hdr" content="drawable" width="300" height="110">
    <div class="card" drawable style="background: color(display-p3 1.5 0.2 0.2); color: #fff">
      <b>HDR child</b>: background is display-p3 1.5 0.2 0.2<br>
      <button class="counter">Clicked 0 times</button>
    </div>
  </canvas>
  {LOST_COUNTER}""",
  buttons=[('read', 'crash', 'Run: four float16 getImageData() reads')],
  script="""const canvas = document.getElementById('hdr');
const lostCount = document.getElementById('lost-count');
canvas.addEventListener('contextlost', () => { lostCount.value = Number(lostCount.value) + 1; log('contextlost on #hdr'); });

let ctx = null;
try {
  ctx = render2d(canvas, canvas.getContext('2d', { colorType: 'float16', colorSpace: 'display-p3' }));
} catch (error) {
  log(`float16 2D context not supported: ${error.message}`);
}

onButton('read', async () => {
  for (let i = 1; i <= 4; i++) {
    // ⚠️ THIS IS WHERE IT BREAKS (Android): a float16 readback of the drawable float16 canvas is reported to
    // lose every float16 2D context on the page.
    const data = ctx.getImageData(10, 10, 1, 1, { pixelFormat: 'rgba-float16' }).data;
    log(`read ${i}: ${Array.from(data, (v) => v.toFixed(2)).join(', ')}`);
    await sleep(700);
  }
  log(`contextlost events: ${lostCount.value}`);
});""")

# ---------------------------------------------------------------------------------------------
def cells(states):
    label = {'x': ('x', 'crash'), 'ok': ('ok', 'ok'), 'na': ('na', 'n/a')}
    return ''.join(f'<td class="{label[s][0]}">{label[s][1]}</td>' for s in states)

def status(states):
    crashing = ', '.join(v for v, s in zip(V, states) if s == 'x')
    if all(s == 'na' for s in states):
        return 'Android only (not reproducible on desktop)', '#6a1b9a', 'Not reproduced on desktop Linux 157-161; reported on Chrome 159 for Android.'
    if states[-1] == 'x':
        return 'OPEN: crashes 157 to 161', '#c62828', f'Crashes on {crashing}. Still crashes on the 161.0.8201.0 tip snapshot.'
    fixed = next(v for v, s in zip(V, states) if s == 'ok')
    return f'Fixed in {fixed} (crashes {crashing})', '#ef6c00', f'Crashes on {crashing}; does not crash from {fixed}.'

for d in DEMOS:
    badge, bg, status_line = status(d['states'])
    buttons = ''.join(f'<button id="{bid}" class="{kind}">{html.escape(text)}</button>' for bid, kind, text in d['buttons'])
    page = PAGE
    for key, value in {
        'TITLE': html.escape(d['title']), 'COMMENT': d['comment'], 'STATUS': status_line, 'BADGE': badge,
        'BADGE_BG': bg, 'DESCRIPTION': d['description'], 'CELLS': cells(d['states']), 'STACK': html.escape(d['stack']),
        'MARKUP': d['markup'], 'BUTTONS': buttons, 'HELPERS': HELPERS + d.get('helpers_extra', ''), 'SCRIPT': d['script'],
    }.items():
        page = page.replace(f'%%{key}%%', value)
    open(os.path.join(OUT, d['slug'] + '.html'), 'w').write(page)
    d['badge'], d['bg'] = badge, bg

rows = ''.join(f'<tr><td><a href="{d["slug"]}.html">{html.escape(d["title"])}</a></td>'
               f'<td><span style="background:{d["bg"]};color:#fff;padding:1px 6px;border-radius:5px">{d["badge"]}</span></td>'
               f'{cells(d["states"])}</tr>' for d in DEMOS)
index = f"""<!doctype html>
<!--
  HTML-in-Canvas crash demos, Chrome 157-161. One standalone page per crash. Each page renders an
  interactive canvas scene on load; its buttons trigger the crash. The comment at the top of each
  page explains exactly what crashes (CHECK, stack, root cause, versions), and the breaking line in
  the script is marked "THIS IS WHERE IT BREAKS".
  Source of the cases: Paul Kinlan's html-in-canvas.page /crashes/ catalogue, re-tested and reduced.
-->
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>HTML-in-Canvas crash demos (157-161)</title>
<style>body{{font:15px/1.5 system-ui,sans-serif;margin:20px auto;max-width:1000px;padding:0 16px}} table{{border-collapse:collapse}} td,th{{border:1px solid #8886;padding:4px 8px}} td.x{{background:#c62828;color:#fff;text-align:center}} td.ok{{background:#2e7d32;color:#fff;text-align:center}} td.na{{background:#777;color:#fff;text-align:center}} code{{font:13px ui-monospace,monospace}}</style>
<h1>HTML-in-Canvas crash demos: Chrome 157–161</h1>
<p>Each page renders an interactive canvas scene on load; its buttons trigger one crash or context loss. Crash buttons (red) kill the renderer on affected versions; control buttons (green) should never crash. Add <code>?autorun=crash</code> to a URL to press the crash button on load. In each page's script, the breaking line is marked <code>THIS IS WHERE IT BREAKS</code>. Results were measured with Chrome for Testing on Linux on 2026-12-04.</p>
<p><b>Two root causes</b> explain every crash:</p>
<ol>
<li><b>Script in <code>paint</code> runs inside the compositor commit</b> (demos 02 to 06). The <code>paint</code> event, and microtasks queued from it, are dispatched from <code>LayerTreeHost::WillCommit</code>. Anything that waits for the commit hits <code>CHECK(!inside_will_commit_)</code>.</li>
<li><b>Extra compositor layers inside a drawable canvas subtree</b> (demos 01 and 07). <code>CHECK(!effect.IsInDrawableCanvasSubtree())</code> fires in <code>PaintArtifactCompositor</code>.</li>
</ol>
<p>WebGL demos on 159+ need a GPU, or Chrome started with <code>--enable-unsafe-swiftshader</code>. The HTML-in-Canvas API is on by default from 157.</p>
<table><tr><th>Demo</th><th>Status</th><th>157</th><th>158</th><th>159</th><th>160</th><th>161</th></tr>{rows}</table>
</html>
"""
open(os.path.join(OUT, 'index.html'), 'w').write(index)
json.dump([{'slug': d['slug'], 'buttons': [b for b, _, _ in d['buttons']], 'states': d['states']} for d in DEMOS],
          open(os.path.join(OUT, 'demos.json'), 'w'), indent=1)
print('wrote', len(DEMOS), 'demos to', OUT)
