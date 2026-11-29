"""Favicons and the 1200x630 social card, in the site palette: ../.venv/bin/python brand.py public"""
import sys
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.patches import Circle, FancyBboxPatch

out = sys.argv[1]
PAGE, SURF, INK, INK2, MUTED, LINE = "#111110", "#1a1a19", "#f0efec", "#c3c2b7", "#9a998f", "#2f2f2c"
BLUE, ORANGE = "#3987e5", "#eb6834"
names = {f.name for f in font_manager.fontManager.ttflist}
FONT = next((f for f in ("Helvetica Neue", "Helvetica", "Arial") if f in names), "DejaVu Sans")
plt.rcParams["font.family"] = FONT

def logo(ax, cx, cy, r, lw):
    """The site logo: a star (ring) with a planet (orange dot) at its edge."""
    ax.add_patch(Circle((cx, cy), r, fill=False, ec=INK, lw=lw))
    ax.add_patch(Circle((cx + r * 0.93, cy + r * 0.71), r * 0.36, color=ORANGE))

def icon(px, path):
    fig = plt.figure(figsize=(1, 1), dpi=px)
    ax = fig.add_axes([0, 0, 1, 1]); ax.set_xlim(0, 24); ax.set_ylim(0, 24); ax.axis("off")
    fig.patch.set_alpha(0)
    ax.add_patch(FancyBboxPatch((0.5, 0.5), 23, 23, boxstyle="round,pad=0,rounding_size=5", color=SURF))
    logo(ax, 11, 11, 6.2, lw=6)  # points; with dpi=px this is the site logo's 2/24 stroke at any size
    fig.savefig(path, dpi=px, transparent=True); plt.close(fig)

def card(path):
    fig = plt.figure(figsize=(12, 6.3), dpi=100)
    fig.patch.set_facecolor(PAGE)
    ax = fig.add_axes([0, 0, 1, 1]); ax.set_xlim(0, 1200); ax.set_ylim(0, 630); ax.axis("off")
    logo(ax, 104, 545, 24, lw=4.5)
    ax.text(150, 545, "exofinder", color=INK, fontsize=36, fontweight="bold", va="center")
    ax.text(80, 470, "AI agents hunting for new\nexoplanets in NASA TESS data", color=INK, fontsize=44, fontweight="bold",
            va="top", linespacing=1.05)
    ax.text(80, 300, "A pipeline sifts NASA's detections and\nre-measures each signal from the archive.\nAgents review what survives.",
            color=INK2, fontsize=22, va="top", linespacing=1.35)
    ax.text(80, 62, "exofinder.com", color=MUTED, fontsize=20, va="center")
    # a transit, the signal everything here is about: binned flux and the box model (illustrative)
    lc = fig.add_axes([0.62, 0.07, 0.33, 0.3]); lc.set_facecolor(PAGE)
    x = np.linspace(-3, 3, 61); rng = np.random.default_rng(4)
    y = np.where(np.abs(x) < 1, -1, 0) + np.where((np.abs(x) >= 1) & (np.abs(x) < 1.3), -(1.3 - np.abs(x)) / 0.3, 0)
    lc.plot([-3, -1.15, -1.15, 1.15, 1.15, 3], [0, 0, -1, -1, 0, 0], color=ORANGE, lw=2.5)
    lc.scatter(x, y + rng.normal(0, 0.05, x.size), s=34, color=BLUE, edgecolor=PAGE, linewidth=1.5, zorder=3)
    lc.set_xlim(-3.1, 3.1); lc.set_ylim(-1.35, 0.3); lc.axis("off")
    fig.savefig(path, dpi=100, facecolor=PAGE); plt.close(fig)

icon(32, f"{out}/favicon-32.png")
icon(180, f"{out}/apple-touch-icon.png")
card(f"{out}/og.png")
print("font:", FONT)
