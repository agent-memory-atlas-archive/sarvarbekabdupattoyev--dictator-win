"""A force-directed graph view (the memory graph, Obsidian style).

Nodes settle by a small d3-force-like simulation: springs along edges, repulsion between nodes, a weak pull to the
centre. It runs on a frame timer only while the layout is moving (alpha cools from 1 to ~0 in a few seconds, or while
a node is dragged) and stops by itself, so an idle graph costs nothing. numpy does the n² repulsion when installed
(600 nodes ≈ 4 ms a frame); without it a grid limits repulsion to nearby nodes.

Wheel zooms around the cursor, dragging the background pans, dragging a node moves it, hovering lights up a node and
its neighbours, a click selects (signal `selected`), a double click or Enter opens (`activated`). Keys: + / - zoom,
0 fits, arrows pan, Esc clears the selection. Labels fade in with zoom like Obsidian's (pages first, then notes).
With Windows animations off, the layout is settled before it is shown and the camera jumps instead of gliding.
"""
from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from PySide6.QtCore import QEasingCurve, QLineF, QPointF, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QKeyEvent, QMouseEvent, QPainter, QPen, QWheelEvent
from PySide6.QtWidgets import QWidget

from . import theme

try:
    import numpy as np
except ImportError:                       # the UI works without numpy, only a little slower on big graphs
    np = None  # type: ignore[assignment]

ALPHA_MIN = 0.003
ALPHA_DECAY = 0.03
VELOCITY_KEEP = 0.58
CHARGE = -42.0
CHARGE_RANGE = 420.0
GRAVITY = 0.035
DISTANCE = {"link": 48.0, "mention": 66.0, "tag": 58.0, "related": 86.0, "cooccur": 112.0, "deep": 60.0}
FRAME_MS = 16
QUIET_SLICE = 0.012       # seconds of layout per frame while settling unseen (reduced motion)
MIN_SCALE, MAX_SCALE = 0.12, 4.0
CAMERA_MS = 200                            # motion token: camera glides (fit, centre on a node)


@dataclass
class _Node:
    id: str
    type: str
    kind: str
    label: str
    radius: float
    color: QColor
    neighbours: set[int] = field(default_factory=set)


class _Simulation:
    """Positions and velocities of the visible nodes; one `tick()` moves them one step."""

    def __init__(self, xs: list[float], ys: list[float], edges: list[tuple[int, int, str]]):
        self.n = len(xs)
        self.alpha = 1.0
        self.target = 0.0
        self.fixed: dict[int, tuple[float, float]] = {}
        degree = [0] * self.n
        for a, b, _t in edges:
            degree[a] += 1
            degree[b] += 1
        self.edges = edges
        src = [a for a, _b, _t in edges]
        dst = [b for _a, b, _t in edges]
        dist = [DISTANCE.get(t, 60.0) for _a, _b, t in edges]
        strength = [1.0 / max(1, min(degree[a], degree[b])) for a, b, _t in edges]
        bias = [degree[a] / max(1, degree[a] + degree[b]) for a, b, _t in edges]
        if np is not None:
            self.x = np.asarray(xs, dtype=np.float64)
            self.y = np.asarray(ys, dtype=np.float64)
            self.vx = np.zeros(self.n)
            self.vy = np.zeros(self.n)
            self.src = np.asarray(src, dtype=np.int64)
            self.dst = np.asarray(dst, dtype=np.int64)
            self.dist = np.asarray(dist)
            self.strength = np.asarray(strength)
            self.bias = np.asarray(bias)
        else:
            self.x, self.y = list(xs), list(ys)
            self.vx, self.vy = [0.0] * self.n, [0.0] * self.n
            self.src, self.dst, self.dist, self.strength, self.bias = src, dst, dist, strength, bias

    @property
    def moving(self) -> bool:
        return self.alpha >= ALPHA_MIN or self.target > 0

    def positions(self) -> tuple[list[float], list[float]]:
        if np is not None:
            return self.x.tolist(), self.y.tolist()
        return self.x, self.y

    def place(self, i: int, x: float, y: float) -> None:
        self.x[i], self.y[i] = x, y
        self.vx[i] = self.vy[i] = 0.0

    def tick(self) -> None:
        self.alpha += (self.target - self.alpha) * ALPHA_DECAY
        if self.n == 0:
            return
        if np is not None:
            self._tick_numpy(self.alpha)
        else:
            self._tick_python(self.alpha)
        for i, (fx, fy) in self.fixed.items():
            self.place(i, fx, fy)

    def _tick_numpy(self, a: float) -> None:
        x, y, vx, vy = self.x, self.y, self.vx, self.vy
        if len(self.src):
            dx = x[self.dst] + vx[self.dst] - x[self.src] - vx[self.src]
            dy = y[self.dst] + vy[self.dst] - y[self.src] - vy[self.src]
            length = np.sqrt(dx * dx + dy * dy)
            length[length < 1e-6] = 1e-6
            k = (length - self.dist) / length * a * self.strength
            dx *= k
            dy *= k
            np.subtract.at(vx, self.dst, dx * self.bias)
            np.subtract.at(vy, self.dst, dy * self.bias)
            np.add.at(vx, self.src, dx * (1 - self.bias))
            np.add.at(vy, self.src, dy * (1 - self.bias))
        ddx = x[None, :] - x[:, None]
        ddy = y[None, :] - y[:, None]
        d2 = ddx * ddx + ddy * ddy
        np.maximum(d2, 1.0, out=d2)
        f = (CHARGE * a) / d2
        f[d2 > CHARGE_RANGE * CHARGE_RANGE] = 0.0
        vx += (ddx * f).sum(axis=1)
        vy += (ddy * f).sum(axis=1)
        vx -= x * GRAVITY * a
        vy -= y * GRAVITY * a
        vx *= VELOCITY_KEEP
        vy *= VELOCITY_KEEP
        x += vx
        y += vy

    def _tick_python(self, a: float) -> None:
        x, y, vx, vy = self.x, self.y, self.vx, self.vy
        for e in range(len(self.src)):
            s, t = self.src[e], self.dst[e]
            dx = x[t] + vx[t] - x[s] - vx[s]
            dy = y[t] + vy[t] - y[s] - vy[s]
            length = math.hypot(dx, dy) or 1e-6
            k = (length - self.dist[e]) / length * a * self.strength[e]
            dx, dy = dx * k, dy * k
            b = self.bias[e]
            vx[t] -= dx * b
            vy[t] -= dy * b
            vx[s] += dx * (1 - b)
            vy[s] += dy * (1 - b)
        cell = CHARGE_RANGE / 2
        grid: dict[tuple[int, int], list[int]] = {}
        for i in range(self.n):
            grid.setdefault((int(x[i] // cell), int(y[i] // cell)), []).append(i)
        for (cx, cy), members in grid.items():
            near = [j for gx in (cx - 1, cx, cx + 1) for gy in (cy - 1, cy, cy + 1) for j in grid.get((gx, gy), ())]
            for i in members:
                fx = fy = 0.0
                xi, yi = x[i], y[i]
                for j in near:
                    if j == i:
                        continue
                    dx, dy = x[j] - xi, y[j] - yi
                    d2 = max(1.0, dx * dx + dy * dy)
                    f = CHARGE * a / d2
                    fx += dx * f
                    fy += dy * f
                vx[i] += fx
                vy[i] += fy
        for i in range(self.n):
            vx[i] = (vx[i] - x[i] * GRAVITY * a) * VELOCITY_KEEP
            vy[i] = (vy[i] - y[i] * GRAVITY * a) * VELOCITY_KEEP
            x[i] += vx[i]
            y[i] += vy[i]


def node_color(node: dict) -> QColor:
    """Notes by kind (the avatar colours), pages in the accent, tags muted, deep memory in amber."""
    c = theme.current()
    kind, kind_type = node.get("kind", ""), node.get("type", "")
    by_kind = {"profile": "blue", "preference": "cyan", "person": "pink", "project": "violet", "routine": "orange",
               "fact": "green"}
    if kind_type == "page":
        return QColor(c.warn if kind == "deep" else c.accent)
    if kind_type == "tag":
        return QColor(c.muted)
    if kind_type == "deep":
        return QColor(c.warn)
    return QColor(theme.AVATAR_COLORS[by_kind.get(kind, "green")][1])


class GraphView(QWidget):
    selected = Signal(str)          # node id, "" when the selection is cleared
    activated = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setProperty("focusRing", True)             # app/focus.py sets focusVisible from the keyboard only
        self.setMinimumSize(320, 260)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.nodes: list[_Node] = []
        self.index: dict[str, int] = {}
        self.edges: list[tuple[int, int, str]] = []
        self.sim = _Simulation([], [], [])
        self.saved: dict[str, tuple[float, float]] = {}      # positions by node id, kept across data reloads
        self.scale = 1.0
        self.cam = QPointF(0, 0)                              # world point at the centre of the widget
        self.hover = -1
        self.chosen = -1
        self.query = ""
        self._press: QPointF | None = None
        self._drag = -1
        self._panning = False
        self._moved = False
        self._auto_fit = True
        self._quiet = False          # reduced motion: settle out of sight, a few ms per frame, and show it at rest
        self._sig: tuple = ()
        self._timer = QTimer(self, interval=FRAME_MS)
        self._timer.timeout.connect(self._frame)
        self._camera = QVariantAnimation(self, duration=CAMERA_MS, startValue=0.0, endValue=1.0,
                                         easingCurve=QEasingCurve.Type.OutCubic)
        self._camera.valueChanged.connect(self._camera_step)
        self._camera_from: tuple[QPointF, float] = (QPointF(), 1.0)
        self._camera_to: tuple[QPointF, float] = (QPointF(), 1.0)
        self._label_font = theme.font(8.5)
        self._page_font = theme.font(9, QFont.Weight.DemiBold)
        self.on_frame: Callable[[], None] | None = None
        theme.signals.changed.connect(self._restyle)

    # --- data ---------------------------------------------------------------------------------------------------
    def set_data(self, nodes: list[dict], edges: list[dict]) -> None:
        """Show these nodes and edges; nodes seen before keep their place, new ones start next to a neighbour.
        The same nodes and edges again change nothing (the memory page reloads after every save)."""
        sig = (tuple((n["id"], n.get("label"), n.get("type"), n.get("kind")) for n in nodes),
               tuple((e.get("source"), e.get("target"), e.get("type")) for e in edges))
        if sig == self._sig:
            return
        self._sig = sig
        self._end_drag()                 # its index may point at another node (or none) in the new data
        if self.nodes:
            xs, ys = self.sim.positions()
            for n, x, y in zip(self.nodes, xs, ys, strict=False):
                self.saved[n.id] = (x, y)
        chosen_id = self.nodes[self.chosen].id if 0 <= self.chosen < len(self.nodes) else ""
        self.index = {n["id"]: i for i, n in enumerate(nodes)}
        self.edges = [(self.index[e["source"]], self.index[e["target"]], e.get("type", "link")) for e in edges
                      if e.get("source") in self.index and e.get("target") in self.index
                      and e["source"] != e["target"]]
        degree = [0] * len(nodes)
        for a, b, _t in self.edges:
            degree[a] += 1
            degree[b] += 1
        self.nodes = []
        for i, n in enumerate(nodes):
            base = {"page": 6.0, "tag": 4.0, "deep": 3.5}.get(n.get("type", ""), 4.5)
            self.nodes.append(_Node(n["id"], n.get("type", ""), n.get("kind", ""), str(n.get("label", "")),
                                    base + 1.6 * math.sqrt(degree[i]), node_color(n)))
        for a, b, _t in self.edges:
            self.nodes[a].neighbours.add(b)
            self.nodes[b].neighbours.add(a)
        xs, ys, known = [], [], 0
        golden = math.pi * (3 - math.sqrt(5))
        for i, n in enumerate(self.nodes):
            if n.id in self.saved:
                x, y = self.saved[n.id]
                known += 1
            else:
                near = next((self.saved[self.nodes[j].id] for j in n.neighbours if self.nodes[j].id in self.saved),
                            None)
                if near is not None:
                    angle = (hash(n.id) % 360) * math.pi / 180
                    x, y = near[0] + 24 * math.cos(angle), near[1] + 24 * math.sin(angle)
                else:                                   # phyllotaxis, like d3's first layout
                    r = 12 * math.sqrt(0.5 + i)
                    x, y = r * math.cos(i * golden), r * math.sin(i * golden)
            xs.append(x)
            ys.append(y)
        self.sim = _Simulation(xs, ys, self.edges)
        self.sim.alpha = 0.3 if known and known >= len(self.nodes) * 0.8 else 1.0
        self.hover = -1
        self.chosen = self.index.get(chosen_id, -1)
        self._quiet = theme.reduced_motion()
        self._start()
        self.update()

    def _settle(self, budget: float = 0.35) -> None:
        """Run the layout to rest at once (no animation), within `budget` seconds (tests, snapshots)."""
        started = time.perf_counter()
        while self.sim.moving and self.sim.target == 0 and time.perf_counter() - started < budget:
            self.sim.tick()
        self.sim.alpha = 0.0
        if self._auto_fit:
            self.fit(animated=False)

    def set_query(self, text: str) -> None:
        self.query = text.strip().lower()
        self.update()

    def select(self, node_id: str, center: bool = True) -> None:
        i = self.index.get(node_id, -1)
        self.chosen = i
        if i >= 0 and center:
            xs, ys = self.sim.positions()
            self._glide(QPointF(xs[i], ys[i]), max(self.scale, 1.1))
        self.update()

    def reheat(self, alpha: float = 0.5) -> None:
        self.sim.alpha = max(self.sim.alpha, alpha)
        self._start()

    # --- camera ---------------------------------------------------------------------------------------------------
    def fit(self, animated: bool = True) -> None:
        if not self.nodes:
            return
        xs, ys = self.sim.positions()
        left, right, top, bottom = min(xs), max(xs), min(ys), max(ys)
        w, h = max(1.0, right - left), max(1.0, bottom - top)
        room_w, room_h = max(50, self.width() - 60), max(50, self.height() - 60)
        scale = max(MIN_SCALE, min(1.6, room_w / w, room_h / h))
        target = QPointF((left + right) / 2, (top + bottom) / 2)
        if animated:
            self._glide(target, scale)
        else:
            self.cam, self.scale = target, scale
            self.update()

    def _glide(self, target: QPointF, scale: float) -> None:
        scale = max(MIN_SCALE, min(MAX_SCALE, scale))
        if theme.reduced_motion() or not self.isVisible():
            self.cam, self.scale = target, scale
            self.update()
            return
        self._camera.stop()
        self._camera_from = (QPointF(self.cam), self.scale)
        self._camera_to = (target, scale)
        self._camera.start()

    def _camera_step(self, t: float) -> None:
        (c0, s0), (c1, s1) = self._camera_from, self._camera_to
        self.cam = QPointF(c0.x() + (c1.x() - c0.x()) * t, c0.y() + (c1.y() - c0.y()) * t)
        self.scale = s0 * (s1 / s0) ** t if s0 > 0 else s1
        self.update()

    def to_screen(self, x: float, y: float) -> QPointF:
        return QPointF((x - self.cam.x()) * self.scale + self.width() / 2,
                       (y - self.cam.y()) * self.scale + self.height() / 2)

    def to_world(self, p: QPointF) -> QPointF:
        return QPointF((p.x() - self.width() / 2) / self.scale + self.cam.x(),
                       (p.y() - self.height() / 2) / self.scale + self.cam.y())

    def zoom(self, factor: float, around: QPointF | None = None) -> None:
        around = around if around is not None else QPointF(self.width() / 2, self.height() / 2)
        before = self.to_world(around)
        self.scale = max(MIN_SCALE, min(MAX_SCALE, self.scale * factor))
        after = self.to_world(around)
        self.cam = QPointF(self.cam.x() + before.x() - after.x(), self.cam.y() + before.y() - after.y())
        self._auto_fit = False
        self.update()

    # --- simulation loop ------------------------------------------------------------------------------------------
    def _start(self) -> None:
        if self.isVisible() and self.sim.moving and not self._timer.isActive():
            self._timer.start()

    def _frame(self) -> None:
        if not self.sim.moving:
            self._timer.stop()
            if self._quiet:
                self._quiet = False
                if self._auto_fit:
                    self.fit(animated=False)
            self.update()
            return
        started = time.perf_counter()
        if self._quiet and self.sim.target == 0:     # no animation, and no frozen window on a big graph either
            while self.sim.moving and time.perf_counter() - started < QUIET_SLICE:
                self.sim.tick()
            return
        self.sim.tick()
        if self.sim.n < 250 and time.perf_counter() - started < 0.004:
            self.sim.tick()                              # small graphs settle twice as fast
        if self._auto_fit and self.sim.alpha > 0.05 and self._drag < 0:
            self.fit(animated=False)
        self.update()

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        self._start()

    def hideEvent(self, e) -> None:  # noqa: N802 - nothing runs while the graph isn't on screen
        super().hideEvent(e)
        self._end_drag()                 # hidden mid-drag (to the tray, another tab): the release never comes
        self._timer.stop()

    def _end_drag(self) -> None:
        if 0 <= self._drag < self.sim.n:
            self.sim.fixed.pop(self._drag, None)
        self.sim.target = 0.0
        self._drag = -1
        self._press = None
        self._panning = False
        self.__dict__.pop("_last_pan", None)

    # --- painting ---------------------------------------------------------------------------------------------------
    def _restyle(self, _c=None) -> None:
        for n in self.nodes:
            n.color = node_color({"type": n.type, "kind": n.kind})
        self.update()

    def _lit(self) -> set[int] | None:
        focus = self._drag if self._drag >= 0 else self.hover if self.hover >= 0 else self.chosen
        if focus < 0:
            return None
        return {focus} | self.nodes[focus].neighbours

    def paintEvent(self, _e) -> None:  # noqa: N802
        c = theme.current()
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(c.page if c.night else c.card))
        if not self.nodes:
            p.setPen(QColor(c.muted))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, getattr(self, "empty_text", ""))
            self._paint_focus(p)
            p.end()
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        xs, ys = self.sim.positions()
        s = self.scale
        ox, oy = self.width() / 2 - self.cam.x() * s, self.height() / 2 - self.cam.y() * s
        sx = [x * s + ox for x in xs]
        sy = [y * s + oy for y in ys]
        lit = self._lit()
        query = self.query
        matches = {i for i, n in enumerate(self.nodes) if query and query in n.label.lower()} if query else None
        # edges, one pen per kind (and dimmed when something is in focus)
        base = QColor(c.text)
        styles = {"link": (0.34, 1.2, Qt.PenStyle.SolidLine), "mention": (0.22, 1.0, Qt.PenStyle.DashLine),
                  "tag": (0.18, 1.0, Qt.PenStyle.SolidLine), "related": (0.16, 1.0, Qt.PenStyle.DotLine),
                  "cooccur": (0.26, 1.4, Qt.PenStyle.SolidLine), "deep": (0.2, 1.0, Qt.PenStyle.SolidLine)}
        groups: dict[tuple[str, bool], list] = {}
        focus = self._focus()
        for a, b, kind in self.edges:
            bright = lit is None or a == focus or b == focus
            groups.setdefault((kind, bright), []).append((a, b))
        for (kind, bright), pairs in groups.items():
            opacity, width, style = styles.get(kind, styles["link"])
            color = QColor(c.accent) if (lit is not None and bright) else QColor(base)
            color.setAlphaF(min(1.0, opacity * (2.2 if lit is not None and bright else 1.0))
                            if bright else opacity * 0.25)
            pen = QPen(color, width * (1.4 if lit is not None and bright else 1.0))
            pen.setStyle(style if s >= 0.5 else Qt.PenStyle.SolidLine)   # dashes are noise when zoomed out
            pen.setCosmetic(True)
            p.setPen(pen)
            p.drawLines([QLineF(sx[a], sy[a], sx[b], sy[b]) for a, b in pairs])
        # nodes
        view = QRectF(self.rect()).adjusted(-20, -20, 20, 20)
        p.setPen(Qt.PenStyle.NoPen)
        radius_scale = max(0.55, min(1.5, s ** 0.5))
        for i, n in enumerate(self.nodes):
            x, y = sx[i], sy[i]
            if not view.contains(x, y):
                continue
            color = QColor(n.color)
            dim = (lit is not None and i not in lit) or (matches is not None and i not in matches)
            if dim:
                color.setAlphaF(0.22)
            p.setBrush(color)
            r = n.radius * radius_scale
            p.drawEllipse(QPointF(x, y), r, r)
        if 0 <= self.chosen < len(self.nodes):
            n = self.nodes[self.chosen]
            ring = QPen(QColor(c.accent), 2.2)
            p.setPen(ring)
            p.setBrush(Qt.BrushStyle.NoBrush)
            r = n.radius * radius_scale + 3.5
            p.drawEllipse(QPointF(sx[self.chosen], sy[self.chosen]), r, r)
        # labels: focus first, then pages from zoom 0.55, the rest from zoom 1.3
        self._paint_labels(p, sx, sy, lit, matches, radius_scale, view)
        self._paint_focus(p)
        p.end()
        if self.on_frame is not None:
            self.on_frame()

    def _paint_focus(self, p: QPainter) -> None:
        """Keyboard focus (Tab, arrows; app/focus.py): an inset ring, like the buttons' rings."""
        if self.property("focusVisible"):
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(QPen(QColor("#a9d6ff" if theme.current().night else "#1a5fb4"), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 8, 8)

    def _focus(self) -> int:
        return self._drag if self._drag >= 0 else self.hover if self.hover >= 0 else self.chosen

    def _paint_labels(self, p: QPainter, sx: list[float], sy: list[float], lit: set[int] | None,
                      matches: set[int] | None, radius_scale: float, view: QRectF) -> None:
        c = theme.current()
        s = self.scale
        order: list[int] = []
        if lit is not None:
            order.extend(sorted(lit, key=lambda i: i != self._focus()))
        if matches:
            order.extend(matches)
        if s >= 0.55:
            order.extend(i for i, n in enumerate(self.nodes) if n.type in ("page", "tag"))
        if s >= 1.3:
            order.extend(range(len(self.nodes)))
        seen: set[int] = set()
        drawn = 0
        text_color = QColor(c.text)
        halo = QColor(c.page if c.night else c.card)
        for i in order:
            if i in seen or drawn >= 160:
                continue
            seen.add(i)
            x, y = sx[i], sy[i]
            if not view.contains(x, y):
                continue
            n = self.nodes[i]
            focused = lit is not None and i in lit
            font = self._page_font if n.type == "page" or i == self._focus() else self._label_font
            fm = QFontMetrics(font)
            limit = 260 if i == self._focus() else 150
            text = fm.elidedText(n.label, Qt.TextElideMode.ElideRight, limit)
            w = fm.horizontalAdvance(text)
            r = n.radius * radius_scale
            rect = QRectF(x - w / 2 - 3, y + r + 2, w + 6, fm.height())
            color = QColor(text_color)
            if lit is not None and not focused or matches is not None and i not in matches and not focused:
                color.setAlphaF(0.35)
            elif lit is None and n.type not in ("page", "tag") and s < 1.6:
                color.setAlphaF(min(1.0, max(0.0, (s - 1.3) / 0.3)) if i not in (matches or ()) else 1.0)
            p.setFont(font)
            halo_color = QColor(halo)
            halo_color.setAlphaF(0.75 * color.alphaF())
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(halo_color)
            p.drawRoundedRect(rect, 4, 4)
            p.setPen(color)
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
            drawn += 1

    # --- input ------------------------------------------------------------------------------------------------------
    def node_at(self, pos: QPointF) -> int:
        if not self.nodes:
            return -1
        xs, ys = self.sim.positions()
        world = self.to_world(pos)
        best, best_d = -1, 0.0
        radius_scale = max(0.55, min(1.5, self.scale ** 0.5))
        for i, n in enumerate(self.nodes):
            dx, dy = (xs[i] - world.x()) * self.scale, (ys[i] - world.y()) * self.scale
            d = dx * dx + dy * dy
            reach = n.radius * radius_scale + 5
            if d <= reach * reach and (best < 0 or d < best_d):
                best, best_d = i, d
        return best

    def mousePressEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        if e.button() != Qt.MouseButton.LeftButton:
            return
        self._press = e.position()
        self._moved = False
        self._camera.stop()
        self._drag = self.node_at(e.position())
        self._panning = self._drag < 0
        self._quiet = False                         # the user moves things: show the layout live
        self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        pos = e.position()
        if self._press is not None and not e.buttons() & Qt.MouseButton.LeftButton:
            self._end_drag()                        # the release went elsewhere: don't drag on a plain hover
            self.setCursor(Qt.CursorShape.ArrowCursor)
        if self._press is not None:
            if not self._moved and (pos - self._press).manhattanLength() < 4:
                return
            self._moved = True
            if self._drag >= 0:
                w = self.to_world(pos)
                self.sim.fixed[self._drag] = (w.x(), w.y())
                self.sim.place(self._drag, w.x(), w.y())
                self.sim.target = 0.25
                self._auto_fit = False
                self._start()
            elif self._panning:
                last = getattr(self, "_last_pan", self._press)
                self.cam = QPointF(self.cam.x() - (pos.x() - last.x()) / self.scale,
                                   self.cam.y() - (pos.y() - last.y()) / self.scale)
                self._auto_fit = False
            self._last_pan = pos
            self.update()
            return
        hit = self.node_at(pos)
        if hit != self.hover:
            self.hover = hit
            self.setCursor(Qt.CursorShape.PointingHandCursor if hit >= 0 else Qt.CursorShape.ArrowCursor)
            self.setToolTip("")
            self.update()

    def mouseReleaseEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        if e.button() != Qt.MouseButton.LeftButton or self._press is None:
            return
        if self._drag >= 0:
            self.sim.fixed.pop(self._drag, None)
            self.sim.target = 0.0
        if not self._moved:
            hit = self.node_at(e.position())
            self.chosen = hit
            self.selected.emit(self.nodes[hit].id if hit >= 0 else "")
        self._press = None
        self._drag = -1
        self._panning = False
        if hasattr(self, "_last_pan"):
            del self._last_pan
        self.setCursor(Qt.CursorShape.PointingHandCursor if self.hover >= 0 else Qt.CursorShape.ArrowCursor)
        self.update()

    def mouseDoubleClickEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        hit = self.node_at(e.position())
        if hit >= 0:
            self.activated.emit(self.nodes[hit].id)

    def leaveEvent(self, _e) -> None:  # noqa: N802
        if self.hover >= 0:
            self.hover = -1
            self.update()

    def wheelEvent(self, e: QWheelEvent) -> None:  # noqa: N802
        steps = e.angleDelta().y() / 120.0
        if steps:
            self._camera.stop()
            self.zoom(1.18 ** steps, e.position())

    def keyPressEvent(self, e: QKeyEvent) -> None:  # noqa: N802
        key = e.key()
        step = 60 / self.scale
        if key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.zoom(1.25)
        elif key == Qt.Key.Key_Minus:
            self.zoom(1 / 1.25)
        elif key == Qt.Key.Key_0:
            self._auto_fit = True
            self.fit()
        elif key == Qt.Key.Key_Left:
            self.cam = QPointF(self.cam.x() - step, self.cam.y())
        elif key == Qt.Key.Key_Right:
            self.cam = QPointF(self.cam.x() + step, self.cam.y())
        elif key == Qt.Key.Key_Up:
            self.cam = QPointF(self.cam.x(), self.cam.y() - step)
        elif key == Qt.Key.Key_Down:
            self.cam = QPointF(self.cam.x(), self.cam.y() + step)
        elif key == Qt.Key.Key_Escape and self.chosen >= 0:
            self.chosen = -1
            self.selected.emit("")
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.chosen >= 0:
            self.activated.emit(self.nodes[self.chosen].id)
        else:
            super().keyPressEvent(e)
            return
        self.update()

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        if self._auto_fit and self.nodes and not self.sim.moving:
            self.fit(animated=False)
