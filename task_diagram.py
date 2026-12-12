"""Deterministic, dependency-free SVG renderer for workflow task graphs."""

from collections import defaultdict, deque
from html import escape
import json
import re


MAX_NODES = 60
NODE_WIDTH = 240
NODE_HEIGHT = 96
DEPTH_GAP = {True: 55, False: 62}


def validate(spec):
    """Validate a task graph, raising ValueError with a useful explanation."""
    if not isinstance(spec, dict):
        raise ValueError("spec must be an object")
    nodes = spec.get("nodes")
    edges = spec.get("edges", [])
    if not isinstance(nodes, list) or not isinstance(edges, list):
        raise ValueError("nodes and edges must be lists")
    if not nodes:
        raise ValueError("graph must contain at least one node")
    if len(nodes) > MAX_NODES:
        raise ValueError(f"graph exceeds the {MAX_NODES}-node limit")
    title = spec.get("title", "Workflow task diagram")
    if not isinstance(title, str) or not title.strip() or len(title) > 200:
        raise ValueError("title must be a non-empty string of at most 200 characters")
    ids = set()
    for node in nodes:
        if not isinstance(node, dict):
            raise ValueError("each node must be an object")
        node_id = node.get("id")
        if not isinstance(node_id, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", node_id):
            raise ValueError("node ids must match [a-z][a-z0-9_-]{0,63}")
        label = node.get("label", node_id)
        if not isinstance(label, str) or not label.strip() or len(label) > 120:
            raise ValueError("node labels must be non-empty strings of at most 120 characters")
        if node_id in ids:
            raise ValueError(f"duplicate node id: {node_id}")
        ids.add(node_id)
    adjacency = defaultdict(list)
    indegree = {node_id: 0 for node_id in ids}
    for edge in edges:
        if not isinstance(edge, dict):
            raise ValueError("each edge must be an object")
        source, target = edge.get("from"), edge.get("to")
        if not isinstance(source, str) or not isinstance(target, str) or source not in ids or target not in ids:
            raise ValueError(f"edge references unknown node: {source!r} -> {target!r}")
        if "rework" in edge and not isinstance(edge["rework"], bool):
            raise ValueError("edge rework must be a boolean")
        if source == target and not edge.get("rework", False):
            raise ValueError("self dependency must be marked rework")
        if not edge.get("rework", False):
            adjacency[source].append(target)
            indegree[target] += 1
    queue = deque(node_id for node_id in ids if indegree[node_id] == 0)
    visited = 0
    while queue:
        node_id = queue.popleft()
        visited += 1
        for target in adjacency[node_id]:
            indegree[target] -= 1
            if indegree[target] == 0:
                queue.append(target)
    if visited != len(ids):
        raise ValueError("dependency cycle detected; only rework edges may cycle")
    return True


def _text(value):
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        value = json.dumps(value, sort_keys=True, ensure_ascii=False)
    return str(value)



def _layers(nodes, edges):
    """Stable longest-prerequisite ranks; rework never changes rank."""
    deps = defaultdict(list)
    indegree = {node["id"]: 0 for node in nodes}
    for edge in edges:
        if not edge.get("rework", False):
            deps[edge["from"]].append(edge["to"])
            indegree[edge["to"]] += 1
    rank = {node_id: 0 for node_id, degree in indegree.items() if degree == 0}
    queue = deque(rank)
    while queue:
        current = queue.popleft()
        for target in deps[current]:
            rank[target] = max(rank.get(target, 0), rank[current] + 1)
            indegree[target] -= 1
            if indegree[target] == 0:
                queue.append(target)
    layers = defaultdict(list)
    for node in nodes:
        layers[rank[node["id"]]].append(node["id"])
    return layers, rank


def _layout(layers, vertical):
    # A compact start inset preserves the visible working rows on a short display.
    pad_x, pad_y = (40, 20) if vertical else (20, 40)
    count = max(map(len, layers.values()))
    ranks = len(layers)
    cols, rows = (count, ranks) if vertical else (ranks, count)
    x_gap, y_gap = (40, DEPTH_GAP[True]) if vertical else (DEPTH_GAP[False], 38)
    width = pad_x * 2 + cols * NODE_WIDTH + (cols - 1) * x_gap
    height = pad_y * 2 + rows * NODE_HEIGHT + (rows - 1) * y_gap
    positions = {}
    for rank, layer in layers.items():
        outer = (count - len(layer)) / 2
        for slot, node_id in enumerate(layer):
            col, row = (slot + outer, rank) if vertical else (rank, slot + outer)
            positions[node_id] = (pad_x + col * (NODE_WIDTH + x_gap), pad_y + row * (NODE_HEIGHT + y_gap))
    return width, height, positions


def _path(source, target, vertical, rail=None, start_offset=0, end_offset=0, gap=0):
    x1, y1 = source
    x2, y2 = target
    if vertical:
        sx, sy = x1 + NODE_WIDTH / 2 + start_offset, y1 + NODE_HEIGHT
        tx, ty = x2 + NODE_WIDTH / 2 + end_offset, y2 - gap
        if rail is not None:
            if not gap:
                return f"M {sx} {sy} V {sy + 14} H {rail} V {ty - 14} H {tx} V {ty}"
            return _rounded([(sx, sy), (sx, sy + 18), (rail, sy + 18), (rail, ty - 12), (tx, ty - 12), (tx, ty)])
        bend = (sy + ty) / 2
        return f"M {sx} {sy} C {sx} {bend}, {tx} {bend}, {tx} {ty}"
    sx, sy = x1 + NODE_WIDTH, y1 + NODE_HEIGHT / 2 + start_offset
    tx, ty = x2 - gap, y2 + NODE_HEIGHT / 2 + end_offset
    if rail is not None:
        if not gap:
            return f"M {sx} {sy} H {sx + 14} V {rail} H {tx - 14} V {ty} H {tx}"
        return _rounded([(sx, sy), (sx + 18, sy), (sx + 18, rail), (tx - 12, rail), (tx - 12, ty), (tx, ty)])
    bend = (sx + tx) / 2
    return f"M {sx} {sy} C {bend} {sy}, {bend} {ty}, {tx} {ty}"


def _rounded(points, radius=12):
    """Give orthogonal return rails small rounded bends."""
    def nearer(here, other, radius):
        dx, dy = other[0] - here[0], other[1] - here[1]
        length = abs(dx) + abs(dy)
        step = min(radius, length / 2) / length if length else 0
        return here[0] + dx * step, here[1] + dy * step

    path = [f"M {points[0][0]} {points[0][1]}"]
    for before, point, after in zip(points, points[1:], points[2:]):
        incoming, outgoing = nearer(point, before, radius), nearer(point, after, radius)
        path.append(f"L {incoming[0]} {incoming[1]} Q {point[0]} {point[1]} {outgoing[0]} {outgoing[1]}")
    path.append(f"L {points[-1][0]} {points[-1][1]}")
    return " ".join(path)


def _port_offsets(edges, positions, vertical):
    """Spread shared connector endpoints in the order of the opposite cards."""
    sources, targets = defaultdict(list), defaultdict(list)
    axis = 0 if vertical else 1
    for i, edge in enumerate(edges):
        if edge.get("rework"):
            continue  # Returns use a separate port and never bias forward connectors.
        sources[edge["from"]].append((positions[edge["to"]][axis], i))
        targets[edge["to"]].append((positions[edge["from"]][axis], i))
    out, enter = {}, {}
    for groups, result in ((sources, out), (targets, enter)):
        for neighbors in groups.values():
            count = len(neighbors)
            spread = min(80 if vertical else 44, (NODE_WIDTH - 56 if vertical else NODE_HEIGHT - 36) / max(1, count - 1))
            for n, (_, i) in enumerate(sorted(neighbors)):
                result[i] = (n - (count - 1) / 2) * spread
    return out, enter


def _route(edge, index, positions, vertical, start, end, rail):
    """Route across/along coordinates so turning the page also turns the ports."""
    a, b = edge["from"], edge["to"]
    breadth, depth = (NODE_WIDTH, NODE_HEIGHT) if vertical else (NODE_HEIGHT, NODE_WIDTH)
    gap = DEPTH_GAP[vertical]
    boxes = {k: (x, y) if vertical else (y, x) for k, (x, y) in positions.items()}
    ca, da = boxes[a]
    cb, db = boxes[b]
    a_mid, b_mid = ca + breadth / 2, cb + breadth / 2
    def path(points, radius=14):
        return _rounded(points if vertical else [(y, x) for x, y in points], radius)

    if edge.get("rework") and db < da:
        # Drop into an empty inter-column gutter between the two fan-in ports.
        # A return comes back into the trailing face, not across the input.
        between = [(c, d) for c, d in boxes.values() if db < d < da]
        corridor = all(a_mid < c-12 or a_mid > c+breadth+12 for c, _ in between)
        if between and corridor and abs(a_mid - b_mid) <= breadth / 2 + 24:
            shoulder = db + depth + round(gap * .74)
            return path([(a_mid, da), (a_mid, shoulder), (b_mid, shoulder),
                         (b_mid, db + depth + 5)], 13)

        # When both cards face the same outside margin, use their side faces.
        left = rail < min(ca, cb)
        if all((c >= (ca if d == da else cb) if left else c <= (ca if d == da else cb))
               for c, d in boxes.values() if d in (da, db)):
            side = 0 if left else breadth
            return path([(ca + side, da + depth / 2), (rail, da + depth / 2),
                         (rail, db + depth / 2), (cb + side + (-5 if left else 5), db + depth / 2)], 18)

    if rail is not None:
        return _path(positions[a], positions[b], vertical, rail, start.get(index,0), end.get(index,0), 5)
    u, v = a_mid + start[index], b_mid + end[index]
    f, t = da + depth, db - 5
    if a_mid == b_mid:
        if not start[index]:
            u = v
        elif not end[index]:
            v = u
    if u == v:
        return path([(u,f), (v,t)])
    # Outer fan branches turn first; the inward ones turn below them. This
    # avoids long, nearly parallel curves that appear to join at each end.
    pitch = breadth + (40 if vertical else 38)
    displacement = abs(a_mid - b_mid)
    fraction = .47
    if displacement > 1.1 * pitch:
        fraction = .33 if abs(start[index]) >= abs(end[index]) else .67
    elif displacement <= .6 * pitch:
        fraction = .64 if abs(start[index]) > abs(end[index]) else .36
    shoulder = round(f + (t - f) * fraction, 2)
    return path([(u, f), (u, shoulder), (v, shoulder), (v, t)], 16)


def render(spec):
    """Return a standalone HTML graph, with two layouts and a native scroll camera."""
    validate(spec)
    nodes, edges = spec["nodes"], spec.get("edges", [])
    layers, ranks = _layers(nodes, edges)
    vw, vh, vertical = _layout(layers, True)
    hw, hh, horizontal = _layout(layers, False)

    def e(value):
        return escape(_text(value), quote=True)

    parts = []
    v_start, v_end = _port_offsets(edges, vertical, True)
    h_start, h_end = _port_offsets(edges, horizontal, False)
    for index, edge in enumerate(edges):
        fr, to = edge["from"], edge["to"]
        rework = edge.get("rework", False)
        offset = 12 + (index % 4) * 3
        long = ranks[to] - ranks[fr] > 1
        left = (vertical[fr][0] + vertical[to][0] + NODE_WIDTH) / 2 <= vw / 2
        v_rail, h_rail = ((offset, offset) if left else (vw - offset, hh - offset)) if (rework or long) else (None, None)
        v_path = _route(edge, index, vertical, True, v_start, v_end, v_rail)
        h_path = _route(edge, index, horizontal, False, h_start, h_end, h_rail)
        kind = "rework" if rework else "dependency"
        parts.append(f'<path d="{v_path}" data-horizontal="{h_path}" data-vertical="{v_path}" '
                     f'data-from="{e(fr)}" data-to="{e(to)}" class="edge {kind}" marker-end="url(#{kind}-arrow)"/>')
    for node in nodes:
        node_id = node["id"]
        x, y = vertical[node_id]
        hx, hy = horizontal[node_id]
        label = _text(node.get("label", node_id))
        context = " · ".join(
            f"{key.replace('_', ' ')}: {_text(node[key])}"
            for key in ("lane", "human_step", "output", "checks")
            if node.get(key) not in (None, "", [], {})
        )
        parts.append(
            f'<g id="node-{e(node_id)}" data-node-id="{e(node_id)}" data-node-label="{e(label)}" data-detail="{e(context)}" '
            f'data-vertical="translate({x} {y})" data-horizontal="translate({hx} {hy})" transform="translate({x} {y})">'
            f'<title>{e(label)}</title>'
            f'<rect x="0" y="0" width="{NODE_WIDTH}" height="{NODE_HEIGHT}" rx="12"/>'
            f'<text data-node-label="{e(label)}" x="{NODE_WIDTH/2}" y="44" text-anchor="middle" fill="#edf4ff" font-size="16" font-weight="650">{e(label)}</text>'
            f'<text data-detail="context" x="16" y="66" fill="#aabbd1" font-size="12">{e(context)}</text>'
            '</g>'
        )
    title = e(spec.get("title", "Workflow task diagram"))
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {vw} {vh}" role="group" aria-label="{title}"
               data-vertical-size="{vw} {vh}" data-horizontal-size="{hw} {hh}">
<defs>
<marker id="dependency-arrow" markerUnits="userSpaceOnUse" viewBox="0 0 8 8" markerWidth="8" markerHeight="8" refX="8" refY="4" orient="auto"><path d="M0 0 L8 4 L0 8 L1.9 4 Z" fill="#849eb8"/></marker>
<marker id="focus-arrow" markerUnits="userSpaceOnUse" viewBox="0 0 8 8" markerWidth="8" markerHeight="8" refX="8" refY="4" orient="auto"><path d="M0 0 L8 4 L0 8 L1.9 4 Z" fill="#82d7e7"/></marker>
<marker id="rework-arrow" markerUnits="userSpaceOnUse" viewBox="0 0 8 8" markerWidth="8" markerHeight="8" refX="8" refY="4" orient="auto"><path d="M0 0 L8 4 L0 8 L1.9 4 Z" fill="#dda962"/></marker>
<clipPath id="node-copy"><rect x="12" y="4" width="{NODE_WIDTH - 24}" height="{NODE_HEIGHT - 8}" rx="4"/></clipPath>
</defs>
<g id="viewport">{''.join(parts)}</g></svg>'''
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title>
<style>{_STYLE}</style></head><body><div class="diagram-container" role="region" aria-label="Scrollable workflow chart" aria-describedby="diagram-help" tabindex="0"><div class="canvas">{svg}</div></div>
<p id="diagram-help" hidden>Scroll or use arrow keys to pan. Plus and minus zoom, F fits the chart, and 0 resets it.</p>
<script>{_CAMERA}</script></body></html>'''


_STYLE = """
:root{color-scheme:dark;background:#0a101d;color:#e6edf5;font:14px system-ui,sans-serif}
body{margin:0}
.diagram-container{position:absolute;inset:0;overflow:auto;overscroll-behavior:contain;touch-action:manipulation;outline-offset:-2px}
/* Keep one visible native rail while both axes retain native scrolling. */
.diagram-container::-webkit-scrollbar{width:12px;height:12px}
.diagram-container[data-primary="vertical"]::-webkit-scrollbar:horizontal{height:0;display:none}
.diagram-container[data-primary="horizontal"]::-webkit-scrollbar:vertical{width:0;display:none}
.diagram-container::-webkit-scrollbar-track{background:#0a101d}
.diagram-container::-webkit-scrollbar-thumb{background:#51647e;border:2px solid #0a101d;border-radius:8px}
.diagram-container:focus-visible{outline:2px solid #4de0bb}
.canvas{position:relative;overflow:hidden;background:radial-gradient(circle at 1px 1px,#22344b .85px,transparent 1.4px) 0 0 / 24px 24px}
.canvas svg{position:absolute;display:block;user-select:none}
.edge{fill:none;stroke:#809ab7;stroke-width:1.7;stroke-linejoin:round;stroke-linecap:round;pointer-events:none}
.edge.rework{stroke:#dda962;stroke-width:1.6;stroke-dasharray:5 5}
[data-node-id]>rect{fill:#142033;stroke:#647a97;stroke-width:2}
[data-node-id]>text,[data-node-id]>.live-agent-label{clip-path:url(#node-copy)}
[data-node-id]:focus{outline:none}
[data-node-id]:focus-visible>rect{stroke:#4de0bb!important;stroke-width:4px!important}
.dragging,.dragging [data-node-id]{cursor:grabbing!important}
"""


_CAMERA = """
(() => {
  const scroll = document.querySelector('.diagram-container');
  const canvas = document.querySelector('.canvas');
  const svg = document.querySelector('svg');
  const pieces = svg.querySelectorAll('[data-vertical][data-horizontal]');
  let direction = 'vertical', mode = 'overview', scale = 1;
  let width, height, left = 0, top = 0, measuredWidth, measuredHeight, drag = null;
  const clamp = value => Math.max(0.008, Math.min(4, value));
  function secondary() {
    const horizontal = direction === 'vertical';
    const position = horizontal ? scroll.scrollLeft : scroll.scrollTop;
    const extent = horizontal ? scroll.clientWidth : scroll.clientHeight;
    const limit = (horizontal ? scroll.scrollWidth : scroll.scrollHeight) - extent;
    return {horizontal, before:position > 1, after:position < limit - 1, overflow:limit > 2};
  }
  const state = () => ({scale, direction, mode, x: scroll.scrollLeft, y: scroll.scrollTop, secondary:secondary()});
  const notify = () => {
    window.dispatchEvent(new CustomEvent('workflow-camera-change'));
    return state();
  };

  function layout(at, point) {
    // Size the native scroll area, not the iframe. Space for native scrollbars
    // is measured after sizing, so classic and overlay bars both work.
    measuredWidth = scroll.offsetWidth;
    measuredHeight = scroll.offsetHeight;
    const w = width * scale, h = height * scale;
    canvas.style.width = Math.max(measuredWidth, w) + 'px';
    canvas.style.height = Math.max(measuredHeight, h) + 'px';
    // The first pass uses full dimensions so shrinking can remove stale bars.
    // When either bar is needed, use the remaining client dimensions.
    for (let pass = 0; pass < 2; pass++) {
      canvas.style.width = Math.max(scroll.clientWidth, w) + 'px';
      canvas.style.height = Math.max(scroll.clientHeight, h) + 'px';
    }
    left = Math.max(0, (scroll.clientWidth - w) / 2);
    top = Math.max(0, (scroll.clientHeight - h) / 2);
    Object.assign(svg.style, {left: left + 'px', top: top + 'px', width: w + 'px', height: h + 'px'});
    if (at && point) {
      scroll.scrollLeft = left + point.x * scale - at.x;
      scroll.scrollTop = top + point.y * scale - at.y;
    } else {
      scroll.scrollLeft = direction === 'vertical' ? Math.max(0, (w - scroll.clientWidth) / 2) : 0;
      scroll.scrollTop = direction === 'horizontal' ? Math.max(0, (h - scroll.clientHeight) / 2) : 0;
    }
  }

  const center = () => ({x: scroll.clientWidth / 2, y: scroll.clientHeight / 2});
  const graphPoint = point => ({
    x: (scroll.scrollLeft + point.x - left) / scale,
    y: (scroll.scrollTop + point.y - top) / scale
  });

  function overview() {
    mode = 'overview';
    const readableFit = (w, h) => Math.max(.78, Math.min(1, direction === 'vertical' ? w / width : h / height));
    scale = readableFit(scroll.offsetWidth, scroll.offsetHeight);
    layout();
    // Classic scrollbars take real space from the cross-axis. Size against
    // the resulting client box before exposing any real secondary overflow.
    const innerScale = readableFit(scroll.clientWidth, scroll.clientHeight);
    if (innerScale !== scale) { scale = innerScale; layout(); }
    return notify();
  }

  function fit() {
    mode = 'fit';
    scale = Math.min(4, Math.max(1, scroll.offsetWidth - 2) / width,
                    Math.max(1, scroll.offsetHeight - 2) / height);
    layout();
    return notify();
  }

  function reset() {
    mode = 'reset';
    scale = 1;
    layout();
    return notify();
  }

  function zoom(factor, at = center()) {
    const point = graphPoint(at);
    const next = clamp(scale * factor);
    if (next === scale) return state();
    mode = 'manual';
    scale = next;
    layout(at, point);
    return notify();
  }

  function setOrientation(next) {
    if (next !== 'vertical' && next !== 'horizontal') return state();
    if (direction === next && width) return state();
    direction = next;
    [width, height] = svg.dataset[direction + 'Size'].split(' ').map(Number);
    svg.dataset.direction = next;
    scroll.dataset.primary = next;
    svg.setAttribute('viewBox', [0, 0, width, height].join(' '));
    for (const piece of pieces)
      piece.setAttribute(piece.tagName === 'path' ? 'd' : 'transform', piece.dataset[next]);
    if (mode === 'fit') return fit();
    return overview();
  }

  window.Archify = window.Archify || {};
  function panSecondary(sign) {
    const info = secondary();
    if (!info.overflow || (sign < 0 ? !info.before : !info.after)) return state();
    if (mode === 'overview') mode = 'manual';
    if (info.horizontal) scroll.scrollLeft += sign * Math.max(50, scroll.clientWidth * .3);
    else scroll.scrollTop += sign * Math.max(50, scroll.clientHeight * .3);
    return notify();
  }
  window.Archify.view = {zoomIn: () => zoom(1.2), zoomOut: () => zoom(1 / 1.2), reset, fit, state, setOrientation, panSecondary};
  setOrientation(direction);
  new ResizeObserver(() => {
    if (measuredWidth === scroll.offsetWidth && measuredHeight === scroll.offsetHeight) return;
    if (mode === 'fit') return fit();
    if (mode === 'overview') return overview();
    if (mode === 'reset') return reset();
    const point = graphPoint({x: measuredWidth / 2, y: measuredHeight / 2});
    layout(center(), point);
    notify();
  }).observe(scroll, {box:'border-box'});

  scroll.addEventListener('scroll', notify, {passive:true});
  scroll.addEventListener('wheel', e => {
    const delta = e.deltaY * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? scroll.clientHeight : 1);
    if (e.ctrlKey || e.metaKey) {
      if (delta === 0 || !e.cancelable) return;
      e.preventDefault();
      zoom(Math.exp(-.002 * delta), {x: e.clientX, y: e.clientY});
      return;
    }
    if (mode === 'overview' && (e.deltaX || delta)) mode = 'manual';
    // Keep trackpad and touch movement native. A vertical mouse wheel follows
    // the reading direction in horizontal mode; Shift accesses its other axis.
    if (direction !== 'horizontal' || e.deltaX || !delta || !e.cancelable) return;
    if (e.shiftKey && scroll.scrollHeight > scroll.clientHeight + 2) {
      e.preventDefault();
      scroll.scrollTop += delta;
    } else if (!e.shiftKey && scroll.scrollWidth > scroll.clientWidth + 2) {
      e.preventDefault();
      scroll.scrollLeft += delta;
    }
  }, {passive:false});

  scroll.addEventListener('keydown', e => {
    if (e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented) return;
    let action;
    if (e.key === '+' || e.key === '=') action = window.Archify.view.zoomIn;
    else if (e.key === '-') action = window.Archify.view.zoomOut;
    else if (e.key === '0') action = reset;
    else if (e.key.toLowerCase() === 'f') action = fit;
    if (action) { e.preventDefault(); action(); }
    else if (mode === 'overview' && /^(Arrow|Page|Home|End)/.test(e.key)) mode = 'manual';
  });

  scroll.addEventListener('touchmove', () => {
    if (mode === 'overview') mode = 'manual';
  }, {passive:true});

  scroll.addEventListener('pointerdown', e => {
    // Touch and two-axis trackpad gestures remain native scrolling.
    if (!e.isPrimary || e.pointerType === 'touch' || e.button !== 0 || !canvas.contains(e.target) ||
        e.target.closest('[data-node-id]')) return;
    scroll.focus({preventScroll:true});
    drag = {id:e.pointerId, x:e.clientX, y:e.clientY, sx:scroll.scrollLeft, sy:scroll.scrollTop};
    scroll.setPointerCapture(e.pointerId);
    scroll.classList.add('dragging');
  });
  scroll.addEventListener('pointermove', e => {
    if (drag?.id !== e.pointerId) return;
    if (mode === 'overview') mode = 'manual';
    scroll.scrollLeft = drag.sx + drag.x - e.clientX;
    scroll.scrollTop = drag.sy + drag.y - e.clientY;
  });
  function endDrag(e) {
    if (drag?.id !== e.pointerId) return;
    drag = null;
    scroll.classList.remove('dragging');
  }
  for (const event of ['pointerup', 'pointercancel', 'lostpointercapture'])
    scroll.addEventListener(event, endDrag);
})();
"""
