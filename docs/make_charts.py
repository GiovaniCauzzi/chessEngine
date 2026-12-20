"""Draw the benchmark charts used in the README (standard library only).

    python docs/make_charts.py

Writes docs/images/speedup.svg and docs/images/threads.svg.  The numbers are
the results reported in the README's "Speed" section; update both together
after re-running the benchmarks.
"""

from __future__ import annotations

import os

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "images")

# Results from the README (seconds, total for the five benchmark positions).
ORIGINAL = {"Alpha-Beta, depth 5": 5.994, "Minimax, depth 3": 2.490}
VERSIONS = [  # (row label, Alpha-Beta time, Minimax time)
    ("Pure Python now", 1.854, 1.352),
    ("C engine, 1 thread", 0.0356, 0.0154),
    ("C engine, 4 threads", 0.0237, 0.0064),
]
THREADS = [(1, 1.00), (2, 1.65), (4, 2.29)]  # Alpha-Beta depth 11, speed-up of the median time

# Colours (validated categorical slots 1-2, light surface) and ink.
SURFACE = "#ffffff"
BORDER = "rgba(11,11,11,0.10)"
INK = "#191919"
INK_2 = "#666666"
GRID = "#e7e7e7"
AXIS = "#c2c2c2"
SERIES = ["#257de0", "#f47230"]
FONT = "system-ui, -apple-system, 'Segoe UI', sans-serif"


def _svg(width, height, body, title):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}" role="img" aria-label="{title}" '
            f'font-family="{FONT}">\n'
            f'<title>{title}</title>\n'
            f'<rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="8" '
            f'fill="{SURFACE}" stroke="{BORDER}"/>\n' + "\n".join(body) + "\n</svg>\n")


def _text(x, y, s, size=12, fill=INK, anchor="start", weight="normal"):
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{fill}" '
            f'text-anchor="{anchor}" font-weight="{weight}">{s}</text>')


def _bar(x0, y, length, thickness, color):
    """Horizontal bar: square at the baseline, 4px rounded data end."""
    r = min(4.0, length / 2, thickness / 2)
    x1 = x0 + length
    return (f'<path d="M{x0:.1f},{y:.1f} H{x1 - r:.1f} A{r},{r} 0 0 1 {x1:.1f},{y + r:.1f} '
            f'V{y + thickness - r:.1f} A{r},{r} 0 0 1 {x1 - r:.1f},{y + thickness:.1f} '
            f'H{x0:.1f} Z" fill="{color}"/>')


def _times(value):
    return f"{value:.1f}x" if value < 10 else f"{value:.0f}x"


def speedup_chart():
    width, height = 760, 320
    left, right = 170, 60           # plot area x range
    top = 108
    plot_w = width - left - right
    vmax = 400
    names = list(ORIGINAL)
    body = [
        _text(24, 34, "How much faster than the original code", 17, weight="600"),
        _text(24, 56, "Times faster, total for the five benchmark positions (higher is better)",
              12.5, INK_2),
    ]
    # Legend
    lx = 24
    for name, color in zip(names, SERIES):
        body.append(f'<rect x="{lx}" y="72" width="12" height="12" rx="3" fill="{color}"/>')
        body.append(_text(lx + 18, 82.5, name, 12.5, INK_2))
        lx += 26 + len(name) * 7
    # Grid and axis
    thickness, gap, row_h = 16, 2, 58
    plot_h = row_h * len(VERSIONS)
    for tick in range(0, vmax + 1, 100):
        x = left + plot_w * tick / vmax
        if tick:
            body.append(f'<line x1="{x:.1f}" y1="{top - 6}" x2="{x:.1f}" y2="{top + plot_h}" '
                        f'stroke="{GRID}" stroke-width="1"/>')
        body.append(_text(x, top + plot_h + 20, f"{tick}x", 12, INK_2, "middle"))
    # Bars
    for i, (label, ab, mm) in enumerate(VERSIONS):
        y = top + i * row_h + (row_h - 2 * thickness - gap) / 2 - 4
        body.append(_text(left - 14, y + thickness + 5, label, 13, INK, "end"))
        for j, (name, t) in enumerate(zip(names, (ab, mm))):
            value = ORIGINAL[name] / t
            length = max(plot_w * value / vmax, 1.5)
            yy = y + j * (thickness + gap)
            body.append(_bar(left, yy, length, thickness, SERIES[j]))
            body.append(_text(left + length + 6, yy + thickness - 4, _times(value), 12, INK))
    body.append(f'<line x1="{left}" y1="{top - 6}" x2="{left}" y2="{top + plot_h}" '
                f'stroke="{AXIS}" stroke-width="1"/>')
    return _svg(width, height, body, "How much faster than the original code")


def threads_chart():
    width, height = 560, 340
    left, right, top, bottom = 64, 150, 96, 64
    plot_w, plot_h = width - left - right, height - top - bottom
    xmin, xmax, ymax = 1, 4, 4

    def px(threads):
        return left + plot_w * (threads - xmin) / (xmax - xmin)

    def py(speedup):
        return top + plot_h * (1 - speedup / ymax)

    body = [
        _text(24, 34, "Alpha-Beta on more threads", 17, weight="600"),
        _text(24, 56, "Speed-up over one thread, C engine, depth 11, median of five runs",
              12.5, INK_2),
    ]
    for tick in range(0, ymax + 1):
        y = py(tick)
        color = AXIS if tick == 0 else GRID
        body.append(f'<line x1="{left}" y1="{y:.1f}" x2="{left + plot_w}" y2="{y:.1f}" '
                    f'stroke="{color}" stroke-width="1"/>')
        body.append(_text(left - 10, y + 4, f"{tick}x", 12, INK_2, "end"))
    for t in range(xmin, xmax + 1):
        body.append(_text(px(t), top + plot_h + 20, str(t), 12, INK_2, "middle"))
    body.append(_text(left + plot_w / 2, top + plot_h + 44, "Threads", 12.5, INK_2, "middle"))
    # Reference: perfect scaling
    body.append(f'<line x1="{px(1):.1f}" y1="{py(1):.1f}" x2="{px(4):.1f}" y2="{py(4):.1f}" '
                f'stroke="{INK_2}" stroke-width="1.5" stroke-dasharray="6 4"/>')
    body.append(_text(px(4) + 10, py(4) + 4, "Perfect scaling (4x)", 12, INK_2))
    # Data
    points = [(px(t), py(s), s) for t, s in THREADS]
    path = " ".join(f"{'M' if i == 0 else 'L'}{x:.1f},{y:.1f}" for i, (x, y, _) in enumerate(points))
    body.append(f'<path d="{path}" fill="none" stroke="{SERIES[0]}" stroke-width="2" '
                f'stroke-linejoin="round" stroke-linecap="round"/>')
    for x, y, v in points:
        body.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="5" fill="{SERIES[0]}" '
                    f'stroke="{SURFACE}" stroke-width="2"/>')
    for i, (x, y, v) in enumerate(points):
        if i == len(points) - 1:
            body.append(_text(x + 10, y + 4, f"{v:.2f}x measured", 12, INK))
        else:
            body.append(_text(x, y + 22, f"{v:.2f}x", 12, INK, "middle"))
    return _svg(width, height, body, "Alpha-Beta on more threads")


def main():
    os.makedirs(OUT, exist_ok=True)
    for name, svg in (("speedup.svg", speedup_chart()), ("threads.svg", threads_chart())):
        path = os.path.join(OUT, name)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(svg)
        print("wrote", path)


if __name__ == "__main__":
    main()
