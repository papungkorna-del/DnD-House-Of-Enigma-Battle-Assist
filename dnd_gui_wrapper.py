"""
HoEBA DnD - pygame GUI layer.

How it works (so you can debug it later):
  * run_game_gui.py redirects the game's  print / sys.stdout / input / time.sleep  into this file.
  * Everything the game writes goes to add_log() and is shown in the log panel.
  * When the game calls input(), ask() builds buttons from the numbered menu lines the game
    printed since the previous input() call, then waits for a click / typed answer.
  * Character cards (HP / STG / AP) are read straight from the game's own `players`
    and `enemies` lists, so they are always correct (no text scraping for stats).
"""
import os
import builtins
import copy
import io
import math
import random
import re
import sys
import time
import traceback
import webbrowser
import pygame

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Windows: without this, Windows stretches the whole window as a bitmap on scaled displays (125% / 150%),
# which is what makes text look soft. "DPI aware" = we draw every pixel ourselves = sharp.
if os.name == "nt":
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

pygame.init()
pygame.font.init()

# --- WINDOW ---
# The game is laid out on a 1120 x 720 "design" canvas. The window is S times bigger than that, and all TEXT
# is rendered directly at the big size (so it stays sharp) instead of being stretched like a picture.
WIDTH, HEIGHT = 1120, 720
UI_SCALE = float(os.environ.get("HOEBA_UI_SCALE", "0"))   # 0 = automatic (biggest that fits your screen)
                                                          # or write your own, e.g. 1.3 / 1.5 / 1.0 (old size)


def _pick_scale():
    if UI_SCALE > 0:
        return UI_SCALE
    try:
        info = pygame.display.Info()
        s = min((info.current_w - 60) / WIDTH, (info.current_h - 150) / HEIGHT)
    except Exception:
        s = 1.0
    return round(max(1.0, min(1.7, s)), 2)


S = _pick_scale()
PW, PH = int(round(WIDTH * S)), int(round(HEIGHT * S))
window = pygame.display.set_mode((PW, PH))


class TextSurf(pygame.Surface):
    """Text rendered at the real (big) pixel size, but reporting its size in design units so all the
    layout code (fit, wrap, centering...) keeps working unchanged."""
    S = 1.0

    def get_width(self):
        return pygame.Surface.get_width(self) / self.S

    def get_height(self):
        return pygame.Surface.get_height(self) / self.S

    def get_size(self):
        return (self.get_width(), self.get_height())

    def get_rect(self, **kw):
        r = pygame.Rect(0, 0, int(round(self.get_width())), int(round(self.get_height())))
        for k, v in kw.items():
            setattr(r, k, v)
        return r


_text_queue = []          # (text surface, x, y, clip) drawn on the big window after the canvas is scaled up


class Canvas(pygame.Surface):
    """The 1120x720 design surface. Shapes / portraits are drawn on it; text is put in a queue instead."""

    def blit(self, source, dest, area=None, special_flags=0):
        if isinstance(source, TextSurf):
            x, y = dest.topleft if hasattr(dest, "topleft") else (dest[0], dest[1])
            _text_queue.append((source, x, y, pygame.Rect(self.get_clip())))
            return None
        return pygame.Surface.blit(self, source, dest, area, special_flags)


screen = Canvas((WIDTH, HEIGHT))


def _compose_layer(dim_alpha=0):
    """Scale the canvas to the window, draw the queued text on it, optionally darken it, and return a copy.
    Used to bake a whole window (canvas + its text) into ONE picture, so a pop-up can sit above it."""
    try:
        pygame.transform.smoothscale(screen, (PW, PH), window)
    except Exception:
        pygame.transform.scale(screen, (PW, PH), window)
    for surf, x, y, clip in _text_queue:
        window.set_clip(pygame.Rect(int(clip.x * S), int(clip.y * S), int(clip.w * S) + 2, int(clip.h * S) + 2))
        window.blit(surf, (int(round(x * S)), int(round(y * S))))
    window.set_clip(None)
    _text_queue.clear()
    if dim_alpha:
        d = pygame.Surface((PW, PH), pygame.SRCALPHA)
        d.fill((5, 6, 12, dim_alpha))
        window.blit(d, (0, 0))
    return window.copy()


def present(overlay=None):
    """Stretch the canvas to the window, then draw the text on top at full resolution, then show it.
    overlay = a transparent Canvas drawn ABOVE whatever is already in the window (pop-up on a pop-up)."""
    ox, oy = _screen_offset()
    shaking = abs(ox) > 0.5 or abs(oy) > 0.5
    if overlay is not None:
        ox = oy = 0.0
        shaking = False
        tmp = pygame.Surface((PW, PH), pygame.SRCALPHA)
        try:
            pygame.transform.smoothscale(overlay, (PW, PH), tmp)
        except Exception:
            pygame.transform.scale(overlay, (PW, PH), tmp)
        window.blit(tmp, (0, 0))
        target = None
    elif shaking:
        if _screen_fade["scaled"] is None:
            _screen_fade["scaled"] = pygame.Surface((PW, PH))
        target = _screen_fade["scaled"]
    else:
        target, ox, oy = window, 0.0, 0.0
    if target is not None:
        try:
            pygame.transform.smoothscale(screen, (PW, PH), target)
        except Exception:
            pygame.transform.scale(screen, (PW, PH), target)
    if shaking:
        window.fill((8, 8, 12))
        window.blit(target, (int(ox * S), int(oy * S)))
    for surf, x, y, clip in _text_queue:
        window.set_clip(pygame.Rect(int((clip.x + ox) * S), int((clip.y + oy) * S), int(clip.w * S) + 2, int(clip.h * S) + 2))
        window.blit(surf, (int(round((x + ox) * S)), int(round((y + oy) * S))))
    window.set_clip(None)
    _text_queue.clear()
    if _screen_fade["t0"] is None:
        _screen_fade["t0"] = _t()
    age = _t() - _screen_fade["t0"]
    if age < 0.8:                                      # fade in from black when the game starts
        if _screen_fade["surf"] is None:
            sf = pygame.Surface((PW, PH))
            sf.fill((0, 0, 0))
            _screen_fade["surf"] = sf
        _screen_fade["surf"].set_alpha(int(255 * (1 - age / 0.8)))
        window.blit(_screen_fade["surf"], (0, 0))
    draw_toasts()                                    # pop-up warnings: above the canvas AND the text
    pygame.display.flip()


def _mouse(pos=None):
    """Mouse position in design units (the window is S times bigger)."""
    x, y = pos if pos is not None else pygame.mouse.get_pos()
    return (x / S, y / S)


UI_VERSION = "UI v7 - save slots"
pygame.display.set_caption("HoEBA DnD Game  |  " + UI_VERSION)
sys.__stderr__.write(f"[gui] loaded {os.path.abspath(__file__)} ({UI_VERSION}, scale x{S})\n")
clock = pygame.time.Clock()

# --- COLORS ---
COLOR_BG = (15, 15, 20)
COLOR_PANEL = (28, 30, 42)
COLOR_PANEL_BORDER = (60, 65, 85)
COLOR_TEXT_WHITE = (240, 240, 245)
# Every colour has ONE job (no two things share a colour):
#   HP red / STG orange / AP cyan / SANITY purple   = the four stats (LOCKED)
#   lemon yellow = accent: titles, selection, "this unit's TURN"      green = healing / gains
#   blue = allies + info/links                                          magenta = enemies
COLOR_TEXT_GOLD = (250, 230, 90)
COLOR_TEXT_MUTED = (150, 155, 170)
COLOR_LOG_BG = (10, 10, 14)
COLOR_HP = (0xFF, 0x66, 0x66)            # LOCKED  #FF6666
COLOR_STG = (0xFF, 0xB2, 0x66)           # LOCKED  #FFB266
COLOR_AP = (0x99, 0xFF, 0xFF)            # LOCKED  #99FFFF
COLOR_ALLY = (105, 155, 255)             # allies, links, info
COLOR_BTN_NORMAL = (40, 45, 60)
COLOR_BTN_HOVER = (65, 75, 105)
COLOR_BTN_BORDER = (90, 100, 130)
COLOR_ENEMY = (240, 80, 180)


# --- FONTS ---
# The main fonts (Segoe UI / Consolas) have no Thai / Japanese / Chinese / Korean glyphs, so every
# font here is a FallbackFont: each character is drawn with the first font that really has it.
_WIN_FONTS = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")

# (regular file, bold file) candidates, tried in order. Missing files are simply skipped.
_FALLBACK_FILES = [
    ("thai", "tahoma.ttf", "tahomabd.ttf"),
    ("thai", "LeelawUI.ttf", "LeelaUIb.ttf"),
    ("thai", "leelawui.ttf", "leelauib.ttf"),
    ("cjk", "YuGothR.ttc", "YuGothB.ttc"),
    ("cjk", "meiryo.ttc", "meiryob.ttc"),
    ("cjk", "msgothic.ttc", "msgothic.ttc"),
    ("cjk", "msyh.ttc", "msyhbd.ttc"),
    ("cjk", "malgun.ttf", "malgunbd.ttf"),
    ("emoji", "seguiemj.ttf", "seguiemj.ttf"),
    ("any", "seguisym.ttf", "seguisym.ttf"),
]
_FALLBACK_NAMES = "tahoma,leelawadeeui,notosansthai,notosanscjkjp,notosanscjk,dejavusans,arialunicodems"


def _try_font(path, size):
    try:
        return pygame.font.Font(path, size)
    except Exception:
        return None


_INVISIBLE = {0x200B, 0x200C, 0x200D, 0xFE0E, 0xFE0F}   # zero-width joiner / variation selectors
BLOCK_CHAR = "\u2588"                                      # full block, drawn by hand (fonts lack it)


def _script_of(ch):
    o = ord(ch)
    if 0x0E00 <= o <= 0x0E7F:
        return "thai"
    if (0x1F000 <= o <= 0x1FAFF or 0x2600 <= o <= 0x27BF or 0x2300 <= o <= 0x23FF
            or 0x2B00 <= o <= 0x2BFF or o in (0x2B50, 0x2B55, 0x203C, 0x2049, 0x2122, 0x2139)
            or 0x2190 <= o <= 0x21FF or 0x25A0 <= o <= 0x25FF):
        return "emoji"
    if (0x3000 <= o <= 0x30FF or 0x3400 <= o <= 0x9FFF or 0xF900 <= o <= 0xFAFF
            or 0xFF00 <= o <= 0xFFEF or 0xAC00 <= o <= 0xD7AF):
        return "cjk"
    return "other"


class _Icon:
    """Hand-drawn stand-in for an emoji that the installed fonts draw as blank (SDL_ttf cannot
    render colour emoji from Segoe UI Emoji on many systems -> invisible glyph)."""
    def __init__(self, ch):
        self.ch = ch


_HAND_DRAWN = {"\u274C", "\u2705", "\u26D4", "\u26A0", "\u2757", "\U0001F525", "\U0001F480", "\U0001F539"}


def _draw_icon(ch, size, color):
    """Return a size x size SRCALPHA surface with a simple coloured picture for `ch`."""
    s = pygame.Surface((size, size), pygame.SRCALPHA)
    c = size // 2
    p = max(2, size // 6)
    th = max(2, size // 6)
    if ch == "\u274C":                                   # red cross
        red = (225, 55, 55)
        pygame.draw.line(s, red, (p, p), (size - p, size - p), th)
        pygame.draw.line(s, red, (size - p, p), (p, size - p), th)
    elif ch == "\u2705":                                 # green box with tick
        pygame.draw.rect(s, (70, 190, 90), (p // 2, p // 2, size - p, size - p), border_radius=3)
        pygame.draw.lines(s, (255, 255, 255), False,
                          [(size * 0.25, size * 0.52), (size * 0.43, size * 0.72), (size * 0.76, size * 0.30)],
                          max(2, size // 8))
    elif ch == "\u26D4":                                 # no-entry sign
        pygame.draw.circle(s, (225, 55, 55), (c, c), c - 1)
        pygame.draw.rect(s, (255, 255, 255), (p, c - th // 2 - 1, size - 2 * p, th + 1))
    elif ch == "\u26A0":                                 # warning triangle
        pygame.draw.polygon(s, (240, 190, 40), [(c, 1), (size - 1, size - 2), (1, size - 2)])
        pygame.draw.line(s, (30, 30, 30), (c, size * 0.35), (c, size * 0.62), max(2, size // 9))
        pygame.draw.circle(s, (30, 30, 30), (c, int(size * 0.78)), max(1, size // 12))
    elif ch == "\u2757":                                 # red !
        pygame.draw.line(s, (225, 55, 55), (c, 2), (c, int(size * 0.65)), th)
        pygame.draw.circle(s, (225, 55, 55), (c, size - 4), max(2, size // 8))
    elif ch == "\U0001F525":                             # fire
        pygame.draw.polygon(s, (240, 120, 30), [(c, 0), (size - 2, int(size * 0.62)), (size * 0.8, size - 1),
                                                 (size * 0.2, size - 1), (2, int(size * 0.62))])
        pygame.draw.polygon(s, (250, 205, 60), [(c, int(size * 0.4)), (size * 0.72, int(size * 0.78)),
                                                 (size * 0.28, int(size * 0.78))])
    elif ch == "\U0001F480":                             # skull
        pygame.draw.circle(s, (235, 235, 235), (c, int(size * 0.45)), int(size * 0.42))
        pygame.draw.rect(s, (235, 235, 235), (int(size * 0.3), int(size * 0.6), int(size * 0.4), int(size * 0.35)))
        for ex in (0.34, 0.66):
            pygame.draw.circle(s, (20, 20, 25), (int(size * ex), int(size * 0.45)), max(2, size // 8))
    elif ch == "\U0001F539":                             # small blue diamond
        pygame.draw.polygon(s, (70, 150, 235), [(c, 2), (size - 3, c), (c, size - 2), (3, c)])
    else:
        pygame.draw.rect(s, color, (p, p, size - 2 * p, size - 2 * p), width=1)
    return s


class FallbackFont:
    """Looks like a pygame Font (size / render / get_height) but falls back per character.
    fallbacks = [(script, Font)] with script 'thai' / 'cjk' / 'emoji' / 'any'.
    The full block character is drawn as a filled rectangle so  ████  always shows."""

    BLOCK = object()   # marker "font" for hand-drawn blocks

    def __init__(self, primary, fallbacks, scale=1.0):
        self.S = scale
        self._rcache = {}
        self.primary = primary
        self.fallbacks = [(sc, f) for sc, f in fallbacks if f is not None]
        self.fonts = [primary] + [f for _, f in self.fallbacks]
        self._cache = {}
        self._icons = {}
        self._bh = primary.get_height()
        self._bw = max(6, round(self._bh * 0.55))

    @staticmethod
    def _has(font, ch):
        try:
            m = font.metrics(ch)
        except Exception:
            return False
        return bool(m) and m[0] is not None

    def _pick(self, ch):
        if ch == BLOCK_CHAR:
            return self.BLOCK
        if ch in self._cache:
            return self._cache[ch]
        if ch in _HAND_DRAWN:                      # fonts draw these blank -> use our own picture
            ic = self._icons.setdefault(ch, _Icon(ch))
            self._cache[ch] = ic
            return ic
        chosen = self.primary
        if ord(ch) > 127:
            script = _script_of(ch)
            if script in ("thai", "cjk", "emoji"):
                for sc, f in self.fallbacks:
                    if sc == script and self._has(f, ch):
                        chosen = f
                        break
                else:
                    for sc, f in self.fallbacks:       # nobody of that script has it: try anyone
                        if self._has(f, ch):
                            chosen = f
                            break
            elif not self._has(self.primary, ch):
                for sc, f in self.fallbacks:
                    if self._has(f, ch):
                        chosen = f
                        break
        self._cache[ch] = chosen
        return chosen

    def _runs(self, text):
        runs = []
        for ch in text:
            if ord(ch) in _INVISIBLE:
                continue
            f = self._pick(ch)
            if runs and runs[-1][0] is f:
                runs[-1][1] += ch
            else:
                runs.append([f, ch])
        return runs

    def get_height(self):
        return self._bh / self.S

    def _run_size(self, f, t):
        if f is self.BLOCK:
            return (len(t) * self._bw, self._bh)
        if isinstance(f, _Icon):
            return (len(t) * (self._bh + 2), self._bh)
        return f.size(t)

    def size(self, text):
        runs = self._runs(text)
        if not runs:
            w, h = self.primary.size("")
            return (w / self.S, h / self.S)
        sizes = [self._run_size(f, t) for f, t in runs]
        return (sum(w for w, _ in sizes) / self.S, max(h for _, h in sizes) / self.S)

    def _run_surface(self, f, t, antialias, color):
        if f is self.BLOCK:
            surf = pygame.Surface((len(t) * self._bw, self._bh), pygame.SRCALPHA)
            surf.fill((color[0], color[1], color[2], 255))
            return surf
        if isinstance(f, _Icon):
            surf = pygame.Surface((len(t) * (self._bh + 2), self._bh), pygame.SRCALPHA)
            for i in range(len(t)):
                surf.blit(_draw_icon(f.ch, self._bh - 2, color), (i * (self._bh + 2) + 1, 1))
            return surf
        return f.render(t, antialias, color)

    def render(self, text, antialias, color, background=None, cache=True):
        """Crisp text at the real window resolution (a TextSurf). Results are cached; pass cache=False
        when you are going to change the surface (set_alpha)."""
        key = (text, antialias, tuple(color))
        if cache and key in self._rcache:
            return self._rcache[key]
        raw = self._render_raw(text, antialias, color)
        ts = TextSurf(raw.get_size(), pygame.SRCALPHA)
        ts.S = self.S
        ts.blit(raw, (0, 0))
        if cache:
            if len(self._rcache) > 1500:
                self._rcache.clear()
            self._rcache[key] = ts
        return ts

    def _render_raw(self, text, antialias, color):
        runs = self._runs(text)
        if not runs:
            return self.primary.render("", antialias, color)
        parts = [self._run_surface(f, t, antialias, color) for f, t in runs]
        if len(parts) == 1:
            return parts[0]
        w = sum(p.get_width() for p in parts)
        h = max(p.get_height() for p in parts)
        surf = pygame.Surface((w, h), pygame.SRCALPHA)
        x = 0
        for p in parts:
            surf.blit(p, (x, (h - p.get_height()) // 2))
            x += p.get_width()
        return surf


def _font(names, size, bold=False):
    size = max(8, int(round(size * S)))                 # drawn at the real size -> sharp
    path = pygame.font.match_font(names, bold=bold)
    primary = pygame.font.Font(path, size) if path else pygame.font.Font(None, size + 6)
    fallbacks = []
    for sc, reg, bld in _FALLBACK_FILES:
        fp = os.path.join(_WIN_FONTS, bld if bold else reg)
        if not os.path.exists(fp) and bold:
            fp = os.path.join(_WIN_FONTS, reg)
        if os.path.exists(fp):
            fallbacks.append((sc, _try_font(fp, size)))
    for sc, nm in (("thai", "tahoma,leelawadeeui,notosansthai,loma,garuda,tlwgtypist"),
                   ("cjk", "yugothic,meiryo,msgothic,notosanscjkjp,notosanscjk,unifont"),
                   ("emoji", "segoeuiemoji,notocoloremoji,symbola,dejavusans"),
                   ("any", "dejavusans,arialunicodems")):
        fp = pygame.font.match_font(nm, bold=bold)
        if fp:
            fallbacks.append((sc, _try_font(fp, size)))
    return FallbackFont(primary, fallbacks, S)


font_title = _font("segoeui,tahoma,arial,dejavusans", 18, True)
font_main = _font("segoeui,tahoma,arial,dejavusans", 14, True)
font_sub = _font("segoeui,tahoma,arial,dejavusans", 13)
font_log = _font("consolas,dejavusansmono,couriernew,monospace", 13)
font_big = _font("segoeui,tahoma,arial,dejavusans", 26, True)
print("[font] fonts dir:", _WIN_FONTS, "| fallbacks loaded:", len(font_main.fallbacks),
      "| thai:", sum(1 for sc, _ in font_main.fallbacks if sc == "thai"),
      "| cjk:", sum(1 for sc, _ in font_main.fallbacks if sc == "cjk"),
      "| emoji:", sum(1 for sc, _ in font_main.fallbacks if sc == "emoji"), file=sys.__stdout__)

# --- PORTRAITS ---
# Put one image per character in  data/portraits/  named after the character, e.g.
#     data/portraits/Asahina Coth.png      (also .jpg .jpeg .webp; spaces / _ / - / case don't matter)
# Anyone without a file uses  data/portrait.png  (old shared image) if it exists, else a "Hero" box.
# Enemies use the same folder (e.g. data/portraits/Spear Goblin.png) but have no shared fallback.
PORTRAIT_DIR = os.path.join(BASE_DIR, "data", "portraits")
PORTRAIT_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp")


def _norm_name(s):
    s = str(s).lower()
    # tolerate doubled extensions like "Lucifer.png.png" (Windows hides extensions)
    changed = True
    while changed:
        changed = False
        for e in PORTRAIT_EXTS:
            if s.endswith(e):
                s = s[:-len(e)]
                changed = True
    return re.sub(r"[^a-z0-9]+", "", s)


def _load_image(path):
    try:
        return pygame.image.load(path).convert_alpha()
    except Exception as ex:
        print(f"[portrait] could not load {path}: {ex}", file=sys.__stdout__)
        return None


def _find_default_portrait():
    """data/portrait.(png|jpg...) first, then portraits/default.*, portraits/portrait.*"""
    cands = [os.path.join(BASE_DIR, "data", "portrait" + e) for e in PORTRAIT_EXTS]
    for d in ("default", "portrait"):
        cands += [os.path.join(PORTRAIT_DIR, d + e) for e in PORTRAIT_EXTS]
    for c in cands:
        if os.path.exists(c):
            return _load_image(c)
    return None


_default_portrait = _find_default_portrait()

_portrait_files = {}                     # normalized name -> file path
if os.path.isdir(PORTRAIT_DIR):
    for _f in os.listdir(PORTRAIT_DIR):
        _stem, _ext = os.path.splitext(_f)
        if _ext.lower() in PORTRAIT_EXTS:
            _portrait_files[_norm_name(_f)] = os.path.join(PORTRAIT_DIR, _f)
print("[portrait] folder:", PORTRAIT_DIR, "exists" if os.path.isdir(PORTRAIT_DIR) else "NOT FOUND",
      file=sys.__stdout__)
print("[portrait] found:", sorted(_portrait_files), "| default:",
      "yes" if _default_portrait is not None else "no", file=sys.__stdout__)

_portrait_src = {}                       # normalized name -> loaded Surface (or None)
_portrait_cache = {}                     # (normalized name, w, h) -> scaled Surface


def _portrait_for(name, is_enemy):
    key = _norm_name(name)
    if key in _portrait_files:
        if key not in _portrait_src:
            _portrait_src[key] = _load_image(_portrait_files[key])
        if _portrait_src[key] is not None:
            return key, _portrait_src[key]
    if not is_enemy and _default_portrait is not None:
        return "__default__", _default_portrait
    return None, None


def _scaled_portrait(name, is_enemy, size):
    """Image scaled to fill the box (center-cropped, no stretching)."""
    key, img = _portrait_for(name, is_enemy)
    if img is None:
        return None
    ck = (key, size[0], size[1])
    if ck not in _portrait_cache:
        iw, ih = img.get_size()
        scale = max(size[0] / iw, size[1] / ih)
        sw, sh = max(1, round(iw * scale)), max(1, round(ih * scale))
        big = pygame.transform.smoothscale(img, (sw, sh))
        surf = pygame.Surface(size, pygame.SRCALPHA)
        # crop horizontally centered, vertically biased to the top (faces)
        surf.blit(big, (-(sw - size[0]) // 2, -int((sh - size[1]) * 0.25)))
        _portrait_cache[ck] = surf
    return _portrait_cache[ck]

# --- STATE ---
_log_version = [0]                            # bumps on every new line (cache key for the visible log)
combat_logs = ["System Initialized."]       # everything shown in the log panel
current_turn_actor = ""
dynamic_buttons = []
_last_prompt = None
_last_options = {}
_last_disabled = set()
_last_render = 0.0

# --- ACTION REPORT (the box on the right of the combat log) ---
# Built by reading the game's own lines:  <n> uses "<skill>"  /  <target> Took N total ...  /  <n> heals <m>! ...
# Each report holds rows ("hits"): kind "dmg" or "heal", with HP / STG  BEFORE -> AFTER.
action_report = None          # {"actor", "actor_ent", "skill", "hits": [...], "effects": [...]}
_report_open = False          # True from "X uses Skill" until the next TURN banner
_turn_ent = None              # entity whose "<n> TURN" banner was printed last (tells duplicate names apart)
_snap = {}                    # id(entity) -> {"hp","stg","turns"} taken every time the game waits for input

_USES_Q = re.compile(r'^(.+?) uses "(.+?)"!?$')
_USES_E = re.compile(r'^(.+?) uses (.+?)!$')
_NUM = r"(-?\d+(?:\.\d+)?)"
_HIT = re.compile(r"^(.+?) Took " + _NUM + r" total \| HP dmg: " + _NUM + r" \| STG dmg: " + _NUM
                  + r"(?: \| SP dmg: " + _NUM + r")?(?: \| HP: " + _NUM + "/" + _NUM + r")?"
                  + r"(?: \| STG: " + _NUM + "/" + _NUM + r")?(?: \| SP: " + _NUM + "/" + _NUM + r")?")
_DOT = re.compile(r"^(.+?) Took(?:s)? " + _NUM + r" Damage(?:s|\(s\))? from (.+?) \| HP: " + _NUM + "/" + _NUM)
_ASSIST = re.compile(r"^(.+?) Assist Shot! Deals Extra " + _NUM + r" Damage\(s\) to (.+?) \| HP: " + _NUM + "/" + _NUM)
_GOT = re.compile(r"^(.+?) got (.+)$")
_EFFECT_WORDS = re.compile(r"Guarded|Vulnerable|Fragile|Shield Absorbed|Stored Damage|Reduces Damage|Inflicts")
# heals
_HEAL1 = re.compile(r"^(.+?) heals (.+?)! \(\+" + _NUM + r" HP, \+" + _NUM + r" STG\)(?: \| HP: " + _NUM + "/" + _NUM
                    + r")?(?: \| STG: " + _NUM + "/" + _NUM + r")?")
_HEAL2 = re.compile(r"^(.+?) healed \+" + _NUM + r" HP \(" + _NUM + "/" + _NUM + r"\)")
_HEAL3 = re.compile(r"^(.+?) healed " + _NUM + r"\s*$")
_HEAL4 = re.compile(r"^(.+?) supports (.+?)! \(\+" + _NUM + r" HP\)")
_HEAL5 = re.compile(r"^(.+?) Converts Shield into " + _NUM + r" HP! \| HP: " + _NUM + "/" + _NUM)
_HEAL6 = re.compile(r"^(.+?) Passive \+" + _NUM + r" HP")
_ITEM = re.compile(r"^(.+?) used (.+?) \(\+" + _NUM + r" (HP|SP)\)")
_FOCUS = re.compile(r"^(.+?) recovered " + _NUM + r" AP and " + _NUM + r" Sanity")
_GUARD = re.compile(r"^(.+?) is guarding!")
_SGUARD = re.compile(r"^(.+?) uses Stream Guard!")

COLOR_HEAL = (90, 225, 120)
COLOR_SP = (0x66, 0x00, 0xCC)            # LOCKED  #6600CC  (SANITY)
COLOR_SP_EDGE = (165, 105, 245)          # light outline so the dark purple stays visible on dark panels
COLOR_INFO = COLOR_ALLY


def _n(v):
    """'12.0' -> 12 ,  '12.5' -> 12.5 ,  None -> 0"""
    if v is None:
        return 0
    f = float(v)
    return int(f) if f == int(f) else round(f, 1)


_seen = {}     # id(unit) -> (unit, last time it was in the game's players / enemies lists)


def _remember():
    """The game removes dead monsters from its `enemies` list. Remember every unit for a while so the log lines
    about them (the killing blow!) can still be matched to a unit and animated."""
    now = time.time()
    for e in _entities("players") + _entities("enemies"):
        _seen[id(e)] = (e, now)
    for k in [k for k, (_, t) in _seen.items() if now - t > 40]:
        del _seen[k]
    try:
        _roster_update()
    except Exception:
        pass


def _all_ents():
    base = _entities("players") + _entities("enemies")
    ids = {id(e) for e in base}
    now = time.time()
    return base + [e for k, (e, t) in _seen.items() if k not in ids and now - t < 20]


def take_snapshot():
    """Remember every unit's HP / STG / turn counter (called whenever the game waits for input)."""
    _snap.clear()
    _remember()
    for e in _all_ents():
        _snap[id(e)] = {"hp": _stat(e, "hp"), "stg": _stat(e, "stg"), "turns": _stat(e, "turn_counter")}


def _resolve(name, hp_now=None, stg_now=None, claimed=None):
    """Find the unit called `name`. Several units can share a name (2x Mage Goblin), so prefer the one
    whose current numbers match the log line / that changed since the last snapshot."""
    cands = [e for e in _all_ents() if str(getattr(e, "name", "")).strip() == name.strip()]
    if not cands:
        return None

    def score(e):
        s = 0
        if hp_now is not None and _stat(e, "hp") == hp_now:
            s += 4
        if stg_now is not None and _stat(e, "stg") == stg_now:
            s += 2
        sn = _snap.get(id(e))
        if sn and (sn["hp"] != _stat(e, "hp") or sn["stg"] != _stat(e, "stg")):
            s += 1
        if claimed and id(e) in claimed:
            s -= 3
        return s
    return max(cands, key=score)


def _resolve_turn(name):
    """The unit whose turn just started = the one whose turn_counter went up since the snapshot."""
    cands = [e for e in _all_ents() if str(getattr(e, "name", "")).strip() == name.strip()]
    for e in cands:
        sn = _snap.get(id(e))
        if sn and _stat(e, "turn_counter") != sn["turns"]:
            return e
    return cands[0] if cands else None


def _claimed():
    if not _report_open or action_report is None:
        return set()
    return {id(h["ent"]) for h in action_report["hits"] if h.get("ent") is not None}


# ======================================================================
#  BATTLE STATISTICS  (feeds the COMBAT REPORT screen shown when a fight ends)
# ======================================================================
def _new_battle():
    return {"result": None, "round": 0, "actions": 0, "dot": 0, "roster": {}, "t0": None, "t1": None}


battle = _new_battle()


def _roster_update():
    """Remember every unit that ever took part (the game deletes dead monsters from its lists)."""
    for side, attr in (("player", "players"), ("enemy", "enemies"), ("player", "backup_party")):
        for e in _entities(attr):
            if id(e) not in battle["roster"]:
                battle["roster"][id(e)] = {"ent": e, "name": str(getattr(e, "name", "?")).strip(), "side": side,
                                           "dealt": 0, "taken": 0, "healed": 0, "kills": 0, "uses": 0}


def _row_for(name, ent=None):
    r = battle["roster"]
    if ent is not None and id(ent) in r:
        return r[id(ent)]
    name = (name or "").strip()
    if not name:
        return None
    for _ in range(2):
        for row in r.values():
            if row["name"] == name:
                return row
        _roster_update()                        # unit spawned after the last update? look again
    return None


def _stats_use(actor, ent):
    battle["actions"] += 1
    row = _row_for(actor, ent)
    if row is not None:
        row["uses"] += 1


def _stats_hit(h):
    """One damage / heal row of the action report -> add it to the statistics."""
    rep = action_report or {}
    actor, aent, skill = rep.get("actor", ""), rep.get("actor_ent"), rep.get("skill", "")
    tgt = _row_for(h.get("target"), h.get("ent"))
    src = _row_for(actor, aent) if actor else None
    if h["kind"] == "dmg":
        amt = h.get("total") or h.get("hp") or 0
        note = str(h.get("note") or "")
        from_status = (skill == "Status effect") or (note and note != "Assist Shot")
        if tgt is not None:
            tgt["taken"] += amt
        if src is not None and not from_status:
            src["dealt"] += amt
        else:
            battle["dot"] += amt
        if h.get("hp_after") is not None and h["hp_after"] <= 0 and (h.get("hp_before") or 0) > 0:
            if src is not None and not from_status and src is not tgt:
                src["kills"] += 1
    else:
        who = src if src is not None else tgt
        if who is not None:
            who["healed"] += h.get("hp_gain") or 0


def _end_battle(result):
    if battle["result"] is None:
        battle["result"] = result
        battle["t1"] = time.time()
        try:
            _roster_update()
        except Exception:
            pass


def _stats_line(line):
    """Look at one finished log line: round counter, and the game's own 'Player Wins!' / 'Enemy Wins!'."""
    t = line.strip()
    m = re.match(r"^TURN\s+(\d+)$", t)
    if m:
        battle["round"] = int(m.group(1))
        if battle["t0"] is None:
            battle["t0"] = time.time()
    elif re.match(r"^Player Wins!?$", t, re.I):
        _end_battle("victory")
    elif re.match(r"^Enemy Wins!?$", t, re.I):
        _end_battle("defeat")
    elif t == "Game End":
        _end_battle("escape")



def _entry(kind, target, **kw):
    d = dict(kind=kind, target=target, total=0, hp=0, stg=0, sp=0, hp_gain=0, stg_gain=0,
             hp_before=None, hp_after=None, hp_max=None, stg_before=None, stg_after=None, stg_max=None,
             note="", ent=None)
    d.update(kw)
    return d


def _new_report(actor, skill):
    global action_report, _report_open
    ent = None
    if actor:
        if _turn_ent is not None and str(getattr(_turn_ent, "name", "")).strip() == actor.strip():
            ent = _turn_ent
        else:
            ent = _resolve(actor)
    action_report = {"actor": actor, "actor_ent": ent, "skill": skill, "hits": [], "effects": []}
    _report_open = True
    if actor:
        try:
            _stats_use(actor, ent)
        except Exception:
            pass


def _report_hit(h):
    """Attach one row to the open report (or start a 'Status effect' report)."""
    if not _report_open or action_report is None:
        _new_report("", "Status effect")
    action_report["hits"].append(h)
    try:
        _stats_hit(h)
    except Exception:
        pass
    try:
        _fx_on_entry(h)
    except Exception:
        pass


def _add_effect(txt):
    if _report_open and action_report is not None:
        if txt not in action_report["effects"] and len(action_report["effects"]) < 6:
            action_report["effects"].append(txt)


def _heal_row(name, hp_gain, stg_gain=0, hp_line=None, hpmax_line=None, stg_line=None, stgmax_line=None, note=""):
    """Build a 'heal' row with the REAL before/after HP (the game's '+10 HP' is the listed amount, but
    HP is capped at max, so the true amount healed comes from the snapshot)."""
    ent = _resolve(name, hp_line, stg_line)
    sn = _snap.get(id(ent)) if ent is not None else None
    hp_after = hp_line if hp_line is not None else (_stat(ent, "hp") if ent is not None else None)
    hp_max = hpmax_line if hpmax_line is not None else (_stat(ent, "max_hp") if ent is not None else None)
    stg_after = stg_line if stg_line is not None else (_stat(ent, "stg") if ent is not None and hasattr(ent, "stg") else None)
    stg_max = stgmax_line if stgmax_line is not None else (_stat(ent, "max_stg") if ent is not None and hasattr(ent, "stg") else None)

    def before(after, gain, key, mx):
        if after is None:
            return None
        if sn is not None and sn[key] <= after and not (sn[key] == after and mx is not None and after < mx and gain > 0):
            return sn[key]
        return max(0, after - gain)

    hb = before(hp_after, hp_gain, "hp", hp_max)
    sb = before(stg_after, stg_gain, "stg", stg_max) if stg_gain else stg_after
    got_hp = (hp_after - hb) if hb is not None else hp_gain
    got_stg = (stg_after - sb) if (sb is not None and stg_after is not None) else stg_gain
    if hp_gain and got_hp < hp_gain and hp_after is not None and hp_max is not None and hp_after >= hp_max:
        note = (note + " " if note else "") + "(HP full)"
    _report_hit(_entry("heal", name, hp_gain=_n(got_hp), stg_gain=_n(got_stg), hp_before=hb, hp_after=hp_after,
                       hp_max=hp_max, stg_before=sb, stg_after=stg_after, stg_max=stg_max, note=note, ent=ent))


def _glow_actor(color):
    if action_report and action_report.get("actor_ent") is not None:
        try:
            fx_glow(action_report["actor_ent"], color)
        except Exception:
            pass


def _track_report(line):
    """Look at one finished log line and update the action report."""
    global _report_open, _turn_ent
    m = re.match(r"^Not enough AP!\s*Need\s+(\d+(?:\.\d+)?),\s*have\s+(\d+(?:\.\d+)?)", line, re.I)
    if m:
        show_toast("Not enough AP!", f"This skill needs {_n(m.group(1))} AP - you only have {_n(m.group(2))}")
        _warn_actor()
        return
    if re.match(r"^Not enough (sanity|SP)\b", line, re.I):
        sub = "Not enough Sanity to use this skill"
        if _chosen_skill:
            u, sk, nm = _chosen_skill
            sub = f"{nm} needs {_n(sk.get('sanity', 0))} Sanity - you only have {_n(_stat(u, 'sanity'))}"
        show_toast("Not enough Sanity!", sub)
        _warn_actor()
        return
    m = re.match(r"^\s*(.+?)\s+TURN(?:\s+\(Enemy\))?\s*$", line)
    if m and not m.group(1).upper().startswith("TURN"):
        _report_open = False
        _turn_ent = _resolve_turn(m.group(1).strip())
        return
    m = _SGUARD.match(line)
    if m:
        _new_report(m.group(1).strip(), "Stream Guard")
        _add_effect("Next hit takes -15% damage")
        _glow_actor((90, 170, 255))
        return
    m = _USES_Q.match(line) or _USES_E.match(line)
    if m and not re.match(r"^\d|stack", m.group(2), re.I):
        _new_report(m.group(1).strip(), m.group(2).strip())
        return
    m = _GUARD.match(line)
    if m:
        if not (_report_open and action_report and action_report["skill"].lower() in ("guard", "stream guard")):
            _new_report(m.group(1).strip(), "Guard")
        _add_effect("Next hit takes -25% damage")
        _glow_actor((90, 170, 255))
        return
    m = _FOCUS.match(line)
    if m:
        _add_effect(f"{m.group(1).strip()}: +{_n(m.group(2))} AP, +{_n(m.group(3))} SP")
        _glow_actor((255, 215, 90))
        return
    m = _ITEM.match(line)
    if m:
        _new_report(m.group(1).strip(), m.group(2).strip())
        if m.group(4) == "HP":
            _heal_row(m.group(1).strip(), _n(m.group(3)))
        else:
            _add_effect(f"{m.group(1).strip()}: +{_n(m.group(3))} SP")
        return
    m = _HEAL1.match(line)
    if m:
        g = m.groups()
        _heal_row(g[1].strip(), _n(g[2]), _n(g[3]), None if g[4] is None else _n(g[4]),
                  None if g[5] is None else _n(g[5]), None if g[6] is None else _n(g[6]),
                  None if g[7] is None else _n(g[7]))
        return
    m = _HEAL2.match(line)
    if m:
        _heal_row(m.group(1).strip(), _n(m.group(2)), 0, _n(m.group(3)), _n(m.group(4)))
        return
    m = _HEAL5.match(line)
    if m:
        _heal_row(m.group(1).strip(), _n(m.group(2)), 0, _n(m.group(3)), _n(m.group(4)), note="Shield -> HP")
        return
    m = _HEAL4.match(line)
    if m:
        _heal_row(m.group(2).strip(), _n(m.group(3)))
        return
    m = _HEAL6.match(line)
    if m:
        _heal_row(m.group(1).strip(), _n(m.group(2)), note="Passive")
        return
    m = _HEAL3.match(line)
    if m and _report_open:
        _heal_row(m.group(1).strip(), _n(m.group(2)))
        return
    m = _HIT.match(line)
    if m:
        g = m.groups()
        name = g[0].strip()
        hp, stg = _n(g[2]), _n(g[3])
        hp_now = None if g[5] is None else _n(g[5])
        stg_now = None if g[7] is None else _n(g[7])
        ent = _resolve(name, hp_now, stg_now, _claimed())
        _report_hit(_entry("dmg", name, total=_n(g[1]), hp=hp, stg=stg, sp=_n(g[4]),
                           hp_before=None if hp_now is None else hp_now + hp, hp_after=hp_now,
                           hp_max=None if g[6] is None else _n(g[6]),
                           stg_before=None if stg_now is None else stg_now + stg, stg_after=stg_now,
                           stg_max=None if g[8] is None else _n(g[8]), ent=ent))
        return
    m = _DOT.match(line)
    if m:
        g = m.groups()
        hp_now = _n(g[3])
        ent = _resolve(g[0].strip(), hp_now, None, _claimed())
        _report_hit(_entry("dmg", g[0].strip(), total=_n(g[1]), hp=_n(g[1]), hp_before=hp_now + _n(g[1]),
                           hp_after=hp_now, hp_max=_n(g[4]), note=g[2].strip(), ent=ent))
        return
    m = _ASSIST.match(line)
    if m:
        g = m.groups()
        hp_now = _n(g[3])
        ent = _resolve(g[2].strip(), hp_now, None, _claimed())
        _report_hit(_entry("dmg", g[2].strip(), total=_n(g[1]), hp=_n(g[1]), hp_before=hp_now + _n(g[1]),
                           hp_after=hp_now, hp_max=_n(g[4]), note="Assist Shot", ent=ent))
        return
    if _report_open and action_report is not None:
        txt = None
        m = _GOT.match(line)
        if m:
            txt = f"{m.group(1).strip()}: {m.group(2).strip()}"
        elif _EFFECT_WORDS.search(line):
            txt = line.strip()
        if txt:
            _add_effect(txt)


# Only zero-width junk is removed. Blocks, arrows, emoji, Thai, CJK are drawn by FallbackFont.
_BAD_CHARS = re.compile(r"[\uFE00-\uFE0F\u200b-\u200d]")
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _clean(text):
    text = _ANSI.sub("", str(text))
    text = text.replace("\u2014", "-").replace("\u2013", "-")
    text = text.replace("\u300c", "[").replace("\u300d", "]")          # corner brackets -> [ ]
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    return _BAD_CHARS.sub("", text).replace("\t", "    ").rstrip()


# ======================================================================
#  LOGGING / STDOUT CAPTURE
# ======================================================================
def add_log(message):
    """Add text (may contain several lines) to the log."""
    global current_turn_actor
    for raw in str(message).split("\n"):
        line = _clean(raw)
        if not line.strip():
            continue
        combat_logs.append(line)
        try:
            _track_report(line)
        except Exception:
            pass                                  # the report must never break the game
        try:
            _stats_line(line)
        except Exception:
            pass
        m = re.match(r"^\s*(.+?)\s+TURN(?:\s+\(Enemy\))?\s*$", line)   # "<name> TURN" / "<name> TURN (Enemy)"
        if m and not m.group(1).upper().startswith("TURN"):
            current_turn_actor = m.group(1).strip()
    _log_version[0] += 1
    if len(combat_logs) > 3000:
        del combat_logs[:-2000]


class StdoutCapture:
    """Replacement for sys.stdout: collects text, emits whole lines to the GUI log."""

    def __init__(self, real):
        self.real = real
        self.buf = ""

    def write(self, s):
        s = str(s)
        try:
            self.real.write(s)
        except Exception:
            pass
        self.buf += s
        if "\n" in self.buf:
            *done, self.buf = self.buf.split("\n")
            for line in done:
                add_log(line)
            pump()                      # keep the window alive + redraw while the game prints
        return len(s)

    def flush(self):
        try:
            self.real.flush()
        except Exception:
            pass

    def isatty(self):
        return False

    def __getattr__(self, name):
        return getattr(self.real, name)


def sleep(seconds=0):
    """Replacement for time.sleep: never freezes the window (typewriter delays are skipped)."""
    pump()


# ======================================================================
#  GAME DATA (read from the real game objects)
# ======================================================================
def _game():
    return sys.modules.get("HoEBA_v9")


def _entities(attr):
    g = _game()
    lst = getattr(g, attr, None) if g else None
    return list(lst) if isinstance(lst, list) else []


def _stat(obj, name, default=0):
    v = getattr(obj, name, default)
    return v if isinstance(v, (int, float)) else default


# ======================================================================
#  ANIMATION / HIT EFFECTS
#  The game prints its text instantly, so animations run on real time (time.time()) and are drawn
#  every frame by render().  They only READ the log lines / game objects - the game is never touched.
# ======================================================================
LUNGE_PX = 20
_fx = []              # timed effects: {"k": kind, "id": entity id, "t0": start time, "dur": seconds, ...}
_card_rects = {}      # id(entity) -> Rect where its card was drawn this frame
_disp = {}            # id(entity) -> smoothly animated HP / STG numbers shown on the bars


def _t():
    return time.time()


def _add_fx(kind, eid, delay, dur, **kw):
    d = {"k": kind, "id": eid, "t0": _t() + delay, "dur": dur}
    d.update(kw)
    _fx.append(d)
    return d


def _hold(eid, delay):
    """Keep the bar at its OLD value until the hit lands."""
    d = _disp.get(eid)
    if d is not None:
        d["hold"] = max(d["hold"], _t() + delay)


def _is_player(ent):
    return any(ent is p for p in _entities("players"))


def fx_hit(ent, hp, stg, delay):
    eid = id(ent)
    big = (hp + stg) >= 15
    _add_fx("shake", eid, delay, 0.34, amp=10 if big else 6)
    _add_fx("flash", eid, delay, 0.30, color=(255, 70, 70), alpha=150)
    _add_fx("slash", eid, delay, 0.28, dir=random.choice((-1, 1)))
    _add_fx("spark", eid, delay, 0.50, color=(255, 215, 120),
            parts=[(random.uniform(0, 6.283), random.uniform(30, 95), random.randint(2, 4)) for _ in range(11)])
    oy = 0
    if hp > 0:
        _add_fx("float", eid, delay, 1.0, text=f"-{_n(hp)}", color=(255, 105, 105), ox=0, oy=0)
        oy = 26
    if stg > 0:
        _add_fx("float", eid, delay + 0.08, 1.0, text=f"-{_n(stg)} STG", color=COLOR_STG, ox=0, oy=oy)
    _hold(eid, delay)
    if hp + stg >= 25:
        _add_fx("screenshake", 0, delay, 0.30, amp=7)
    elif hp + stg >= 15:
        _add_fx("screenshake", 0, delay, 0.25, amp=4)


def fx_heal(ent, hp_gain, stg_gain, delay):
    eid = id(ent)
    _add_fx("flash", eid, delay, 0.5, color=(90, 235, 130), alpha=110)
    _add_fx("plus", eid, delay, 0.9, color=COLOR_HEAL,
            parts=[(random.uniform(-45, 45), random.uniform(40, 80), random.uniform(0, 0.35)) for _ in range(9)])
    oy = 0
    if hp_gain > 0:
        _add_fx("float", eid, delay, 1.0, text=f"+{_n(hp_gain)}", color=COLOR_HEAL, ox=0, oy=0)
        oy = 26
    if stg_gain > 0:
        _add_fx("float", eid, delay + 0.08, 1.0, text=f"+{_n(stg_gain)} STG", color=COLOR_STG, ox=0, oy=oy)
    _hold(eid, delay)


def fx_glow(ent, color):
    _add_fx("ring", id(ent), 0, 0.6, color=color)
    _add_fx("flash", id(ent), 0, 0.5, color=color, alpha=70)


def fx_proj(src_ent, dst_ent, delay, color):
    _add_fx("proj", id(dst_ent), delay, 0.22, src=id(src_ent), color=color)


def _fx_on_entry(h):
    """Called for every new report row: schedules lunge / projectile / impact effects."""
    ent = h.get("ent")
    if ent is None or action_report is None:
        return
    actor = action_report.get("actor_ent")
    idx = sum(1 for x in action_report["hits"] if x["kind"] == h["kind"]) - 1
    if h["kind"] == "dmg":
        if actor is not None and actor is not ent:
            if idx == 0:
                _add_fx("lunge", id(actor), 0, 0.34, dir=1 if _is_player(actor) else -1)
            fx_proj(actor, ent, 0.05 + 0.10 * idx, (255, 220, 120) if _is_player(actor) else (255, 110, 90))
            delay = 0.25 + 0.10 * idx
        else:
            delay = 0.05 + 0.10 * idx
        if h["hp"] + h["stg"] > 0:
            fx_hit(ent, h["hp"], h["stg"], delay)
    else:
        delay = 0.05
        if actor is not None and actor is not ent:
            fx_proj(actor, ent, 0.0, COLOR_HEAL)
            delay = 0.25
        fx_heal(ent, h["hp_gain"], h["stg_gain"], delay)


def _ent_offset(eid, now):
    dx = dy = 0.0
    for f in _fx:
        if f["id"] != eid or now < f["t0"]:
            continue
        p = (now - f["t0"]) / f["dur"]
        if p >= 1:
            continue
        if f["k"] == "shake":
            a = f["amp"] * (1 - p)
            dx += math.sin(p * 38) * a
            dy += math.cos(p * 31) * a * 0.4
        elif f["k"] == "lunge":
            dx += f["dir"] * LUNGE_PX * (math.sin(math.pi * p) ** 0.7)
    return dx, dy


def _ent_flash(eid, now):
    best = (None, 0)
    for f in _fx:
        if f["k"] != "flash" or f["id"] != eid or now < f["t0"]:
            continue
        p = (now - f["t0"]) / f["dur"]
        if p >= 1:
            continue
        a = int(f.get("alpha", 140) * (1 - p) ** 1.5)
        if a > best[1]:
            best = (f["color"], a)
    return best


def _disp_vals(e):
    """HP / STG numbers that glide toward the real values (bar drains instead of jumping)."""
    eid, now = id(e), _t()
    hp, stg = _stat(e, "hp"), _stat(e, "stg")
    d = _disp.get(eid)
    if d is None:
        d = _disp[eid] = {"hp": float(hp), "stg": float(stg), "hold": 0.0, "t": now}
    dt = min(0.1, now - d["t"])
    d["t"] = now
    if now >= d["hold"]:
        for k, tgt in (("hp", hp), ("stg", stg)):
            diff = tgt - d[k]
            if abs(diff) < 0.5:
                d[k] = float(tgt)
            else:
                step = max(abs(diff) * 4.0 * dt, 20.0 * dt)
                d[k] += math.copysign(min(abs(diff), step), diff)
    return d


def _lerp(a, b, t):
    return a + (b - a) * t


def _blit_circle(pos, r, color, alpha):
    r = max(1, int(r))
    s = pygame.Surface((r * 2 + 2, r * 2 + 2), pygame.SRCALPHA)
    pygame.draw.circle(s, (color[0], color[1], color[2], max(0, min(255, int(alpha)))), (r + 1, r + 1), r)
    screen.blit(s, (int(pos[0]) - r - 1, int(pos[1]) - r - 1))


def draw_fx_overlay():
    """Slashes, sparks, projectiles, floating numbers... drawn on top of the cards."""
    now = _t()
    _fx[:] = [f for f in _fx if now < f["t0"] + f["dur"]][-200:]
    for f in _fx:
        if now < f["t0"]:
            continue
        p = (now - f["t0"]) / f["dur"]
        k = f["k"]
        if k == "proj":
            a, b = _card_rects.get(f["src"]), _card_rects.get(f["id"])
            if not a or not b:
                continue
            for i in range(8):
                q = min(1.0, max(0.0, p - i * 0.05))
                q = q * q * (3 - 2 * q)
                pos = (_lerp(a.centerx, b.centerx, q), _lerp(a.centery, b.centery, q))
                _blit_circle(pos, 9 - i, f["color"], 255 * (1 - i / 8.0))
            continue
        r = _card_rects.get(f["id"])
        if not r:
            continue
        cx, cy = r.center
        if k == "slash":
            s = f["dir"]
            A, B = (cx - 46 * s, cy - 40), (cx + 46 * s, cy + 40)
            q1, q0 = min(1.0, p / 0.55), max(0.0, (p - 0.3) / 0.7)
            if q1 > q0:
                P0 = (_lerp(A[0], B[0], q0), _lerp(A[1], B[1], q0))
                P1 = (_lerp(A[0], B[0], q1), _lerp(A[1], B[1], q1))
                fade = 1 - p
                col = (min(255, int(255 * fade + 40)), min(255, int(255 * fade + 20)), min(255, int(255 * fade + 20)))
                pygame.draw.line(screen, col, P0, P1, 5)
                pygame.draw.line(screen, (int(235 * fade), int(70 * fade), int(60 * fade)),
                                 (P0[0] + 9, P0[1] + 5), (P1[0] + 9, P1[1] + 5), 3)
        elif k == "spark":
            for ang, spd, sz in f["parts"]:
                d = spd * p
                _blit_circle((cx + math.cos(ang) * d, cy + math.sin(ang) * d + 25 * p * p),
                             sz * (1 - p) + 1, f["color"], 255 * (1 - p))
        elif k == "float":
            alpha = 255 if p < 0.6 else int(255 * (1 - (p - 0.6) / 0.4))
            y = cy - 12 - 48 * (1 - (1 - p) ** 2) + f.get("oy", 0)
            surf = font_big.render(f["text"], True, f["color"], cache=False)
            shadow = font_big.render(f["text"], True, (0, 0, 0), cache=False)
            x = cx + f.get("ox", 0) - surf.get_width() // 2
            for sf, off in ((shadow, 2), (surf, 0)):
                try:
                    sf.set_alpha(alpha)
                except Exception:
                    pass
                screen.blit(sf, (x + off, y + off))
        elif k == "death":
            fade = max(0.0, 1 - p)
            bc = f["color"]
            for ang, spd, sz, spin in f["parts"]:                       # shards fly out and fall
                d = spd * min(1.0, p * 1.6)
                px, py = cx + math.cos(ang) * d, cy + math.sin(ang) * d * 0.6 + 220 * p * p
                aa = ang + spin * p * 6
                pts = [(px + math.cos(aa + o) * sz, py + math.sin(aa + o) * sz) for o in (0, 2.2, 3.7)]
                pygame.draw.polygon(screen, (int(bc[0] * fade), int(bc[1] * fade), int(bc[2] * fade)), pts)
            for xo, spd, ph in f["souls"]:                               # pale lights drift upward
                q = (p - ph) / (1 - ph) if p > ph else -1
                if q >= 0:
                    _blit_circle((cx + xo + math.sin(q * 6) * 6, cy + 20 - spd * q), 3 + 2 * (1 - q),
                                 (200, 225, 255), 200 * (1 - q))
            ta = 0.0 if p < 0.15 else (min(1.0, (p - 0.15) / 0.15) if p < 0.7 else max(0.0, (1 - p) / 0.3))
            if ta > 0:                                                   # "DEFEATED" stamp
                lbl = font_big.render(f["label"], True, (255, 95, 95), cache=False)
                shd = font_big.render(f["label"], True, (0, 0, 0), cache=False)
                x = cx - lbl.get_width() / 2
                y = cy - lbl.get_height() / 2 - 8 * (1 - ta)
                for sf, off in ((shd, 2), (lbl, 0)):
                    try:
                        sf.set_alpha(int(255 * ta))
                    except Exception:
                        pass
                    screen.blit(sf, (x + off, y + off))
        elif k == "ring":
            rad = int(20 + 70 * p)
            s = pygame.Surface((rad * 2 + 6, rad * 2 + 6), pygame.SRCALPHA)
            c = f["color"]
            pygame.draw.circle(s, (c[0], c[1], c[2], int(220 * (1 - p))), (rad + 3, rad + 3), rad, 3)
            screen.blit(s, (cx - rad - 3, cy - rad - 3))
        elif k == "plus":
            for xo, spd, ph in f["parts"]:
                q = (p - ph) / (1 - ph) if p > ph else -1
                if q < 0:
                    continue
                x, y = cx + xo, r.bottom - 12 - spd * q
                fade = 1 - q
                col = (int(f["color"][0] * fade), int(f["color"][1] * fade), int(f["color"][2] * fade))
                pygame.draw.line(screen, col, (x - 5, y), (x + 5, y), 3)
                pygame.draw.line(screen, col, (x, y - 5), (x, y + 5), 3)


# ======================================================================
#  POP-UP WARNING  ("Not enough AP!" / "Not enough Sanity!")
# ======================================================================
_toasts = []          # [{"title","sub","t0","dur"}]  (only the newest one is kept)


def show_toast(title, sub="", dur=2.4, ok=False):
    now = _t()
    if _toasts and _toasts[-1]["title"] == title and _toasts[-1]["sub"] == sub and now - _toasts[-1]["t0"] < 0.3:
        return
    _toasts[:] = [{"title": title, "sub": sub, "t0": now, "dur": dur, "ok": ok}]


def _warn_actor():
    """Red shake + glow on the unit that tried to use the skill."""
    ent = _actor_ent()
    if ent is not None:
        _add_fx("shake", id(ent), 0, 0.30, amp=5)
        _add_fx("flash", id(ent), 0, 0.45, color=(255, 60, 60), alpha=110)


def draw_toasts():
    """Drawn straight on the big window AFTER the text layer, so it is really on top of everything."""
    now = _t()
    _toasts[:] = [t for t in _toasts if now < t["t0"] + t["dur"]]
    for t in _toasts:
        age = now - t["t0"]
        p = age / t["dur"]
        a = 1.0 if p < 0.8 else max(0.0, (1 - p) / 0.2)
        slide = min(1.0, age / 0.18)
        shake = math.sin(age * 60) * 6 * max(0.0, 1 - age / 0.35)
        w, h = 460, 74
        x = ((WIDTH - w) // 2 + shake) * S                  # everything below is in real window pixels
        y = (150 - 24 * (1 - slide)) * S
        pw, ph, rad, bw = int(w * S), int(h * S), int(12 * S), max(2, int(3 * S))
        sh = int(6 * S)
        box = pygame.Surface((pw + sh + 4, ph + sh + 4), pygame.SRCALPHA)
        pygame.draw.rect(box, (0, 0, 0, int(130 * a)), (sh, sh, pw, ph), border_radius=rad)
        good = t.get("ok", False)
        pygame.draw.rect(box, (22, 56, 38, int(245 * a)) if good else (64, 24, 30, int(245 * a)), (0, 0, pw, ph), border_radius=rad)
        pygame.draw.rect(box, (90, 210, 130, int(255 * a)) if good else (235, 80, 80, int(255 * a)), (0, 0, pw, ph),
                         width=bw, border_radius=rad)
        window.blit(box, (int(x), int(y)))
        alpha = int(255 * a)
        title = font_title.render(("\u2705  " if good else "\u26A0  ") + t["title"], True, (255, 235, 235), cache=False)
        title.set_alpha(alpha)
        window.blit(title, (int(x + (pw - pygame.Surface.get_width(title)) / 2), int(y + 12 * S)))
        if t["sub"]:
            sub = font_main.render(fit(font_main, t["sub"], w - 30), True, (200, 255, 215) if good else (255, 190, 190), cache=False)
            sub.set_alpha(alpha)
            window.blit(sub, (int(x + (pw - pygame.Surface.get_width(sub)) / 2), int(y + 43 * S)))


# ======================================================================
#  HOVER PREVIEW  ("what happens if I use this skill?")
#  Re-computes the damage with the game's own numbers (calculate_damage / take_damage rules) but
#  only READS values - nothing is changed and nothing is printed.
# ======================================================================
_preview = {}              # id(entity) -> preview row (the cards draw "HP 15 -> 5" from this)
_preview_rows = []         # rows for the Action Report box
_preview_title = ""
_preview_note = ""
_preview_sp = {}            # id(user) -> (sanity before, sanity after) for the skill under the mouse
_preview_sp_text = ""
_chosen_skill = None       # (user, skill dict, skill name) - remembered for the "Pick target" prompt


def _clear_preview():
    global _preview, _preview_rows, _preview_title, _preview_note, _preview_sp, _preview_sp_text
    _preview, _preview_rows, _preview_title, _preview_note = {}, [], "", ""
    _preview_sp, _preview_sp_text = {}, ""


def _has_passive(e, name):
    g = _game()
    ps = getattr(e, "passives", [])
    ps = ps if isinstance(ps, list) else [ps]
    try:
        return any(g.ptype(p) == name for p in ps)
    except Exception:
        return False


def _calc_damage(user, skill):
    """Same maths as the game's calculate_damage(), without its text output."""
    if "scale" not in skill:
        return None
    g = _game()
    dmg = 0
    for stat, sc in skill["scale"].items():
        if stat == "spd":
            dmg += user.speed * sc
        else:
            dmg += g.get_stat(user, stat) * sc
    dmg = int(dmg * g.total_damage_mult(user))
    atk = getattr(user, "status", {}).get("atkup")
    if atk:
        pot = sum(s["value"] for s in atk)
        dmg = int(dmg * (1 + 0.1 * pot))
    return dmg


def _dmg_preview(t, dmg):
    """Same order as Character.take_damage: guard, vulnerable, fragile, shields, reduction, stagger."""
    notes = []
    hp, stg = _stat(t, "hp"), _stat(t, "stg")
    mhp, mstg = _stat(t, "max_hp", 1), _stat(t, "max_stg", 1)
    d = dmg
    st = getattr(t, "status", {}) or {}
    row = dict(kind="dmg", target=str(getattr(t, "name", "?")), ent=t, total=0, hp=0, stg=0, sp=0, hp_gain=0,
               stg_gain=0, hp_before=hp, hp_after=hp, hp_max=mhp, stg_before=stg, stg_after=stg, stg_max=mstg, note="")

    def done():
        row["note"] = "  ".join(notes)
        return row

    if getattr(t, "is_guarding", False):
        if getattr(t, "stream_guard_active", False):
            d = int(d * 0.85); notes.append("Guard x0.85")
        else:
            d = int(d * 0.75); notes.append("Guard x0.75")
    if st.get("vulnerable"):
        mult = max(s["value"] for s in st["vulnerable"])
        d = int(d * mult); notes.append(f"Vulnerable x{mult}")
    if st.get("fragile"):
        mult = 1 + 0.1 * len(st["fragile"])
        d = int(d * mult); notes.append(f"Fragile x{mult:.1f}")
    if getattr(t, "immortal_shield", False) and getattr(t, "immortal_hits", 0) > 0:
        notes.append("Immortal Shield blocks")
        return done()
    shield = _stat(t, "shield")
    if shield > 0:
        if d >= shield:
            d -= int(shield); notes.append("Shield breaks")
        else:
            notes.append(f"Shield absorbs {d}")
            return done()
    dr = _stat(t, "damage_reduction", 1.0)
    if dr < 1.0:
        d = int(d * dr); notes.append(f"DR x{dr}")
    if _has_passive(t, "Looming_Despair_II"):
        d = int(d * 0.75)
    stg_dmg = 0
    if stg > 0 and not _has_passive(t, "Undying_Resonance"):
        velvet = _has_passive(t, "A_Dark_Velvet_Suit")
        if d >= stg:
            absorbed = int(stg * 0.75) if velvet else stg
            stg_dmg = int(absorbed)
            d -= absorbed
            row["stg_after"] = 0
            if hp - d > 0:
                notes.append("STAGGER!")
        else:
            inc = int(d * 0.75) if velvet else d
            stg_dmg = int(inc)
            row["stg_after"] = int(stg - inc)
            d = 0
    hp_dmg = int(max(0, d))
    row["hp_after"] = max(0, hp - hp_dmg)
    row["hp"], row["stg"], row["total"] = hp_dmg, stg_dmg, hp_dmg + stg_dmg
    if row["hp_after"] <= 0:
        notes.append("KO!")
    return done()


def _heal_preview(t, hp_g, stg_g):
    hp, stg = _stat(t, "hp"), _stat(t, "stg")
    mhp, mstg = _stat(t, "max_hp", 1), _stat(t, "max_stg", 1)
    ha = min(mhp, hp + hp_g)
    sa = min(mstg, stg + stg_g) if hasattr(t, "stg") else stg
    return dict(kind="heal", target=str(getattr(t, "name", "?")), ent=t, total=0, hp=0, stg=0, sp=0,
                hp_gain=_n(ha - hp), stg_gain=_n(sa - stg), hp_before=hp, hp_after=ha, hp_max=mhp,
                stg_before=stg, stg_after=sa, stg_max=mstg, note="(HP full)" if ha >= mhp else "")


def _build_preview(user, skill, only):
    g = _game()
    st = skill.get("type", "")
    players, enemies = g.get_targets(g.players), g.get_targets(g.enemies)
    mine = any(user is p for p in g.players)
    foes, friends = (enemies, players) if mine else (players, enemies)
    rows = []
    if st in ("heal", "heal_ally"):
        hp_g, stg_g = (skill.get("heal", 0), 0) if st == "heal" else (skill.get("healHP", 0), skill.get("healSTG", 0))
        for t in ([only] if only is not None else friends):
            rows.append(_heal_preview(t, hp_g, stg_g))
        return rows
    if "scale" not in skill or (st == "transform" and skill.get("target") != "aoe"):
        return rows
    dmg = _calc_damage(user, skill)
    if st in ("aoe", "aoe_3", "transform"):
        cands = foes
    elif st == "aoe_all":
        cands = [t for t in foes + friends if t is not user]
    else:
        cands = g.get_valid_targets(foes)
    if only is not None:
        cands = [only] if any(only is c for c in cands) else []
    return [_dmg_preview(t, dmg) for t in cands]


def _actor_ent():
    if _turn_ent is not None and str(getattr(_turn_ent, "name", "")).strip() == current_turn_actor:
        return _turn_ent
    return _resolve(current_turn_actor) if current_turn_actor else None


def _set_preview(mode, key):
    global _preview, _preview_rows, _preview_title, _preview_note, _preview_sp, _preview_sp_text
    _clear_preview()
    if mode is None or key is None or not str(key).isdigit():
        return
    g = _game()
    user = _actor_ent()
    if g is None or user is None:
        return
    idx = int(key)
    only, st = None, ""
    if mode == "skill":
        names = list(getattr(user, "skills", []))
        if not 1 <= idx <= len(names):
            return
        skill = g.skills.get(g.normalize(names[idx - 1]))
        if not skill:
            return
        label = names[idx - 1]
    else:
        if not _chosen_skill:
            return
        user, skill, label = _chosen_skill
        pool = g.get_valid_targets(g.get_targets(g.enemies)) if mode == "target" else g.get_targets(g.players)
        if not 1 <= idx <= len(pool):
            return
        only = pool[idx - 1]
    rows = _build_preview(user, skill, only)
    st = skill.get("type", "")
    _preview_rows = rows
    _preview = {id(r["ent"]): r for r in rows}
    _preview_title = f"{user.name}  >  {label}"
    cost, gain = skill.get("sanity", 0) or 0, skill.get("sanity_gain", 0) or 0
    if (cost or gain) and hasattr(user, "sanity"):       # game: sanity -= cost (can go below 0), then += gain (max-capped)
        sp, smax = _stat(user, "sanity"), _stat(user, "max_sanity", 1)
        after = min(smax, sp - cost + gain)
        _preview_sp = {id(user): (sp, after)}
        _preview_sp_text = f"{user.name}  SANITY {_n(sp)} -> {_n(after)}" + ("  (not enough!)" if sp < cost else "")
    if only is None and st in ("single", "revert_attack") and len(rows) > 1:
        _preview_note = "Target not chosen yet - showing every enemy"
    elif st == "aoe_3":
        _preview_note = "Hits up to 3 random targets"
    elif not rows:
        _preview_note = "No damage / healing from this skill"


def _after_answer(mode, result):
    """Remember which skill was picked so the target prompt can preview it."""
    global _chosen_skill
    _clear_preview()
    if mode == "skill" and str(result).isdigit():
        g, user = _game(), _actor_ent()
        try:
            names = list(user.skills)
            nm = g.normalize(names[int(result) - 1])
            sk = g.skills.get(nm)
            _chosen_skill = (user, sk, names[int(result) - 1]) if sk else None
        except Exception:
            _chosen_skill = None



# ======================================================================
#  WIDGETS
# ======================================================================
def fit(font, text, width):
    """Trim text with '..' so it fits in `width` pixels."""
    if font.size(text)[0] <= width:
        return text
    while text and font.size(text + "..")[0] > width:
        text = text[:-1]
    return text + ".."


# ======================================================================
#  VISUAL POLISH: background, gradients, status chips, death animation, turn badge, screen shake
# ======================================================================
def _grad_round(w, h, top, bot, radius):
    """Rounded rectangle with a vertical gradient (RGBA colours)."""
    surf = pygame.Surface((w, h), pygame.SRCALPHA)
    for y in range(h):
        t = y / max(1, h - 1)
        col = tuple(int(top[i] + (bot[i] - top[i]) * t) for i in range(4))
        pygame.draw.line(surf, col, (0, y), (w, y))
    mask = pygame.Surface((w, h), pygame.SRCALPHA)
    pygame.draw.rect(mask, (255, 255, 255, 255), (0, 0, w, h), border_radius=radius)
    surf.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
    return surf


_bg_cache = {}
_rng = random.Random(7)
_EMBERS = [(_rng.uniform(0, WIDTH), _rng.uniform(0, HEIGHT), _rng.uniform(8, 26), _rng.uniform(0, 6.28),
            _rng.choice((1, 1, 2, 2, 3)), _rng.random() < 0.7) for _ in range(46)]


def _glow(surf, center, radius, rgb, peak):
    """Soft round glow: concentric circles, brighter towards the middle (pygame.draw overwrites, so big -> small)."""
    steps = 28
    for i in range(steps):
        r = int(radius * (1 - i / steps))
        a = int(peak * (i / steps) ** 2)
        pygame.draw.circle(surf, (rgb[0], rgb[1], rgb[2], a), center, max(1, r))


def _build_ring(size):
    """A big rune circle (rings + tick marks + a hexagram) on a transparent surface; it is rotated slowly."""
    ring = pygame.Surface((size, size), pygame.SRCALPHA)
    c, R = size // 2, size // 2 - 4
    col = (140, 150, 255)
    for r, w, a in ((R, 2, 60), (R - 14, 1, 40), (int(R * 0.72), 2, 46), (int(R * 0.38), 1, 40)):
        pygame.draw.circle(ring, col + (a,), (c, c), r, w)
    for k in range(72):                                   # tick marks between the two outer rings
        ang = k * math.pi / 36
        r0, r1 = R - 14, R - (4 if k % 6 else 0)
        pygame.draw.line(ring, col + (50 if k % 6 else 90,),
                         (c + r0 * math.cos(ang), c + r0 * math.sin(ang)), (c + r1 * math.cos(ang), c + r1 * math.sin(ang)), 1)
    rr = int(R * 0.72)
    for off in (0, math.pi / 6):                          # two triangles = hexagram
        pts = [(c + rr * math.cos(off + math.pi / 2 + k * 2 * math.pi / 3),
                c + rr * math.sin(off + math.pi / 2 + k * 2 * math.pi / 3)) for k in range(3)]
        pygame.draw.polygon(ring, col + (44,), pts, 1)
    return ring


_bg_rng = random.Random(11)
_STARS = [(_bg_rng.uniform(0, WIDTH), _bg_rng.uniform(0, HEIGHT * 0.8), _bg_rng.uniform(0, 6.28),
           _bg_rng.choice((1, 1, 1, 2))) for _ in range(90)]


def draw_background():
    """Night scene behind the panels: deep gradient, blue (heroes) / magenta (enemies) glows, a faint diamond
    lattice, a slowly turning rune circle, drifting mist, twinkling stars, ruined towers and rising embers."""
    bg = _bg_cache.get("bg2")
    if bg is None:
        bg = pygame.Surface((WIDTH, HEIGHT))
        for y in range(HEIGHT):
            t = y / HEIGHT
            pygame.draw.line(bg, (int(26 - 16 * t), int(22 - 13 * t), int(52 - 34 * t)), (0, y), (WIDTH, y))
        lay = pygame.Surface((WIDTH, HEIGHT), pygame.SRCALPHA)
        _glow(lay, (175, 300), 360, (70, 110, 255), 62)       # heroes' side
        _glow(lay, (500, 300), 360, (230, 60, 170), 52)       # enemies' side
        _glow(lay, (885, 690), 380, (255, 160, 70), 40)       # warm light low on the right
        _glow(lay, (560, 20), 300, (120, 90, 255), 36)        # cold light from above
        bg.blit(lay, (0, 0))
        lat = pygame.Surface((WIDTH, HEIGHT), pygame.SRCALPHA)
        step = 52
        for x in range(-HEIGHT, WIDTH, step):                 # diamond lattice
            pygame.draw.line(lat, (130, 140, 230, 16), (x, 0), (x + HEIGHT, HEIGHT))
            pygame.draw.line(lat, (130, 140, 230, 16), (x + HEIGHT, 0), (x, HEIGHT))
        bg.blit(lat, (0, 0))
        sil = pygame.Surface((WIDTH, HEIGHT), pygame.SRCALPHA)  # ruined towers / ridge along the bottom
        rg = random.Random(5)
        ridge = [(0, HEIGHT)]
        for x in range(0, WIDTH + 40, 40):
            ridge.append((x, HEIGHT - 70 - rg.randint(0, 55)))
        ridge.append((WIDTH, HEIGHT))
        pygame.draw.polygon(sil, (6, 6, 12, 235), ridge)
        for tx in (60, 250, 470, 700, 930, 1060):
            th, tw = rg.randint(120, 190), rg.randint(26, 40)
            base = HEIGHT - 60
            pygame.draw.rect(sil, (7, 7, 14, 235), (tx, base - th, tw, th + 60))
            pygame.draw.polygon(sil, (7, 7, 14, 235), [(tx - 4, base - th), (tx + tw / 2, base - th - 34), (tx + tw + 4, base - th)])
            for wy in range(base - th + 18, base - 10, 34):   # tiny lit windows
                if rg.random() < 0.55:
                    pygame.draw.rect(sil, (255, 190, 100, 170), (tx + tw / 2 - 2, wy, 4, 7))
        pygame.draw.circle(sil, (205, 210, 255, 150), (1000, 120), 30)          # moon
        pygame.draw.circle(sil, (14, 14, 34, 255), (1012, 112), 28)
        bg.blit(sil, (0, 0))
        vig = pygame.Surface((WIDTH, HEIGHT), pygame.SRCALPHA)
        for i in range(46):
            pygame.draw.rect(vig, (0, 0, 0, int(95 * (1 - i / 46.0) ** 2)), (i, i, WIDTH - 2 * i, HEIGHT - 2 * i), width=1)
        bg.blit(vig, (0, 0))
        _bg_cache["bg2"] = bg
        _bg_cache["ring"] = _build_ring(520)
        mist = pygame.Surface((520, 300), pygame.SRCALPHA)
        _glow(mist, (260, 150), 150, (150, 160, 230), 26)
        _bg_cache["mist"] = pygame.transform.smoothscale(mist, (700, 260))
    screen.blit(bg, (0, 0))
    t = _t()
    for sx, sy, ph, sz in _STARS:                                 # twinkling stars
        a = 40 + 110 * (0.5 + 0.5 * math.sin(t * 1.3 + ph))
        _blit_circle((sx, sy), sz, (210, 220, 255), a)
    rot = pygame.transform.rotate(_bg_cache["ring"], (t * 2.5) % 360)       # slowly turning rune circle
    screen.blit(rot, rot.get_rect(center=(WIDTH // 2, HEIGHT // 2 - 10)))
    for k in range(3):                                            # drifting mist bands
        mx = ((t * (8 + 5 * k) + k * 420) % (WIDTH + 700)) - 350
        my = 150 + k * 190 + 14 * math.sin(t * 0.4 + k)
        mist = _bg_cache["mist"]
        screen.blit(mist, (int(mx - mist.get_width() / 2), int(my - mist.get_height() / 2)))
    for x0, y0, spd, ph, sz, warm in _EMBERS:
        y = (y0 - t * spd) % (HEIGHT + 20) - 10
        x = x0 + 14 * math.sin(t * 0.6 + ph)
        a = 45 + 90 * (0.5 + 0.5 * math.sin(t * 1.7 + ph))
        _blit_circle((x, y), sz, (255, 190, 110) if warm else (140, 175, 255), a)


_STATUS_COL = [("stun", (235, 200, 70)), ("bleed", (225, 70, 70)), ("burn", (240, 130, 50)),
               ("poison", (120, 205, 90)), ("vulner", (230, 110, 170)), ("fragile", (230, 110, 170)),
               ("atk", (110, 210, 130)), ("def", (110, 180, 235)), ("down", (175, 125, 235))]


def _status_chips(e):
    """[(text, colour)] for the active status effects (read from e.status, whatever its shape)."""
    out = []
    try:
        st = getattr(e, "status", None)
        if isinstance(st, dict):
            for k, v in st.items():
                if not v:
                    continue
                n = len(v) if isinstance(v, (list, tuple)) else 1
                col = (150, 160, 190)
                for key, c in _STATUS_COL:
                    if key in str(k).lower():
                        col = c
                        break
                out.append((str(k).replace("_", " ").title()[:10] + (f" x{n}" if n > 1 else ""), col))
    except Exception:
        return []
    return out


_alive_prev = {}      # id(entity) -> was alive last frame
_death = {}           # id -> {"d0": when the death animation starts, "crack": bool, "burst": bool, "burst_t": time}
_shatter = {}         # id -> {"t0", "pieces"}  glass pieces of a monster card that has broken
_cracks = {}          # id -> crack lines (card-local coordinates)
_ghosts = {}          # id -> {"ent", "slot", "enemy", "t0"}  dead units the game already removed but we still draw
_ghost_done = set()
_last_display = {}    # True/False (is_enemy) -> the list of units drawn last frame (so we notice who disappeared)
CRACK_T = 0.30        # seconds of cracking before the card breaks
GLASS_T = 1.35        # seconds the glass pieces fly / fall


def _hit_end(eid):
    """Time of the latest hit effect scheduled on this unit (the death waits until the blow has landed)."""
    t = 0.0
    for f in _fx:
        if f["id"] == eid and f["k"] in ("slash", "float", "shake", "flash"):
            t = max(t, f["t0"])
    return t


def _begin_death(eid, is_enemy, now):
    _death[eid] = {"d0": now + 0.9, "crack": False, "burst": False, "burst_t": 0.0}
    _shatter.pop(eid, None)
    _cracks.pop(eid, None)


def _spawn_burst(eid, is_enemy):
    """Flash / ring / screen shake / lights / DEFEATED stamp at the moment the unit breaks."""
    base = (205, 85, 85) if is_enemy else (120, 150, 235)
    _add_fx("flash", eid, 0, 0.35, color=(255, 255, 255), alpha=230)
    _add_fx("ring", eid, 0, 0.7, color=(255, 90, 90) if is_enemy else (140, 170, 255))
    _add_fx("screenshake", 0, 0, 0.45, amp=9)
    if not is_enemy:
        _add_fx("shake", eid, 0, 0.5, amp=12)
    _add_fx("death", eid, 0, 1.5, color=base, label="DEFEATED" if is_enemy else "DOWN",
            parts=([] if is_enemy else [(random.uniform(0, 6.283), random.uniform(40, 150), random.uniform(3, 7),
                                         random.uniform(-1, 1)) for _ in range(34)]),
            souls=[(random.uniform(-50, 50), random.uniform(50, 110), random.uniform(0, 0.4)) for _ in range(10)])


def _make_cracks(eid, w, h):
    ix, iy = w * random.uniform(0.35, 0.65), h * random.uniform(0.35, 0.65)
    rays = []
    for _ in range(11):
        ang = random.uniform(0, 6.283)
        x, y = ix, iy
        pts = [(x, y)]
        for _ in range(4):
            ang += random.uniform(-0.5, 0.5)
            ln = random.uniform(18, 42)
            x, y = x + math.cos(ang) * ln, y + math.sin(ang) * ln
            pts.append((x, y))
        rays.append(pts)
    _cracks[eid] = (rays, (ix, iy))


def _draw_cracks(eid, card, p):
    """White crack lines spreading from the point of impact."""
    data = _cracks.get(eid)
    if not data:
        return
    prev = screen.get_clip()
    screen.set_clip(card)
    for pts in data[0]:
        n = len(pts) - 1
        reach = max(0.0, min(1.0, p)) * n
        for i in range(n):
            if reach <= i:
                break
            f = min(1.0, reach - i)
            a = (card.x + pts[i][0], card.y + pts[i][1])
            b = (a[0] + (pts[i + 1][0] - pts[i][0]) * f, a[1] + (pts[i + 1][1] - pts[i][1]) * f)
            pygame.draw.line(screen, (250, 252, 255), a, b, 2)
    screen.set_clip(prev)


def _build_glass(snap, w, h, impact):
    """Cut the picture of the card into ~64 triangular glass pieces that fly away from the impact point."""
    cols, rows = 8, 4
    pts = []
    for r in range(rows + 1):
        line = []
        for c in range(cols + 1):
            jx = random.uniform(-0.3, 0.3) * w / cols if 0 < c < cols else 0
            jy = random.uniform(-0.3, 0.3) * h / rows if 0 < r < rows else 0
            line.append((c * w / cols + jx, r * h / rows + jy))
        pts.append(line)
    pieces = []
    for r in range(rows):
        for c in range(cols):
            a, b, c2, d = pts[r][c], pts[r][c + 1], pts[r + 1][c + 1], pts[r + 1][c]
            tris = ((a, b, c2), (a, c2, d)) if (r + c) % 2 == 0 else ((a, b, d), (b, c2, d))
            for tri in tris:
                xs, ys = [p[0] for p in tri], [p[1] for p in tri]
                x0, y0 = int(min(xs)), int(min(ys))
                bw, bh = max(2, int(max(xs)) + 1 - x0), max(2, int(max(ys)) + 1 - y0)
                piece = pygame.Surface((bw, bh), pygame.SRCALPHA)
                piece.blit(snap, (0, 0), area=pygame.Rect(x0, y0, bw, bh))
                local = [(px - x0, py - y0) for px, py in tri]
                mask = pygame.Surface((bw, bh), pygame.SRCALPHA)
                pygame.draw.polygon(mask, (255, 255, 255, 255), local)
                piece.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
                pygame.draw.polygon(piece, (235, 245, 255, 210), local, 1)          # bright glass edge
                cx, cy = x0 + bw / 2.0, y0 + bh / 2.0
                dxv, dyv = cx - impact[0], cy - impact[1]
                dist = math.hypot(dxv, dyv) + 1.0
                push = random.uniform(110, 300) * (0.55 + 90.0 / (dist + 90.0))
                pieces.append({"surf": piece, "cx": cx, "cy": cy, "vx": dxv / dist * push,
                               "vy": dyv / dist * push * 0.8 - random.uniform(70, 210),
                               "spin": random.uniform(-6.0, 6.0)})
    return pieces


def _draw_glass(sh, card, clip, now):
    age = now - sh["t0"]
    if age > GLASS_T:
        return
    alpha = int(255 * max(0.0, min(1.0, (GLASS_T - age) / (GLASS_T * 0.45))))
    prev = screen.get_clip()
    screen.set_clip(clip)
    for pc in sh["pieces"]:
        x = card.x + pc["cx"] + pc["vx"] * age
        y = card.y + pc["cy"] + pc["vy"] * age + 520 * age * age
        rs = pygame.transform.rotate(pc["surf"], math.degrees(pc["spin"] * age))
        try:
            rs.set_alpha(alpha)
        except Exception:
            pass
        screen.blit(rs, rs.get_rect(center=(int(x), int(y))))
    if age < 0.14:                                   # white flash at the moment it breaks
        ov = pygame.Surface(card.size, pygame.SRCALPHA)
        ov.fill((255, 255, 255, int(190 * (1 - age / 0.14))))
        screen.blit(ov, card)
    screen.set_clip(prev)


_screen_fade = {"t0": None, "surf": None, "scaled": None}


def _screen_offset():
    """Whole-screen shake (big hits and knock-outs)."""
    now = _t()
    ox = oy = 0.0
    for f in _fx:
        if f["k"] == "screenshake" and now >= f["t0"]:
            p = (now - f["t0"]) / f["dur"]
            if p < 1:
                a = f["amp"] * (1 - p) ** 2
                ox += math.sin(p * 70) * a
                oy += math.cos(p * 55) * a
    return ox, oy


_turn_badge = {"n": None, "t": 0.0}


def draw_turn_badge():
    """'TURN n' tab hanging from the top-right corner. Pops when the turn number changes."""
    g = _game()
    n = getattr(g, "battle_round", None) if g is not None else None
    if n is None:
        return
    now = _t()
    if _turn_badge["n"] != n:
        _turn_badge["n"], _turn_badge["t"] = n, now
    pop = max(0.0, 1 - (now - _turn_badge["t"]) / 0.6)
    w, h = 118 + int(12 * pop), 26 + int(4 * pop)
    rect = pygame.Rect(WIDTH - 20 - w, -12, w, h + 12)
    pygame.draw.rect(screen, (52, 48, 14), rect, border_radius=9)
    if pop > 0:
        ov = pygame.Surface(rect.size, pygame.SRCALPHA)
        pygame.draw.rect(ov, (255, 240, 130, int(120 * pop)), ov.get_rect(), border_radius=9)
        screen.blit(ov, rect)
    pygame.draw.rect(screen, COLOR_TEXT_GOLD, rect, width=2, border_radius=9)
    txt = font_main.render(f"TURN {n}", True, (255, 245, 170))
    screen.blit(txt, (rect.centerx - txt.get_width() / 2, 3))


class Button:
    """Menu button. Long labels like  'Skill [SAN: -10][ACT: -1][SINGLE]'  are drawn on two lines.
    disabled=True -> greyed out, can't be hovered or clicked (e.g. skill still locked).
    Buttons slide in one after another when a menu appears, and glow when hovered."""

    def __init__(self, x, y, width, height, text, return_val, disabled=False):
        self.text = text
        self.return_val = return_val
        self.disabled = disabled
        self.is_hovered = False
        self.main, self.detail = text, ""
        if " [" in text:
            self.main, rest = text.split(" [", 1)
            self.detail = "[" + rest
        if self.detail:
            height = max(height, 50)
        self.rect = pygame.Rect(x, y, width, height)
        self.born = time.time() + max(0, y - 60) / 1800.0       # lower buttons start a little later

    def draw(self, surface, scroll_y=0):
        age = time.time() - self.born
        if age < 0:
            return
        e = min(1.0, age / 0.24)
        dx = int((1 - e) ** 3 * 34)
        r = self.rect.move(dx, -scroll_y)
        hov = self.is_hovered and not self.disabled
        if hov:
            glow = pygame.Surface((r.width + 12, r.height + 12), pygame.SRCALPHA)
            pygame.draw.rect(glow, (250, 230, 90, 60), glow.get_rect(), border_radius=10)
            surface.blit(glow, (r.x - 6, r.y - 6))
        bg = (30, 32, 42) if self.disabled else (COLOR_BTN_HOVER if hov else COLOR_BTN_NORMAL)
        border = (60, 63, 78) if self.disabled else (COLOR_TEXT_GOLD if hov else COLOR_BTN_BORDER)
        main_col = COLOR_TEXT_MUTED if self.disabled else (COLOR_TEXT_GOLD if hov else COLOR_TEXT_WHITE)
        pygame.draw.rect(surface, bg, r, border_radius=6)
        pygame.draw.rect(surface, border, r, width=2, border_radius=6)
        acc = COLOR_TEXT_GOLD if hov else ((48, 52, 68) if self.disabled else (82, 95, 135))
        pygame.draw.rect(surface, acc, (r.x + 3, r.y + 7, 4, r.height - 14), border_radius=2)
        w = r.width - 30
        if self.detail:
            t1 = font_main.render(fit(font_main, self.main, w), True, main_col)
            t2 = font_sub.render(fit(font_sub, self.detail, w), True, COLOR_TEXT_MUTED)
            surface.blit(t1, (r.x + 16, r.y + 6))
            surface.blit(t2, (r.x + 16, r.y + 27))
        else:
            t = font_main.render(fit(font_main, self.text, w), True, main_col)
            surface.blit(t, t.get_rect(midleft=(r.x + 16, r.centery)))

    def check_hover(self, pos, scroll_y=0):
        self.is_hovered = (not self.disabled) and self.rect.move(0, -scroll_y).collidepoint(pos)
        return self.is_hovered


def draw_stat_bar(surface, x, y, width, height, label, cur, mx, color, pv=None, inline_w=None):
    draw_stat_bar2(surface, x, y, width, height, label, cur, cur, mx, color, pv, inline_w)


_panel_cache = {}


def panel(rect, title, title_color):
    key = (rect.width, rect.height, tuple(title_color))
    surf = _panel_cache.get(key)
    if surf is None:                                   # built once: shadow + gradient + border + coloured top line
        m = 8
        surf = pygame.Surface((rect.width + 2 * m, rect.height + 2 * m), pygame.SRCALPHA)
        pygame.draw.rect(surf, (0, 0, 0, 55), (m - 2, m + 2, rect.width + 4, rect.height + 4), border_radius=14)
        pygame.draw.rect(surf, (0, 0, 0, 70), (m + 1, m + 5, rect.width, rect.height), border_radius=13)
        body = _grad_round(rect.width, rect.height, (37, 39, 62, 214), (20, 21, 34, 214), 10)
        pygame.draw.rect(body, (62, 68, 94, 255), body.get_rect(), width=2, border_radius=10)
        pygame.draw.rect(body, (255, 255, 255, 14), body.get_rect().inflate(-6, -6), width=1, border_radius=8)
        pygame.draw.line(body, (title_color[0], title_color[1], title_color[2], 215), (16, 2), (rect.width - 16, 2), 2)
        surf.blit(body, (m, m))
        _panel_cache[key] = surf
    screen.blit(surf, (rect.x - 8, rect.y - 8))
    screen.blit(font_title.render(title, True, title_color), (rect.x + 15, rect.y + 10))


def draw_stat_bar2(surface, x, y, width, height, label, shown, actual, mx, color, pv=None, inline_w=None):
    """Stat bar with: a draining trail (light = just lost, green = just healed) and, while hovering a
    skill, a pulsing gold segment (loss) / green segment (gain) showing the predicted result."""
    pcol = COLOR_TEXT_WHITE
    changed = pv is not None and int(pv) != int(actual)
    if changed:
        pcol = COLOR_TEXT_GOLD if pv < actual else COLOR_HEAL
    if inline_w:                                   # compact card: label on the left, bar on the right
        txt = f"{label} {int(actual)}>{int(pv)}" if changed else f"{label} {int(round(shown))}/{int(mx)}"
        surface.blit(font_sub.render(fit(font_sub, txt, inline_w - 4), True, pcol), (x, y - 4))
        x += inline_w
        width -= inline_w
    else:
        txt = f"{label}: {int(round(shown))}/{int(mx)}"
        if changed:
            txt += f"  -> {int(pv)}"
        surface.blit(font_sub.render(fit(font_sub, txt, width + 6), True, pcol), (x, y - 15))
    bg = pygame.Rect(x, y, width, height)
    pygame.draw.rect(surface, (46, 34, 72) if color == COLOR_SP else (20, 20, 25), bg, border_radius=3)
    if mx > 0:
        r_show = max(0.0, min(1.0, shown / mx))
        r_act = max(0.0, min(1.0, actual / mx))
        lo, hi = min(r_show, r_act), max(r_show, r_act)
        if int(width * lo) > 0:
            fw = int(width * lo)
            pygame.draw.rect(surface, color, (x, y, fw, height), border_radius=3)
            shine = pygame.Surface((fw, max(1, height // 2)), pygame.SRCALPHA)
            shine.fill((255, 255, 255, 62))
            surface.blit(shine, (x, y))
        if hi > lo:
            trail = (255, 235, 210) if r_show > r_act else COLOR_HEAL
            pygame.draw.rect(surface, trail, (x + int(width * lo), y, max(1, int(width * (hi - lo))), height))
        if pv is not None and int(pv) != int(actual):
            r_pv = max(0.0, min(1.0, pv / mx))
            a, b = min(r_pv, r_act), max(r_pv, r_act)
            seg = pygame.Rect(x + int(width * a), y, max(2, int(width * (b - a))), height)
            pulse = 0.55 + 0.45 * math.sin(_t() * 7)
            base = COLOR_TEXT_GOLD if pv < actual else COLOR_HEAL
            s = pygame.Surface(seg.size, pygame.SRCALPHA)
            s.fill((base[0], base[1], base[2], int(255 * pulse)))
            surface.blit(s, seg)
    if width >= 60:                                # faint 25 / 50 / 75 % marks
        for q in (0.25, 0.5, 0.75):
            tx = x + int(width * q)
            pygame.draw.line(surface, (12, 12, 18), (tx, y), (tx, y + height - 1))
    pygame.draw.rect(surface, COLOR_SP_EDGE if color == COLOR_SP else COLOR_PANEL_BORDER, bg, width=1, border_radius=3)


_card_bg = {}


def draw_entity_cards(rect, entities, is_enemy):
    now = _t()
    key = bool(is_enemy)
    _remember()
    # --- units the game already removed (dead monsters) stay on screen until their death animation is over ---
    cur = list(entities)
    cur_ids = {id(x) for x in cur}
    for idx, x in enumerate(_last_display.get(key, [])):
        xid = id(x)
        if xid not in cur_ids and xid not in _ghosts and xid not in _ghost_done and _stat(x, "hp") <= 0:
            _ghosts[xid] = {"ent": x, "slot": idx, "enemy": key, "t0": now}
            if _alive_prev.get(xid) is not False and xid not in _death:
                _alive_prev[xid] = False
                _begin_death(xid, key, now)
    for xid in list(_ghosts):
        g = _ghosts[xid]
        if xid in cur_ids:
            del _ghosts[xid]
            continue
        if g["enemy"] != key:
            continue
        sh, ds = _shatter.get(xid), _death.get(xid)
        if (now - g["t0"] > 12) or (sh is not None and now - sh["t0"] > GLASS_T) or \
                (not key and ds is not None and ds["burst"] and now - ds["burst_t"] > 2.0):
            del _ghosts[xid]
            _ghost_done.add(xid)
    display = list(cur)
    for g in sorted([g for g in _ghosts.values() if g["enemy"] == key], key=lambda g: g["slot"]):
        display.insert(min(g["slot"], len(display)), g["ent"])
    _last_display[key] = list(display)

    if not display:
        screen.blit(font_sub.render("(none yet)", True, COLOR_TEXT_MUTED), (rect.x + 15, rect.y + 50))
        return
    n = len(display)
    gap = 8
    card_h = max(78, min(130, int((rect.height - 55 - (n - 1) * gap) / n)))
    compact = card_h < 116                          # many units: smaller card, bars with the label inline
    for i, e in enumerate(display):
        cy0 = rect.y + 45 + i * (card_h + gap)
        if cy0 + card_h > rect.bottom - 5:
            break                                   # more units than fit on screen
        eid = id(e)
        name = str(getattr(e, "name", "?"))
        hp, mhp = _stat(e, "hp"), _stat(e, "max_hp", 1)
        alive = hp > 0
        prev = _alive_prev.get(eid)                 # death animation: starts when HP reaches 0
        if prev is None:
            _alive_prev[eid] = alive
        elif prev and not alive:
            _alive_prev[eid] = False
            _begin_death(eid, is_enemy, now)
        elif alive and not prev:
            _alive_prev[eid] = True
            for dct in (_death, _shatter, _cracks, _ghosts):
                dct.pop(eid, None)
            _ghost_done.discard(eid)
        ds = _death.get(eid)
        burst_due = False
        dp = 0.0
        card_w = rect.width - 20
        if ds is not None:
            if now < ds["d0"]:                      # wait until the killing blow has landed + the HP bar drained
                ds["d0"] = max(ds["d0"], _hit_end(eid) + 0.5)
            if now >= ds["d0"]:
                if not ds["crack"]:
                    ds["crack"] = True
                    if is_enemy:
                        _add_fx("shake", eid, 0, CRACK_T, amp=6)
                        _make_cracks(eid, card_w, card_h)
                    else:
                        ds["burst"], ds["burst_t"] = True, now
                        _spawn_burst(eid, False)
                if is_enemy and not ds["burst"] and now >= ds["d0"] + CRACK_T:
                    ds["burst"], ds["burst_t"] = True, now
                    burst_due = True
                if not is_enemy:
                    dp = max(0.0, min(1.0, (now - ds["d0"]) / 0.9))
        dx, dy = _ent_offset(eid, now)              # lunge / hit-shake
        ox, cy = int(dx), cy0 + int(dy) + int(10 * dp)
        pv = _preview.get(eid)
        card = pygame.Rect(rect.x + 10 + ox, cy, card_w, card_h)
        _card_rects[eid] = card
        sh = _shatter.get(eid)
        if sh is not None:                          # the card is broken: only the falling glass is drawn
            _draw_glass(sh, card, rect, now)
            continue
        active = (name == current_turn_actor and alive
                  and (_turn_ent is None or str(getattr(_turn_ent, "name", "")) != name or _turn_ent is e))
        bgk = (card.width, card.height, is_enemy)
        bgs = _card_bg.get(bgk)
        if bgs is None:
            top, bot = (((70, 28, 58, 255), (36, 15, 32, 255)) if is_enemy else ((30, 44, 88, 255), (16, 22, 46, 255)))
            bgs = _card_bg[bgk] = _grad_round(card.width, card.height, top, bot, 7)
        screen.blit(bgs, card)
        if active:                                   # pulsing gold glow around the unit whose turn it is
            pulse = 0.5 + 0.5 * math.sin(now * 3.2)
            gl = pygame.Surface((card.width + 16, card.height + 16), pygame.SRCALPHA)
            pygame.draw.rect(gl, (250, 230, 90, int(55 + 70 * pulse)), gl.get_rect(), width=7, border_radius=12)
            pygame.draw.rect(gl, (250, 230, 90, int(90 + 70 * pulse)), (5, 5, card.width + 6, card.height + 6),
                             width=2, border_radius=9)
            screen.blit(gl, (card.x - 8, card.y - 8))
        if pv is not None:
            bcol, bw = COLOR_TEXT_GOLD, 3
        elif active:
            bcol, bw = COLOR_TEXT_GOLD, 3
        else:
            bcol, bw = ((160, 55, 125) if is_enemy else (65, 100, 175)), 1
        pygame.draw.rect(screen, bcol, card, width=bw, border_radius=6)
        pygame.draw.rect(screen, COLOR_TEXT_GOLD if active else (COLOR_ENEMY if is_enemy else COLOR_ALLY),
                         (card.x + 2, card.y + 9, 4 if active else 3, card.height - 18), border_radius=2)   # role stripe

        box = pygame.Rect(card.x + 5, cy + 8, card_h - 16, card_h - 16)
        pic = _scaled_portrait(name, is_enemy, box.size)
        if pic is not None:
            screen.blit(pic, box)
        else:
            pygame.draw.rect(screen, (50, 30, 35) if is_enemy else (40, 45, 60), box, border_radius=4)
            t = font_sub.render("Enemy" if is_enemy else "Hero", True, COLOR_TEXT_MUTED)
            screen.blit(t, t.get_rect(center=box.center))
        pygame.draw.rect(screen, COLOR_TEXT_GOLD if active else (COLOR_ENEMY if is_enemy else COLOR_ALLY), box,
                         width=2 if active else 1, border_radius=4)
        for ci, (ctxt, ccol) in enumerate(_status_chips(e)[:2 if compact else 3]):       # status effects
            ts = font_sub.render(ctxt, True, (255, 255, 255))
            cw, chh = int(ts.get_width()) + 10, 16
            cx0, cy1 = box.x + 3, box.bottom - 3 - (ci + 1) * (chh + 2)
            pill = pygame.Surface((cw, chh), pygame.SRCALPHA)
            pygame.draw.rect(pill, (8, 8, 14, 205), pill.get_rect(), border_radius=6)
            pygame.draw.rect(pill, (ccol[0], ccol[1], ccol[2], 255), pill.get_rect(), width=1, border_radius=6)
            screen.blit(pill, (cx0, cy1))
            screen.blit(ts, (cx0 + 5, cy1 - 1))

        nx = box.right + 10
        nw = card.right - nx - 8
        label = name + ("" if alive or (is_enemy and ds is not None) else "  (down)")
        name_w = nw - (66 if active else 0)                       # leave room for the TURN tag
        screen.blit(font_main.render(fit(font_main, label, name_w), True,
                                     (COLOR_TEXT_GOLD if active else COLOR_TEXT_WHITE) if alive else COLOR_TEXT_MUTED),
                    (nx, cy + (3 if compact else 6)))
        if active:                                                # "TURN" tag: whose turn it is, at a glance
            tag = pygame.Rect(card.right - 66, card.y + 4, 60, 18)
            pygame.draw.rect(screen, COLOR_TEXT_GOLD, tag, border_radius=9)
            pygame.draw.polygon(screen, (40, 36, 8), [(tag.x + 9, tag.y + 4), (tag.x + 9, tag.y + 14), (tag.x + 17, tag.y + 9)])
            tt = font_sub.render("TURN", True, (40, 36, 8))
            screen.blit(tt, (tag.x + 22, tag.y - 1))
        d = _disp_vals(e)
        pv_hp = pv["hp_after"] if pv is not None and pv["hp_after"] != pv["hp_before"] else None
        pv_stg = pv["stg_after"] if pv is not None and pv["stg_after"] != pv["stg_before"] else None
        sp_pv = _preview_sp.get(eid)
        pv_sp = sp_pv[1] if sp_pv is not None and sp_pv[1] != sp_pv[0] else None
        bars = [("HP", d["hp"], hp, mhp, COLOR_HP, pv_hp)]
        if hasattr(e, "stg"):
            bars.append(("STG", d["stg"], _stat(e, "stg"), _stat(e, "max_stg", 1), COLOR_STG, pv_stg))
        if hasattr(e, "ap"):
            bars.append(("AP", None, _stat(e, "ap"), _stat(e, "max_ap", 1), COLOR_AP, None))
        if hasattr(e, "sanity"):
            bars.append(("SANITY", None, _stat(e, "sanity"), max(1, _stat(e, "max_sanity", 1)), COLOR_SP, pv_sp))
        den = max(1, len(bars) - 1)
        if compact:
            by0, inline = 28, 96
            stride = max(13, min(20, (card_h - by0 - 8 - 3) // den))
        else:
            by0, inline, stride = 38, None, 26
            if by0 + den * stride + 8 > card_h - 4:
                stride = max(22, (card_h - 4 - 8 - by0) // den)
        for bi, (lbl, shown, cur, mx, colr, pvv) in enumerate(bars):
            by = by0 + bi * stride
            if by + 8 > card_h - 2:
                break                                # card too small for this bar
            draw_stat_bar2(screen, nx, cy + by, nw, 8, lbl, cur if shown is None else shown, cur, mx, colr,
                           pvv, inline)

        if is_enemy and ds is not None and ds["crack"] and not ds["burst"]:      # cracks spreading over the card
            _draw_cracks(eid, card, (now - ds["d0"]) / CRACK_T)
        if burst_due:                               # BREAK: photograph the card, cut it into glass, throw it
            snap = pygame.Surface(card.size)
            snap.blit(screen, (0, 0), area=card)
            impact = _cracks.get(eid, (None, (card.width / 2.0, card.height / 2.0)))[1]
            _shatter[eid] = {"t0": now, "pieces": _build_glass(snap, card.width, card.height, impact)}
            _spawn_burst(eid, True)
            continue

        if alive and not active and current_turn_actor and ds is None:      # not their turn: slightly dimmer
            ov = pygame.Surface(card.size, pygame.SRCALPHA)
            pygame.draw.rect(ov, (0, 0, 10, 70), ov.get_rect(), border_radius=6)
            screen.blit(ov, card)

        col, a = _ent_flash(eid, now)               # red hit flash / green heal flash
        if a > 0:
            ov = pygame.Surface(card.size, pygame.SRCALPHA)
            pygame.draw.rect(ov, (col[0], col[1], col[2], a), ov.get_rect(), border_radius=6)
            screen.blit(ov, card)
        if not alive:                                # knocked-out units fade to a dim card
            dim = 125 if ds is None else int(135 * dp)
            if dim > 0:
                ov = pygame.Surface(card.size, pygame.SRCALPHA)
                pygame.draw.rect(ov, (0, 0, 0, dim), ov.get_rect(), border_radius=6)
                screen.blit(ov, card)


# ======================================================================
#  COMBAT LOG (word-wrapped) + ACTION REPORT BOX
# ======================================================================
_wrap_cache = {}


def _wrap(font, text, width):
    """Split one log line into pieces that fit `width` px (breaks at spaces, else anywhere)."""
    key = (id(font), text, width)
    if key in _wrap_cache:
        return _wrap_cache[key]
    if len(_wrap_cache) > 2000:
        _wrap_cache.clear()
    out, cur = [], ""
    indent = "  "
    for word in re.findall(r"\S+\s*", text) or [text]:
        trial = cur + word
        if font.size(trial.rstrip())[0] <= width:
            cur = trial
            continue
        if cur:
            out.append(cur.rstrip())
            cur = indent
            trial = cur + word
            if font.size(trial.rstrip())[0] <= width:
                cur = trial
                continue
        for ch in word:                              # one long word / Thai text without spaces
            if font.size((cur + ch).rstrip())[0] > width and cur.strip():
                out.append(cur.rstrip())
                cur = indent
            cur += ch
    if cur.strip() or not out:
        out.append(cur.rstrip())
    _wrap_cache[key] = out
    return out


def _log_color(line):
    if line.startswith("->"):
        return COLOR_TEXT_GOLD
    if line.startswith(">"):
        return COLOR_TEXT_MUTED
    return COLOR_TEXT_WHITE


COLOR_DMG = COLOR_HP


def _right_text(font, text, color, right, y):
    s = font.render(text, True, color)
    screen.blit(s, (right - s.get_width(), y))
    return s.get_width()


LOG_RECT = pygame.Rect(20, 510, 640, 190)
_log_scroll = 0                  # how many rows we are scrolled up from the newest line (0 = follow newest)
_log_cache = {"ver": -1, "w": 0, "rows": []}
_log_last_total = 0

# Menu / prompt noise that is NOT shown in the visible log (the raw lines are still kept, because the
# GUI reads them to build the buttons). What stays: what the monsters / we did, damage, heals, DOT, status.
_NOISE = [
    re.compile(r"^\s*(\d+|[A-Za-z])\s*[.:)]\s+\S"),            # "1. Attack", "2: Skill [...]", target / ally lists
    re.compile(r"^(->|>)(\s|$)"),                                # prompts + our own clicks echoed by the GUI
    re.compile(r"Skills:\s*$"),                                  # "<name> Skills:" header
    re.compile(r"^\s*\[(Allies|LOCKED)\]"),
    re.compile(r"^\s*[=\-]{4,}\s*$"),
    re.compile(r"^\s*HP: .+\| STG: "),                           # turn banner stat lines (cards show these)
    re.compile(r"^\s*AP: .+\| Sanity: "),
    re.compile(r"^(Invalid |Not enough |Pick |Choose |No usable skills)", re.I),
    re.compile(r"press enter", re.I),
]


def _is_noise(line):
    return any(p.search(line) for p in _NOISE)


def _row_color(line):
    if re.match(r"^\s*.+?\s+TURN(?:\s+\(Enemy\))?\s*$", line):
        return COLOR_TEXT_GOLD
    if " heals " in line or " healed " in line or " Converts Shield" in line:
        return COLOR_HEAL
    if " Took " in line or "Assist Shot" in line:
        return (240, 150, 150)
    return COLOR_TEXT_WHITE


def _log_rows(width):
    """Visible (filtered + word-wrapped) rows, cached until a new line arrives."""
    c = _log_cache
    if c["ver"] == _log_version[0] and c["w"] == width:
        return c["rows"]
    rows = []
    for line in combat_logs:
        if _is_noise(line):
            continue
        col = _row_color(line)
        for p in _wrap(font_log, line, width):
            rows.append((p, col))
    c["ver"], c["w"], c["rows"] = _log_version[0], width, rows
    return rows


def _log_capacity():
    return (LOG_RECT.height - 36) // 19


def _scroll_log(n):
    global _log_scroll
    _log_scroll = max(0, _log_scroll + n)


def _log_to_latest():
    global _log_scroll
    _log_scroll = 0


def draw_combat_log(rect):
    global _log_scroll, _log_last_total
    pygame.draw.rect(screen, COLOR_LOG_BG, rect, border_radius=10)
    pygame.draw.rect(screen, COLOR_PANEL_BORDER, rect, width=2, border_radius=10)
    screen.blit(font_sub.render("--- COMBAT LOG ---", True, COLOR_TEXT_GOLD), (rect.x + 15, rect.y + 8))
    cap = _log_capacity()
    rows = _log_rows(rect.width - 40)
    total = len(rows)
    if _log_scroll > 0 and total > _log_last_total:        # keep the same text in view while new lines arrive
        _log_scroll += total - _log_last_total
    _log_last_total = total
    _log_scroll = max(0, min(_log_scroll, max(0, total - cap)))
    end = total - _log_scroll
    for i, (txt, col) in enumerate(rows[max(0, end - cap):end]):
        screen.blit(font_log.render(txt, True, col), (rect.x + 15, rect.y + 30 + i * 19))
    if total > cap:                                          # scrollbar
        top, h = rect.y + 30, cap * 19
        pygame.draw.rect(screen, (30, 32, 44), (rect.right - 14, top, 5, h), border_radius=3)
        th = max(18, int(h * cap / total))
        ty = top + int((h - th) * (1 - _log_scroll / max(1, total - cap)))
        pygame.draw.rect(screen, COLOR_TEXT_GOLD if _log_scroll else (100, 105, 125),
                         (rect.right - 14, ty, 5, th), border_radius=3)
    if _log_scroll > 0:
        msg = "scrolled up  -  wheel down / End = latest"
        screen.blit(font_sub.render(msg, True, COLOR_TEXT_MUTED), (rect.right - 20 - font_sub.size(msg)[0], rect.y + 8))


def _row_segments(h):
    """[(text, color)] for the second line of a report row:  HP 15 -> 5    STG 20 -> 15    note"""
    segs = []
    heal = h["kind"] == "heal"
    if h["hp_after"] is not None:
        if h["hp_before"] is not None:
            txt = f"HP {_n(h['hp_before'])} -> {_n(h['hp_after'])}"
        else:
            txt = f"HP {_n(h['hp_after'])}/{_n(h['hp_max'])}"
        changed = (h["hp_before"] is None) or h["hp_before"] != h["hp_after"]
        segs.append((txt, (COLOR_HEAL if heal else COLOR_DMG) if changed else COLOR_TEXT_MUTED))
        if h["hp_max"] is not None:
            segs[-1] = (txt + f" /{_n(h['hp_max'])}", segs[-1][1])
    if h["stg_after"] is not None and h["stg_before"] is not None and h["stg_before"] != h["stg_after"]:
        segs.append((f"STG {_n(h['stg_before'])} -> {_n(h['stg_after'])}", COLOR_STG))
    if h.get("sp"):
        segs.append((f"SP -{_n(h['sp'])}", (190, 130, 235)))
    if h.get("note"):
        segs.append((h["note"], COLOR_TEXT_GOLD))
    return segs


def _draw_segments(font, segs, x, y, max_right):
    for txt, col in segs:
        if x >= max_right:
            break
        s = font.render(txt, True, col)
        screen.blit(s, (x, y))
        x += s.get_width() + 16


def _draw_rows(rows, left, right, y, bottom):
    two_line = len(rows) <= 3
    row_h = 36 if two_line else 19
    max_rows = max(1, (bottom - y) // row_h)
    shown = rows if len(rows) <= max_rows else rows[:max_rows - 1]
    for h in shown:
        heal = h["kind"] == "heal"
        down = (not heal) and h["hp_after"] is not None and h["hp_after"] <= 0
        name = h["target"] + ("  (down)" if down else "")
        name_col = COLOR_TEXT_MUTED if down else COLOR_TEXT_WHITE
        if heal:
            amt = f"+{_n(h['hp_gain'])}" if (h["hp_gain"] or not h["stg_gain"]) else f"+{_n(h['stg_gain'])} STG"
            acol = COLOR_HEAL
        else:
            amt = f"-{_n(h['total'])}"
            acol = COLOR_DMG
        amt_w = _right_text(font_main, amt, acol, right, y)
        segs = _row_segments(h)
        if two_line:
            screen.blit(font_main.render(fit(font_main, name, right - left - amt_w - 12), True, name_col), (left, y))
            _draw_segments(font_sub, segs, left, y + 19, right)
        else:
            screen.blit(font_sub.render(fit(font_sub, name, 150), True, name_col), (left, y))
            _draw_segments(font_sub, segs, left + 155, y, right - amt_w - 8)
        y += row_h
    if len(shown) < len(rows):
        screen.blit(font_sub.render(f"+{len(rows) - len(shown)} more targets", True, COLOR_TEXT_MUTED), (left, y))
        y += 19
    return y


def draw_action_report(rect):
    pygame.draw.rect(screen, COLOR_LOG_BG, rect, border_radius=10)
    previewing = bool(_preview_title)
    pygame.draw.rect(screen, COLOR_TEXT_GOLD if previewing else COLOR_PANEL_BORDER, rect, width=2, border_radius=10)
    head = "--- PREVIEW (if you use it) ---" if previewing else "--- ACTION REPORT ---"
    screen.blit(font_sub.render(head, True, COLOR_INFO if previewing else COLOR_TEXT_GOLD),
                (rect.x + 15, rect.y + 8))
    left, right = rect.x + 15, rect.right - 15

    if previewing:
        actor_skill, rows, effects = _preview_title, _preview_rows, []
        actor, skill = "", _preview_title
    else:
        rep = action_report
        if not rep:
            screen.blit(font_sub.render("Waiting for the first skill...", True, COLOR_TEXT_MUTED), (left, rect.y + 36))
            return
        actor, skill, rows, effects = rep["actor"], rep["skill"], rep["hits"], rep["effects"]
    screen.set_clip(rect.inflate(-6, -6))

    # header:  Actor  >  Skill                                   Total -N
    y = rect.y + 30
    total_w = 0
    dmg_rows = [h for h in rows if h["kind"] == "dmg"]
    if len(dmg_rows) > 1:
        total_w = _right_text(font_main, f"Total -{_n(sum(h['total'] for h in dmg_rows))}", COLOR_DMG, right, y) + 10
    avail = right - left - total_w
    if actor:
        a = font_main.render(fit(font_main, actor, avail // 3), True, COLOR_TEXT_WHITE)
        screen.blit(a, (left, y))
        sep = font_main.render("  >  ", True, COLOR_TEXT_MUTED)
        screen.blit(sep, (left + a.get_width(), y))
        sx = left + a.get_width() + sep.get_width()
    else:
        sx = left
    screen.blit(font_main.render(fit(font_main, skill, right - total_w - sx), True, COLOR_TEXT_GOLD), (sx, y))
    pygame.draw.line(screen, COLOR_PANEL_BORDER, (left, y + 23), (right, y + 23), 1)
    y += 29

    bottom = rect.bottom - 8
    if previewing and _preview_note:
        screen.blit(font_sub.render(fit(font_sub, _preview_note, right - left), True, COLOR_TEXT_MUTED), (left, y))
        y += 17
    if previewing and _preview_sp_text:
        screen.blit(font_sub.render(fit(font_sub, _preview_sp_text, right - left), True, COLOR_SP), (left, y))
        y += 17
    if not rows:
        if not previewing:
            screen.blit(font_sub.render("No damage dealt", True, COLOR_TEXT_MUTED), (left, y))
            y += 19
    else:
        y = _draw_rows(rows, left, right, y, bottom - (14 if previewing else 0))
    for eff in effects:                            # statuses applied, if there is still room
        if y + 17 > bottom:
            break
        screen.blit(font_sub.render(fit(font_sub, "+ " + eff, right - left), True, COLOR_TEXT_GOLD), (left, y))
        y += 17
    if previewing and rows:
        screen.blit(font_sub.render("estimate - passives / Bullet Stack not counted", True, (110, 115, 130)),
                    (left, rect.bottom - 22))
    screen.set_clip(None)


# ======================================================================
#  RENDER
# ======================================================================
def _draw_scene(prompt_title="", text_input=None, scroll_y=0, hint=""):
    """Draw the whole game screen (no present) - also used as the frozen backdrop behind pop-ups."""
    draw_background()

    p_rect = pygame.Rect(20, 20, 310, 480)
    panel(p_rect, "ACTIVE PARTY", COLOR_ALLY)
    draw_entity_cards(p_rect, _entities("players"), False)

    e_rect = pygame.Rect(345, 20, 310, 480)
    panel(e_rect, "TARGET ENEMIES", COLOR_ENEMY)
    draw_entity_cards(e_rect, _entities("enemies"), True)

    o_rect = pygame.Rect(670, 20, 430, 480)
    panel(o_rect, "", COLOR_TEXT_GOLD)
    header = prompt_title.strip() or "..."
    if current_turn_actor and prompt_title.strip():
        header = f"{current_turn_actor}: {header}"
    screen.blit(font_title.render(fit(font_title, header, 400), True, COLOR_TEXT_GOLD), (685, 30))

    clip = pygame.Rect(675, 60, 420, 375)
    screen.set_clip(clip)
    for b in dynamic_buttons:
        b.draw(screen, scroll_y)
    screen.set_clip(None)

    if text_input is not None:                       # text entry box (always available while asking)
        box = pygame.Rect(685, 445, 400, 40)
        pygame.draw.rect(screen, (10, 10, 15), box, border_radius=6)
        pygame.draw.rect(screen, COLOR_TEXT_GOLD, box, width=2, border_radius=6)
        shown = text_input + ("_" if int(time.time() * 2) % 2 == 0 else " ")
        screen.blit(font_main.render(fit(font_main, shown, 375), True, COLOR_TEXT_WHITE), (695, 455))
        if hint:
            screen.blit(font_sub.render(hint, True, COLOR_TEXT_MUTED), (685, 428))

    draw_fx_overlay()                                # slashes / sparks / floating numbers
    draw_combat_log(LOG_RECT)
    draw_action_report(pygame.Rect(670, 510, 430, 190))
    draw_turn_badge()
    _draw_debug_tab()


def render(prompt_title="", text_input=None, scroll_y=0, hint=""):
    _draw_scene(prompt_title, text_input, scroll_y, hint)
    present()


def pump(force=False):
    """Process window events (so Windows doesn't say 'Not Responding') and redraw ~30x/sec."""
    global _last_render
    for ev in pygame.event.get():
        if ev.type == pygame.QUIT:
            pygame.quit()
            os._exit(0)
    now = time.time()
    if force or now - _last_render > 0.033:
        _last_render = now
        render()


# ======================================================================
#  PROMPT -> OPTIONS
# ======================================================================
_OPT = re.compile(r"^\s*(\d+|[A-Za-z])\s*[.:)]\s+(\S.*)$")


_TEXT_PROMPT = re.compile(r"how many|how much|\bset .* to\b|campaign code|\btype\b|\benter\b|\bname\b")
_LOCKED_LINE = re.compile(r"REQ:\s*Use|LOCKED:|not found", re.I)     # skill lines the game won't accept
_disabled_keys = set()                                           # option keys shown greyed out


def _menu_block():
    """Find the most recent numbered menu in the log.
    Walk backwards. A menu is ONE block that counts DOWN to 1 (e.g. 5,4,3,2,1), so:
      * numbers must keep decreasing (otherwise it's an older menu -> stop)
      * once we reach '1' the block is complete -> stop, unless the line right above is '0'
        (team / enemy lists are numbered from 0)
    This stops the target list from swallowing the skill list, and the skill list from
    swallowing the Attack/Focus/Use Item menu.
    Skill lines the game refuses (locked by REQ / not found) are returned in _disabled_keys."""
    global _disabled_keys
    found, disabled, gap = {}, set(), 0
    last_num = None
    recent = combat_logs[-120:]
    for pos in range(len(recent) - 1, -1, -1):
        line = recent[pos]
        m = _OPT.match(line)
        if m:
            raw_key = m.group(1)
            key = raw_key.upper() if raw_key.isalpha() else raw_key
            if key in found:
                break
            if key.isdigit():
                n = int(key)
                if last_num is not None:
                    if n >= last_num:               # not counting down -> older menu
                        break
                last_num = n
            found[key] = m.group(2).strip()
            if _LOCKED_LINE.search(m.group(2)):
                disabled.add(key)
            gap = 0
            if key == "0":
                break
            if key == "1":                           # top of the block, unless the list starts at 0
                above = _OPT.match(recent[pos - 1]) if pos > 0 else None
                if not (above and above.group(1) == "0"):
                    break
        else:
            if found and ("====" in line or re.search(r"\bTURN\b", line)):
                break
            gap += 1
            if found and gap > 4:
                break
            if not found and gap > 40:
                break
    _disabled_keys = disabled
    return found


def _parse_options(prompt):
    global _disabled_keys
    low = prompt.lower()
    _disabled_keys = set()
    opts = {} if _TEXT_PROMPT.search(low) else _menu_block()
    # shortcuts that are only mentioned inside the prompt text
    for word in re.findall(r"\b(DONE|BACK)\b", prompt):
        opts.setdefault(word, word.title())
    if re.search(r"\(x to cancel\)", low):
        opts.setdefault("X", "Cancel")
    if re.search(r"\b0 to cancel\b", low):
        opts.setdefault("0", "Cancel")
    m = re.search(r"how many.*?max\s*(\d+)", low)
    if m and int(m.group(1)) <= 12:
        opts = {str(i): str(i) for i in range(1, int(m.group(1)) + 1)}
        _disabled_keys = set()
    return opts


def _sort_key(k):
    if k.isdigit():
        return (0, int(k))
    return (1, k)


def ask(prompt=""):
    """Replacement for input(). Returns the string the game expects."""
    global dynamic_buttons, _last_prompt, _last_options, _last_disabled, _disabled_keys
    prompt = str(prompt or "")
    shown_prompt = prompt.strip()
    low = shown_prompt.lower()

    if shown_prompt == ">":                              # the game's CHECK screens ask with a bare "> "
        res = _try_check_popup()                         # -> pop-up window instead of the button list
        if res is not None:
            add_log(f"-> {res}")
            return res

    if shown_prompt and shown_prompt != ">":
        add_log("> " + shown_prompt)

    global _chosen_skill
    take_snapshot()                                   # HP / STG now = "before" for whatever happens next
    mode = ("skill" if "pick skill" in low else "target" if "pick target" in low
            else "ally" if "pick ally" in low else None)
    if "choose action" in low:
        _chosen_skill = None
    _clear_preview()
    hov_key = object()
    yes_no = "(y/n)" in low
    wait_enter = (shown_prompt == "" or "press enter" in low or "[press enter" in low)

    options = {}
    _disabled_keys = set()
    if yes_no:
        options = {"y": "Yes", "n": "No"}
    elif not wait_enter:
        options = _parse_options(shown_prompt)
        if not options and shown_prompt == _last_prompt:     # "invalid choice, try again" -> same menu
            options = dict(_last_options)
            _disabled_keys = set(_last_disabled)
    _last_prompt, _last_options, _last_disabled = shown_prompt, dict(options), set(_disabled_keys)

    # ---- build buttons ----
    dynamic_buttons = []
    btn_h, gap, y0 = 36, 8, 70
    if wait_enter:
        dynamic_buttons.append(Button(685, y0, 400, btn_h, "Continue  (Enter)", ""))
    elif yes_no:
        dynamic_buttons.append(Button(685, y0, 400, btn_h, "Yes (y)", "y"))
        dynamic_buttons.append(Button(685, y0 + btn_h + gap, 400, btn_h, "No (n)", "n"))
    else:
        y = y0
        for key in sorted(options, key=_sort_key):
            label = options[key]
            text = label if key in ("DONE", "BACK") else f"{key}. {label}"
            b = Button(685, y, 400, btn_h, text, key, disabled=key in _disabled_keys)
            dynamic_buttons.append(b)
            y += b.rect.height + gap

    view_h = 360
    content_h = (dynamic_buttons[-1].rect.bottom - y0 + gap) if dynamic_buttons else 0
    max_scroll = max(0, content_h - view_h)
    scroll_y = 0
    text = ""
    hint = "" if wait_enter or yes_no else ("Click an option, or type and press Enter"
                                            if options else "Type your answer and press Enter")

    title = shown_prompt if shown_prompt else "Press Enter to continue"
    while True:
        mouse = _mouse()
        for b in dynamic_buttons:
            b.check_hover(mouse, scroll_y)
        if mode is not None:                          # hover a skill / target -> preview the result
            hk = next((b.return_val for b in dynamic_buttons if b.is_hovered), None)
            if hk != hov_key:
                hov_key = hk
                try:
                    _set_preview(mode, hk)
                except Exception:
                    _clear_preview()

        result = None
        for ev in pygame.event.get():
            if ev.type == pygame.QUIT:
                pygame.quit()
                os._exit(0)
            elif ev.type == pygame.MOUSEWHEEL:
                if LOG_RECT.collidepoint(_mouse()):               # wheel over the combat log -> scroll the log
                    _scroll_log(ev.y * 3)
                else:
                    scroll_y = max(0, min(max_scroll, scroll_y - ev.y * 30))
            elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
                if DEBUG_RECT.collidepoint(_mouse(ev.pos)):
                    _open_debug()
                elif pygame.Rect(675, 60, 420, 375).collidepoint(_mouse(ev.pos)):
                    for b in dynamic_buttons:
                        if b.is_hovered:
                            result = b.return_val
                            break
            elif ev.type == pygame.KEYDOWN:
                if ev.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                    if text:
                        result = text
                    elif wait_enter:
                        result = ""
                    elif yes_no:
                        result = None
                elif ev.key == pygame.K_SPACE and wait_enter:
                    result = ""
                elif ev.key == pygame.K_F9:
                    _open_debug()
                elif ev.key == pygame.K_PAGEUP:
                    _scroll_log(8)
                elif ev.key == pygame.K_PAGEDOWN:
                    _scroll_log(-8)
                elif ev.key == pygame.K_END:
                    _log_to_latest()
                elif ev.key == pygame.K_BACKSPACE:
                    text = text[:-1]
                elif ev.key == pygame.K_ESCAPE:
                    text = ""
                elif ev.unicode and ev.unicode.isprintable():
                    text += ev.unicode
                    if yes_no and text.lower() in ("y", "n"):       # y/n: no need to press Enter
                        result = text.lower()
            if result is not None:
                break

        if result is not None:
            add_log(f"-> {result if result != '' else '(Enter)'}")
            dynamic_buttons = []
            try:
                _after_answer(mode, result)
            except Exception:
                _clear_preview()
            return result

        render(prompt_title=title, text_input=text, scroll_y=scroll_y, hint=hint)
        clock.tick(60)


# ======================================================================
#  POP-UP WINDOWS  -  CHECK (stats / skills / Trello)   and   DEBUG (admin tools)
#  They only READ / EDIT the game's own objects.  HoEBA_v9.py is never touched.
#
#   CHECK : click "5. Check" -> a window lists every enemy / ally / backup unit.
#           Click one -> its stats, skills (with descriptions), passives and status effects.
#           "OPEN IN TRELLO" opens that unit's card (data/trello_urls.json) - works for enemies too.
#           The game's own rules stay the same: checking an ENEMY costs 1 AP and ends the turn.
#   DEBUG : red "DEBUG (F9)" tab at the top of the window.  Pick a unit, then add stats / items /
#           equipment / misc items / skills.   Optional password: set  HOEBA_ADMIN_PIN=1234
# ======================================================================
# >>> POPUPS-LOGIC-BEGIN
ADMIN_PIN = os.environ.get("HOEBA_ADMIN_PIN", "")      # "" = no password
_admin_ok = [False]
_check_pick = {"ent": None, "name": ""}               # unit chosen in the CHECK list (until its screen closes)

_DESC_KEYS = ("description", "desc", "info", "text", "details", "flavor")
_TYPE_TEXT = {
    "single": "Hits one enemy.",
    "revert_attack": "Hits one enemy (revert attack).",
    "aoe": "Hits every enemy.",
    "aoe_3": "Hits up to 3 random targets.",
    "aoe_all": "Hits everyone except the user.",
    "heal": "Heals HP.",
    "heal_ally": "Heals a chosen ally.",
    "transform": "Transforms the user and swaps its skill list.",
}
# Copied from the game's own Inspect screen (HoEBA_v9.py check_inspect) so the pop-up can show them.
_STATUS_DESC = {
    "bleed": "Deals damage each turn based on potency.",
    "bind": "Reduces speed by potency value.",
    "haste": "Increases speed by potency value.",
    "vulnerable": "Incoming damage is multiplied by potency.",
    "fragile": "Increases damage taken by +10% per stack. Default duration 1 turn.",
    "atkup": "Outgoing damage increased by 10% per potency.",
    "sanity_drain": "Drains SP each turn based on potency.",
    "desire_acceleration": "Drains -2 SP per turn but grants Haste and ATKUP.",
    "venti_blessing": "Grants Haste and STG boost while active.",
}
_PASSIVE_DESC = {
    "Slow Start: Dagger Stance": "Reduces damage dealt and received by 25% until The Sword of Darkness activates on turn 4.",
    "The Blade Unable To Be Unsheathed": "After transformation, every attack inflicts Bleed and counters every hit with Bisection-Binds Infusion.",
    "Bloodthirst Desire I": "Drains -10 SP at the start of each turn. Recovers +16 SP on a successful hit. SP dropping below 0 triggers Panic.",
    "Aqua Magical Arts : Stream Guard": "Replaces Guard with Stream Guard - grants 15% damage reduction, +5 SP and +1 AP.",
    "Ranger": "Cannot be targeted while other enemies are alive.",
    "Yearning Thirst": "For the whole battle: STG +10 and Max SAN +10.",
    "Night Hunt": "For the whole battle: STR and IMG +2.",
    "Night Hunt : Alpha": "For the whole battle: STG +5, STR / IMG / SPD +2.",
    "Fractured Core Damaged Reflection": "Takes the Reflection form: 2 Fragile on self for the whole battle, and the new moveset replaces the Statue's skills and passives.",
    "The Alpha": "Cosmetic (lore only).",
    "Pseudo Chaos Corruption": "Cosmetic (lore only).",
    "His Portrait and Reflection": "Cosmetic (lore only).",
}


def _pretty(s):
    return str(s).replace("_", " ")


def _nv(v):
    try:
        return _n(v)
    except Exception:
        return str(v)


def _fmt_val(v):
    if isinstance(v, dict):
        return ", ".join(f"{_pretty(k)} {_fmt_val(x)}" for k, x in v.items())
    if isinstance(v, (list, tuple, set)):
        return "; ".join(_fmt_val(x) for x in v)
    if isinstance(v, float) and v == int(v):
        return str(int(v))
    return str(v)


def _fmt_effect(e):
    """One status effect from skills.json -> 'Bleed (potency 3, 2 turn(s))'."""
    if not isinstance(e, dict):
        return _pretty(_fmt_val(e)).title()
    name = None
    for k in ("type", "status", "name", "effect"):
        if isinstance(e.get(k), str):
            name = _pretty(e[k]).title()
            break
    parts = []
    if "value" in e:
        parts.append(f"potency {_fmt_val(e['value'])}")
    if "duration" in e:
        try:
            parts.append("INFINITY" if float(e["duration"]) >= 99 else f"{_fmt_val(e['duration'])} turn(s)")
        except Exception:
            parts.append(str(e["duration"]))
    for k, v in e.items():
        if k in ("type", "status", "name", "effect", "value", "duration"):
            continue
        parts.append(f"{_pretty(k)} {_fmt_val(v)}")
    return (name or "Effect") + (" (" + ", ".join(parts) + ")" if parts else "")


def _first_desc(d):
    if isinstance(d, dict):
        for k in _DESC_KEYS:
            v = d.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
    return ""


def _skill_info(name, sk):
    """-> (small line under the name, [text lines]).   Lines starting '# ' are headings, '- ' are bullets.
    If skills.json has a "description" (or desc / info / text) for the skill it is shown first; the
    mechanics below it are built from the skill's numbers, so every skill gets some explanation."""
    if not isinstance(sk, dict):
        return "no data", ["# Description", "This skill has no entry in skills.json yet."]
    gain, cost = sk.get("sanity_gain", 0) or 0, sk.get("sanity", 0) or 0
    san = f"SAN +{_nv(gain)}" if gain else f"SAN -{_nv(cost)}"
    sub = f"{san}   AP -{_nv(sk.get('ap_cost', 1))}   {str(sk.get('type', '???')).upper()}"
    lines = []
    desc = _first_desc(sk)
    if desc:
        lines += ["# Description", desc]
    det = []
    t = str(sk.get("type", ""))
    if t in _TYPE_TEXT:
        det.append(_TYPE_TEXT[t])
    sc = sk.get("scale")
    if isinstance(sc, dict) and sc:
        det.append("Damage: " + " + ".join(f"{str(s).upper()} x{_nv(m)}" for s, m in sc.items()))
    if "damage" in sk:
        det.append(f"Fixed damage: {_fmt_val(sk['damage'])}")
    if "heal" in sk:
        det.append(f"Heals {_fmt_val(sk['heal'])} HP")
    if "healHP" in sk or "healSTG" in sk:
        det.append(f"Heals {_nv(sk.get('healHP', 0))} HP and {_nv(sk.get('healSTG', 0))} STG")
    if "heal_sanity" in sk:
        det.append(f"Restores {_nv(sk['heal_sanity'])} Sanity")
    if "shield_hits" in sk:
        extra = f" for {_nv(sk['duration'])} turn(s)" if "duration" in sk else ""
        det.append(f"Immortal shield: blocks {_nv(sk['shield_hits'])} hit(s){extra}")
    for key in ("effect", "effects"):
        eff = sk.get(key)
        if eff:
            for e in (eff if isinstance(eff, list) else [eff]):
                det.append("Inflicts: " + _fmt_effect(e))
    if sk.get("self_effect"):
        se = sk["self_effect"]
        for e in (se if isinstance(se, list) else [se]):
            det.append("On the user: " + _fmt_effect(e))
    sb = sk.get("self_buff")
    if isinstance(sb, dict):
        if sb.get("type") == "stat_boost" and isinstance(sb.get("stat"), list):
            det.append("Self buff: " + ", ".join(str(s).upper() for s in sb["stat"])
                       + f" +{_nv(sb.get('value', 0))} for {_nv(sb.get('duration', 0))} turn(s)")
        else:
            det.append("Self buff: " + _fmt_effect(sb))
    if "self_damage_percent" in sk:
        det.append(f"Self damage: {_fmt_val(sk['self_damage_percent'])} (percent of its own HP)")
    if sk.get("req"):
        det.append(f"Needs \"{sk['req']}\" to be used earlier in this battle")
    if sk.get("once_per_battle"):
        det.append("Once per battle")
    if sk.get("hp_threshold"):
        try:
            det.append(f"Only usable when HP is at or below {int(round(float(sk['hp_threshold']) * 100))}%")
        except Exception:
            det.append(f"HP threshold: {sk['hp_threshold']}")
    if sk.get("new_skills"):
        det.append("New skills: " + _fmt_val(sk["new_skills"]))
    if det:
        lines += ["# Details"] + ["- " + d for d in det]
    if not desc:
        lines.append("(No written description yet. Add a \"description\" field to this skill in skills.json "
                     "and it will show up here.)")
    return sub, lines


def _unit_tabs(ent):
    """{'SKILLS': [...], 'PASSIVES': [...], 'STATUS': [...]}  each entry = {title, sub, lines, dim}"""
    g = _game()
    db = (getattr(g, "skills", None) or {}) if g is not None else {}
    norm = getattr(g, "normalize", lambda s: s)
    used = {norm(r) for r in getattr(ent, "used_skills_this_battle", set())}
    tabs = {"SKILLS": [], "PASSIVES": [], "STATUS": []}
    for s in list(getattr(ent, "skills", [])):
        sk = db.get(norm(s))
        sub, lines = _skill_info(s, sk)
        locked = isinstance(sk, dict) and sk.get("req") and norm(sk["req"]) not in used
        if locked:
            lines = ["# Locked", f"Use \"{sk['req']}\" first (this battle)."] + lines
        tabs["SKILLS"].append({"title": str(s), "sub": sub, "lines": lines,
                               "dim": bool(locked) or not isinstance(sk, dict)})
    ps = getattr(ent, "passives", [])
    ps = ps if isinstance(ps, list) else ([ps] if ps else [])
    for p in ps:
        raw = p.get("type") if isinstance(p, dict) else p
        if not raw:
            continue
        disp = _pretty(raw)
        desc = _first_desc(p) or _PASSIVE_DESC.get(disp) or _PASSIVE_DESC.get(str(raw)) or ""
        lines = ["# Description", desc] if desc else [
            "(No description yet. Add a \"description\" field to this passive and it will show here.)"]
        if isinstance(p, dict):
            ex = [f"- {_pretty(k)}: {_fmt_val(v)}" for k, v in p.items() if k != "type" and k not in _DESC_KEYS][:8]
            if ex:
                lines += ["# Details"] + ex
        tabs["PASSIVES"].append({"title": disp, "sub": "passive", "lines": lines, "dim": False})
    for sname, stacks in (getattr(ent, "status", None) or {}).items():
        if not stacks:
            continue
        try:
            total = sum(s["value"] for s in stacks)
            dur = max(s["duration"] for s in stacks)
            kind = str(stacks[0].get("kind", "debuff")).upper()
            dtxt = "INFINITY" if dur >= 99 else f"{_nv(dur)} turn(s) left"
        except Exception:
            total, dtxt, kind = "?", "?", "?"
        d = _STATUS_DESC.get(sname, "No description available.")
        tabs["STATUS"].append({"title": _pretty(sname).title(), "sub": f"Potency {_nv(total)}   {dtxt}",
                               "lines": ["# Effect", d, "# Details", f"- Type: {kind}", f"- Potency: {_nv(total)}",
                                         f"- Duration: {dtxt}"], "dim": False})
    return tabs


# ---- reading the game's CHECK list from the log -------------------------------------------------
_CHECK_ROW = re.compile(r"^\s*(\d+)\.\s+(.+?)\s*\|\s*HP:\s*(-?\d+(?:\.\d+)?)\s*/\s*(-?\d+(?:\.\d+)?)")
_CHECK_TAG = re.compile(r"\s*\[(?:Protected|BACKUP)\]\s*$")


def _check_context():
    """What is the game's  '> '  prompt asking for right now?
    ('list', [lines of the CHECK list])  /  ('unit', None)  /  None (something else)."""
    recent = combat_logs[-200:]
    for pos in range(len(recent) - 1, -1, -1):
        line = recent[pos]
        if "Open in Trello" in line:
            return ("unit", None)
        if "CHECK" in line and "\u2500" in line:
            return ("list", recent[pos + 1:])
        if line.startswith("-> ") or line.startswith("> "):
            return None                    # we already answered something after that screen
    return None


def _check_rows(lines):
    rows, kind = [], "enemy"
    for line in lines:
        t = line.strip()
        if t == "[Enemies]":
            kind = "enemy"
        elif t == "[Allies]":
            kind = "ally"
        elif t == "[Backup]":
            kind = "backup"
        else:
            m = _CHECK_ROW.match(line)
            if m:
                rows.append({"num": int(m.group(1)), "kind": kind, "name": _CHECK_TAG.sub("", m.group(2)).strip(),
                             "hp": _n(m.group(3)), "max_hp": _n(m.group(4)), "ent": None})
    return rows


def _resolve_rows(rows):
    used = set()
    pools = {"enemy": "enemies", "ally": "players", "backup": "backup_party"}
    for r in rows:
        cands = [e for e in _entities(pools[r["kind"]])
                 if str(getattr(e, "name", "")).strip() == r["name"] and id(e) not in used]
        if cands:
            ent = next((e for e in cands if _stat(e, "hp") == r["hp"]), cands[0])
            used.add(id(ent))
            r["ent"] = ent
    return rows


def _check_unit_ent():
    """The unit whose screen the game is showing now."""
    ent = _check_pick.get("ent")
    if ent is not None:
        return ent
    name = _check_pick.get("name") or ""
    if not name:                                   # fall back to the name printed in the frame
        recent = combat_logs[-80:]
        for pos in range(len(recent) - 1, 1, -1):
            if "[Main Stats]" in recent[pos]:
                name = recent[pos - 2].strip()
                break
    return _resolve(name) if name else None


def _is_enemy(ent):
    if any(ent is x for x in _entities("players") + _entities("backup_party")):
        return False
    if any(ent is x for x in _entities("enemies")):
        return True
    return str(getattr(ent, "team", "")).lower() != "player"


# ---- DEBUG edits ----------------------------------------------------------------------------------
_DBG_STATS = [("HP", "hp", "attr"), ("Max HP", "max_hp", "attr"), ("STG", "stg", "attr"), ("Max STG", "max_stg", "attr"),
              ("Sanity", "sanity", "attr"), ("Max Sanity", "max_sanity", "attr"), ("AP", "ap", "attr"),
              ("Max AP", "max_ap", "attr"), ("STR", "str", "stat"), ("IMG", "img", "stat"),
              ("Speed", "speed", "attr"), ("Gold", "gold", "attr"), ("Credit", "credit", "attr")]
_BONUS_KEYS = ("str", "img", "phy", "con", "dex", "inte", "wis", "cha", "stg")


def _dbg_get(ent, key, kind):
    v = ent.stats.get(key, 0) if kind == "stat" else getattr(ent, key, 0)
    return v if isinstance(v, (int, float)) else 0


def _dbg_set(ent, key, kind, value):
    """Set one stat (HP / STG / AP stay between 0 and their max). Returns the value really stored."""
    value = int(value)
    if kind == "stat":
        ent.stats[key] = value
        return value
    if key == "hp":
        value = max(0, min(value, int(getattr(ent, "max_hp", value))))
    elif key == "stg":
        value = max(0, min(value, int(getattr(ent, "max_stg", value))))
    elif key == "ap":
        value = max(0, min(value, int(getattr(ent, "max_ap", value))))
    elif key == "sanity":
        value = min(value, int(getattr(ent, "max_sanity", value)))
    elif key in ("max_hp", "max_ap", "max_sanity"):
        value = max(1, value)
    elif key == "max_stg":
        value = max(0, value)
    setattr(ent, key, value)
    if key == "max_hp":
        ent.hp = min(ent.hp, value)
    elif key == "max_stg":
        ent.stg = min(ent.stg, value)
    elif key == "max_ap":
        ent.ap = min(ent.ap, value)
    elif key == "max_sanity":
        ent.sanity = min(ent.sanity, value)
    elif key == "speed":
        ent.base_speed = value
    return value


def _dbg_full_restore(ent):
    for cur, mx in (("hp", "max_hp"), ("stg", "max_stg"), ("sanity", "max_sanity"), ("ap", "max_ap")):
        if hasattr(ent, cur) and hasattr(ent, mx):
            setattr(ent, cur, getattr(ent, mx))


def _dbg_catalog(tab, ent):
    """Rows for a catalog tab: (name, small text, owned text)."""
    g = _game()
    out = []
    if g is None:
        return out
    if tab == "ITEMS":
        for n, d in (getattr(g, "items", None) or {}).items():
            q = ent.items.get(n, 0)
            out.append((n, _first_desc(d)[:80], f"owned x{q}" if q else ""))
    elif tab == "EQUIPMENT":
        for n, d in (getattr(g, "equipment_presets", None) or {}).items():
            bonus = "  ".join(f"{k.upper()} {d[k]:+}" for k in _BONUS_KEYS
                              if isinstance(d, dict) and isinstance(d.get(k), (int, float)))
            slot = str(d.get("slot", "?")).upper() if isinstance(d, dict) else "?"
            worn = any(v == n for v in (getattr(ent, "equipment", None) or {}).values())
            out.append((n, f"[{slot}]  {bonus}".strip(), "WORN" if worn else ("OWNED" if n in ent.equipment_inventory else "")))
    elif tab == "MISC":
        for n, d in (getattr(g, "misc_items", None) or {}).items():
            q = ent.item_inventory.get(n, {}).get("qty", 0) if n in ent.item_inventory else 0
            out.append((n, _first_desc(d)[:80], f"owned x{q}" if q else ""))
    elif tab == "SKILLS":
        for n, d in (getattr(g, "skills", None) or {}).items():
            out.append((n, _skill_info(n, d)[0], "KNOWN" if n in ent.skills else ""))
    return out


def _dbg_add(ent, tab, name, qty=1):
    """Give `ent` something. Returns (ok, message)."""
    g = _game()
    who = str(getattr(ent, "name", "?"))
    if tab == "ITEMS":
        ent.items[name] = ent.items.get(name, 0) + qty
        return True, f"{who}: +{qty} {name}"
    if tab == "EQUIPMENT":
        # give it (if missing) AND wear it through the game's own equip_item, so stats, passives and the
        # item's SKILLS are applied exactly like equipping from the party menu.
        if name not in ent.equipment_inventory:
            ent.equipment_inventory[name] = copy.deepcopy(g.equipment_presets[name])
        if any(v == name for v in (getattr(ent, "equipment", None) or {}).values()):
            return False, f"{who} is already wearing {name}"
        before = list(getattr(ent, "skills", []))
        log = getattr(g, "LOG", None)
        was_active = getattr(log, "active", False)
        old_out, sys.stdout = sys.stdout, io.StringIO()          # the game's equip text stays out of the log
        try:
            if log is not None:
                log.active = False                                # no typewriter / Enter-wait inside a pop-up
            g.equip_item(ent, name)
        finally:
            sys.stdout = old_out
            if log is not None:
                log.active = was_active
        got = [x for x in ent.skills if x not in before]
        return True, f"{who}: equipped {name}" + (f"  (+ skill: {', '.join(got)})" if got else "")
    if tab == "MISC":
        if name in ent.item_inventory:
            ent.item_inventory[name]["qty"] = ent.item_inventory[name].get("qty", 1) + qty
        else:
            ent.item_inventory[name] = {**g.misc_items[name], "qty": qty}
        return True, f"{who}: +{qty} {name}"
    if tab == "SKILLS":
        if name in ent.skills:
            return False, f"{who} already knows {name}"
        ent.skills.append(name)                       # same as the game's equip_item: skills + base_skills
        if name not in ent.base_skills:
            ent.base_skills.append(name)
        return True, f"{who} learned {name}"
    return False, "?"
# <<< POPUPS-LOGIC-END


# ----------------------------------------------------------------------
#  pop-up engine: freeze the game screen, dim it, run a small event loop on top
# ----------------------------------------------------------------------
DEBUG_RECT = pygame.Rect(WIDTH - 20 - 136 - 8 - 104, -12, 104, 38)      # red tab, left of the TURN badge
_modal = {"back": None, "dim": None, "depth": 0}


def _draw_debug_tab():
    r = DEBUG_RECT
    hov = r.collidepoint(_mouse())
    pygame.draw.rect(screen, (74, 30, 36) if hov else (44, 24, 30), r, border_radius=9)
    pygame.draw.rect(screen, (240, 100, 100) if hov else (160, 70, 78), r, width=2, border_radius=9)
    t = font_sub.render("DEBUG  (F9)", True, (255, 215, 215) if hov else (225, 150, 155))
    screen.blit(t, (r.centerx - t.get_width() / 2, 4))


def _snapshot_backdrop():
    """Picture of the game screen WITHOUT its text, so the pop-up's own text is never covered."""
    try:
        _draw_scene()
    except Exception:
        draw_background()
    _text_queue.clear()
    back = pygame.Surface((WIDTH, HEIGHT))
    pygame.Surface.blit(back, screen, (0, 0))
    return back


def _run_modal(draw, esc=None, on_wheel=None, on_key=None, under=None):
    """draw(hits, mouse) paints the pop-up and appends (Rect, callback) to hits.  A callback that returns
    something other than None closes the pop-up and that value is returned.  `under` = another draw()
    painted (dimmed) below this one, so a small box can sit on top of a bigger window."""
    outer = _modal["depth"] == 0
    if outer:
        _modal["back"] = _snapshot_backdrop()
    if _modal["dim"] is None:
        d = pygame.Surface((WIDTH, HEIGHT), pygame.SRCALPHA)
        d.fill((5, 6, 12, 190))
        _modal["dim"] = d
    back, dim = _modal["back"], _modal["dim"]
    _modal["depth"] += 1
    hits = []
    under_win = None
    try:
        while True:
            for ev in pygame.event.get():
                if ev.type == pygame.QUIT:
                    pygame.quit()
                    os._exit(0)
                elif ev.type == pygame.MOUSEWHEEL:
                    if on_wheel:
                        on_wheel(ev.y)
                elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
                    pos = _mouse(ev.pos)
                    for rect, cb in reversed(hits):
                        if rect.collidepoint(pos):
                            r = cb()
                            if r is not None:
                                return r
                            break
                elif ev.type == pygame.KEYDOWN:
                    if ev.key == pygame.K_ESCAPE and esc is not None:
                        return esc
                    if on_key:
                        r = on_key(ev)
                        if r is not None:
                            return r
            new_hits = []
            if under is None:
                screen.blit(back, (0, 0))
                screen.blit(dim, (0, 0))
                draw(new_hits, _mouse())
                present()
            else:
                # Pop-up ON a pop-up. All text is drawn in a separate pass on top of the canvas, so the
                # lower window's text would show through the small box. Fix: bake the lower window (canvas
                # + its text) into ONE picture once, then draw the small box on its own transparent layer.
                if under_win is None:
                    screen.blit(back, (0, 0))
                    screen.blit(dim, (0, 0))
                    under([], (-999, -999))
                    under_win = _compose_layer(dim_alpha=150)
                base_canvas = screen
                overlay = Canvas((WIDTH, HEIGHT), pygame.SRCALPHA)
                globals()["screen"] = overlay
                try:
                    draw(new_hits, _mouse())
                finally:
                    globals()["screen"] = base_canvas
                window.blit(under_win, (0, 0))
                present(overlay=overlay)
            hits = new_hits
            _modal["hits"] = hits
            clock.tick(60)
    finally:
        _modal["depth"] -= 1
        if _modal["depth"] == 0:
            _modal["back"] = None


def _pbtn(hits, rect, text, mouse, cb, active=False, disabled=False, color=None, small=False, clip=None):
    """Immediate-mode button: draws itself and registers its click."""
    hov = (not disabled) and rect.collidepoint(mouse) and (clip is None or clip.collidepoint(mouse))
    col = color or COLOR_TEXT_GOLD
    bg = (30, 32, 42) if disabled else ((74, 64, 36) if active else (COLOR_BTN_HOVER if hov else COLOR_BTN_NORMAL))
    border = (60, 63, 78) if disabled else (col if (hov or active) else COLOR_BTN_BORDER)
    pygame.draw.rect(screen, bg, rect, border_radius=6)
    pygame.draw.rect(screen, border, rect, width=2, border_radius=6)
    f = font_sub if small else font_main
    tc = COLOR_TEXT_MUTED if disabled else (col if (hov or active) else COLOR_TEXT_WHITE)
    t = f.render(fit(f, text, rect.width - 8), True, tc)
    screen.blit(t, t.get_rect(center=rect.center))
    if cb is not None and not disabled:
        hr = rect.clip(clip) if clip is not None else rect
        if hr.width > 0 and hr.height > 0:
            hits.append((hr, cb))
    return hov


def _scrollbar(area, content_h, scroll):
    if content_h <= area.height:
        return
    pygame.draw.rect(screen, (30, 32, 44), (area.right - 8, area.y + 4, 5, area.height - 8), border_radius=3)
    th = max(18, int((area.height - 8) * area.height / content_h))
    ty = area.y + 4 + int((area.height - 8 - th) * scroll / max(1, content_h - area.height))
    pygame.draw.rect(screen, COLOR_TEXT_GOLD, (area.right - 8, ty, 5, th), border_radius=3)


def _text_modal(title, label, initial="", mask=False, numeric=False, under=None):
    """Small box with a text field. Returns the text, or None if cancelled."""
    st = {"t": initial}

    def draw(hits, mouse):
        r = pygame.Rect(0, 0, 520, 200)
        r.center = (WIDTH // 2, HEIGHT // 2)
        panel(r, title, COLOR_TEXT_GOLD)
        screen.blit(font_sub.render(fit(font_sub, label, r.w - 30), True, COLOR_TEXT_MUTED), (r.x + 15, r.y + 46))
        box = pygame.Rect(r.x + 15, r.y + 74, r.w - 30, 40)
        pygame.draw.rect(screen, (10, 10, 15), box, border_radius=6)
        pygame.draw.rect(screen, COLOR_TEXT_GOLD, box, width=2, border_radius=6)
        shown = ("*" * len(st["t"]) if mask else st["t"]) + ("_" if int(time.time() * 2) % 2 == 0 else " ")
        screen.blit(font_main.render(fit(font_main, shown, box.w - 20), True, COLOR_TEXT_WHITE), (box.x + 10, box.y + 10))
        _pbtn(hits, pygame.Rect(r.x + 15, r.bottom - 56, 160, 40), "OK  (Enter)", mouse, lambda: "ok")
        _pbtn(hits, pygame.Rect(r.right - 175, r.bottom - 56, 160, 40), "Cancel  (Esc)", mouse, lambda: "cancel")

    def on_key(ev):
        if ev.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            return "ok"
        if ev.key == pygame.K_BACKSPACE:
            st["t"] = st["t"][:-1]
        elif ev.unicode and ev.unicode.isprintable():
            ch = ev.unicode
            if numeric and not (ch.isdigit() or (ch == "-" and not st["t"])):
                return None
            st["t"] += ch
        return None

    res = _run_modal(draw, esc="cancel", on_key=on_key, under=under)
    return st["t"] if res == "ok" else None


# ----------------------------------------------------------------------
#  choose_option(): real buttons for the game's "pick one" menus (save / load slots, overwrite ...)
#  The game calls builtins.hoeba_choose(title, [(key, label), ...]) when it exists.
#  Keys "+", "R" and "0" go to the button bar at the bottom; every other option is a row (scrolls).
# ----------------------------------------------------------------------
_FOOTER_KEYS = ("+", "R", "0")


def hoeba_choose(title, options):
    options = [(str(k), str(l)) for k, l in options]
    rows = [(k, l) for k, l in options if k.upper() not in _FOOTER_KEYS]
    foot = [(k, l) for k, l in options if k.upper() in _FOOTER_KEYS]
    foot.sort(key=lambda kl: _FOOTER_KEYS.index(kl[0].upper()))
    cancel = next((k for k, _ in foot if k == "0"), None)
    st = {"scroll": 0}
    ROW = 58
    add_log("> " + str(title))

    def draw(hits, mouse):
        body_h = min(len(rows) * ROW + 6, 420)
        r = pygame.Rect(0, 0, 700, 56 + body_h + 84)
        r.center = (WIDTH // 2, HEIGHT // 2)
        panel(r, title, COLOR_TEXT_GOLD)
        view = pygame.Rect(r.x + 14, r.y + 52, r.w - 28, body_h)
        total = len(rows) * ROW + 6
        st["scroll"] = max(0, min(st["scroll"], max(0, total - view.height)))
        screen.set_clip(view)
        for i, (k, label) in enumerate(rows):
            ry = view.y + 2 + i * ROW - st["scroll"]
            if ry + ROW < view.y or ry > view.bottom:
                continue
            rect = pygame.Rect(view.x, ry, view.w - 14, ROW - 6)
            _pbtn(hits, rect, "", mouse, (lambda k=k: k), clip=view)
            main, _, sub = label.partition(": ")
            if not sub:
                main, sub = label, ""
            screen.blit(font_main.render(fit(font_main, f"{k}.  {main}", rect.w - 24), True, COLOR_TEXT_WHITE), (rect.x + 14, rect.y + 6))
            if sub:
                empty = sub.strip().lower() in ("empty", "")
                screen.blit(font_sub.render(fit(font_sub, sub, rect.w - 28), True,
                                            COLOR_TEXT_MUTED if empty else COLOR_INFO), (rect.x + 14, rect.y + 28))
        screen.set_clip(None)
        _scrollbar(view, total, st["scroll"])
        n = max(1, len(foot))
        gap = 10
        bw = (r.w - 28 - gap * (n - 1)) // n
        for i, (k, label) in enumerate(foot):
            rect = pygame.Rect(r.x + 14 + i * (bw + gap), r.bottom - 66, bw, 46)
            kind = k.upper()
            col = COLOR_HEAL if kind == "+" else (COLOR_INFO if kind == "R" else COLOR_ENEMY)
            _pbtn(hits, rect, label + ("  (Esc)" if k == "0" else ""), mouse, (lambda k=k: k), color=col)

    def wheel(dy):
        st["scroll"] -= dy * 40

    res = _run_modal(draw, esc=cancel, on_wheel=wheel)
    shown = next((l for k, l in options if k == res), res)
    add_log(f"-> {shown}")
    return res


builtins.hoeba_choose = hoeba_choose


# ----------------------------------------------------------------------
#  Trello
# ----------------------------------------------------------------------
def _open_trello_gui(name):
    """Open the unit's Trello card (the game's own data/trello_urls.json). Works for allies AND enemies."""
    g = _game()
    urls = (getattr(g, "trello_urls", None) or {}) if g is not None else {}
    url = urls.get(name)
    if not url:
        key = _norm_name(name)
        for k, v in urls.items():
            if _norm_name(k) == key:
                url = v
                break
    if url:
        try:
            webbrowser.open(url)
            show_toast("Opening Trello...", str(name), ok=True)
        except Exception as ex:
            show_toast("Could not open the browser", str(ex)[:60])
    else:
        show_toast("No Trello card yet", f"{name} has no link in trello_urls.json")
    return None


# ----------------------------------------------------------------------
#  CHECK pop-up 1: who do you want to inspect?
# ----------------------------------------------------------------------
def _check_list_popup(rows, actor):
    P = pygame.Rect(170, 50, 780, 620)
    V = pygame.Rect(P.x + 16, P.y + 80, P.w - 32, P.h - 80 - 66)
    ap = _stat(actor, "ap") if actor is not None else None
    ROW_H, HEAD_H = 66, 26
    layout, y = [], 0
    for kind, title, sub, col in (("enemy", "ENEMIES", "checking one costs 1 AP and ends your turn", COLOR_ENEMY),
                                  ("ally", "ALLIES", "free - your turn goes on", COLOR_TEXT_GOLD),
                                  ("backup", "BACKUP", "free - your turn goes on", COLOR_INFO)):
        grp = [r for r in rows if r["kind"] == kind]
        if not grp:
            continue
        layout.append(("head", (title, sub, col), y))
        y += HEAD_H
        for r in grp:
            layout.append(("row", r, y))
            y += ROW_H
    content_h = y + 8
    st = {"scroll": 0}

    def pick(r):
        if r["kind"] == "enemy" and ap is not None and ap <= 0:
            show_toast("Not enough AP!", "Checking an enemy costs 1 AP")
            return None
        _check_pick.update(ent=r["ent"], name=r["name"])
        return str(r["num"])

    def wheel(dy):
        st["scroll"] = max(0, st["scroll"] - dy * 36)

    def draw(hits, mouse):
        panel(P, "CHECK  -  who do you want to inspect?", COLOR_TEXT_GOLD)
        if ap is not None:
            _right_text(font_sub, f"Your AP: {_n(ap)}", COLOR_AP, P.right - 18, P.y + 14)
        screen.blit(font_sub.render(fit(font_sub, "Click a unit for its stats and skills.   TRELLO opens its card (free).",
                                        P.w - 32), True, COLOR_TEXT_MUTED), (P.x + 16, P.y + 48))
        pygame.draw.rect(screen, COLOR_LOG_BG, V, border_radius=8)
        pygame.draw.rect(screen, COLOR_PANEL_BORDER, V, width=1, border_radius=8)
        st["scroll"] = max(0, min(st["scroll"], max(0, content_h - V.height)))
        screen.set_clip(V.inflate(-4, -4))
        for typ, data, ry in layout:
            yy = V.y + 4 + ry - st["scroll"]
            if typ == "head":
                title, sub, col = data
                if yy + HEAD_H < V.y or yy > V.bottom:
                    continue
                screen.blit(font_main.render(title, True, col), (V.x + 12, yy + 3))
                screen.blit(font_sub.render(sub, True, COLOR_TEXT_MUTED), (V.x + 24 + font_main.size(title)[0], yy + 5))
                continue
            r = data
            rect = pygame.Rect(V.x + 6, yy, V.w - 24, ROW_H - 6)
            if rect.bottom < V.y or rect.y > V.bottom:
                continue
            ent, enemy = r["ent"], r["kind"] == "enemy"
            locked = enemy and ap is not None and ap <= 0
            vis = rect.clip(V)
            hov = vis.collidepoint(mouse) and not locked
            pygame.draw.rect(screen, (65, 75, 105) if hov else ((50, 30, 35) if enemy else (33, 37, 58)), rect, border_radius=6)
            pygame.draw.rect(screen, COLOR_TEXT_GOLD if hov else ((120, 50, 50) if enemy else COLOR_PANEL_BORDER), rect,
                             width=2 if hov else 1, border_radius=6)
            box = pygame.Rect(rect.x + 6, rect.y + 6, rect.height - 12, rect.height - 12)
            pic = _scaled_portrait(r["name"], enemy, box.size)
            if pic is not None:
                screen.blit(pic, box)
            else:
                pygame.draw.rect(screen, (50, 30, 35) if enemy else (40, 45, 60), box, border_radius=4)
            pygame.draw.rect(screen, (180, 60, 60) if enemy else COLOR_TEXT_GOLD, box, width=1, border_radius=4)
            nx = box.right + 10
            nw = rect.right - 110 - nx
            screen.blit(font_main.render(fit(font_main, r["name"], nw), True,
                                         COLOR_TEXT_MUTED if locked else COLOR_TEXT_WHITE), (nx, rect.y + 4))
            hp = _stat(ent, "hp") if ent is not None else r["hp"]
            mhp = _stat(ent, "max_hp", 1) if ent is not None else r["max_hp"]
            draw_stat_bar2(screen, nx, rect.y + 34, nw, 8, "HP", hp, hp, mhp, COLOR_HP, None, 96)
            if ent is not None and r["kind"] == "backup":
                draw_stat_bar2(screen, nx, rect.y + 50, nw, 8, "SANITY", _stat(ent, "sanity"), _stat(ent, "sanity"),
                               max(1, _stat(ent, "max_sanity", 1)), COLOR_SP, None, 96)
            elif ent is not None and hasattr(ent, "stg"):
                draw_stat_bar2(screen, nx, rect.y + 50, nw, 8, "STG", _stat(ent, "stg"), _stat(ent, "stg"),
                               max(1, _stat(ent, "max_stg", 1)), COLOR_STG, None, 96)
            if locked:
                screen.blit(font_sub.render("needs 1 AP", True, COLOR_DMG), (rect.right - 104, rect.y + 44))
            hits.append((vis, lambda r=r: pick(r)))
            _pbtn(hits, pygame.Rect(rect.right - 100, rect.y + 10, 90, 28), "TRELLO", mouse,
                  lambda n=r["name"]: _open_trello_gui(n), small=True, color=COLOR_INFO, clip=V)
        screen.set_clip(None)
        _scrollbar(V, content_h, st["scroll"])
        _pbtn(hits, pygame.Rect(P.centerx - 110, P.bottom - 54, 220, 40), "BACK  (Esc)", mouse, lambda: "0")

    res = _run_modal(draw, esc="0", on_wheel=wheel)
    return res


# ----------------------------------------------------------------------
#  CHECK pop-up 2: one unit - stats, skills (+ description), passives, status, Trello
# ----------------------------------------------------------------------
def _check_unit_popup(ent):
    tabs = _unit_tabs(ent)
    order = ["SKILLS", "PASSIVES", "STATUS"]
    name = str(getattr(ent, "name", "?"))
    enemy = _is_enemy(ent)
    backup = any(ent is b for b in _entities("backup_party"))
    P = pygame.Rect(60, 30, 1000, 660)
    LX, LY = P.x + 18, P.y + 48
    R = pygame.Rect(P.x + 18 + 300 + 20, P.y + 48, P.right - 18 - (P.x + 18 + 300 + 20), P.h - 48 - 64)
    LA = pygame.Rect(R.x, R.y + 44, 250, R.height - 44)
    DA = pygame.Rect(LA.right + 12, R.y + 44, R.right - (LA.right + 12), R.height - 44)
    ROW_H = 54
    st = {"tab": "SKILLS", "sel": {k: 0 for k in order}, "scroll": 0, "dscroll": 0}
    for k in order:                                    # open on the first tab that has something
        if tabs[k]:
            st["tab"] = k
            break

    def set_tab(t):
        st["tab"], st["scroll"], st["dscroll"] = t, 0, 0

    def select(i):
        st["sel"][st["tab"]] = i
        st["dscroll"] = 0

    def wheel(dy):
        if LA.collidepoint(_mouse()):
            st["scroll"] = max(0, st["scroll"] - dy * 40)
        else:
            st["dscroll"] = max(0, st["dscroll"] - dy * 40)

    def on_key(ev):
        entries = tabs[st["tab"]]
        if ev.key == pygame.K_t:
            _open_trello_gui(name)
        elif ev.key == pygame.K_DOWN and entries:
            select(min(len(entries) - 1, st["sel"][st["tab"]] + 1))
        elif ev.key == pygame.K_UP and entries:
            select(max(0, st["sel"][st["tab"]] - 1))
        return None

    def draw(hits, mouse):
        panel(P, "UNIT CHECK", COLOR_ENEMY if enemy else COLOR_TEXT_GOLD)
        # ---------------- left: portrait, bars, stats ----------------
        box = pygame.Rect(LX, LY, 120, 120)
        pic = _scaled_portrait(name, enemy, box.size)
        if pic is not None:
            screen.blit(pic, box)
        else:
            pygame.draw.rect(screen, (50, 30, 35) if enemy else (40, 45, 60), box, border_radius=4)
            t = font_sub.render("Enemy" if enemy else "Hero", True, COLOR_TEXT_MUTED)
            screen.blit(t, t.get_rect(center=box.center))
        pygame.draw.rect(screen, (180, 60, 60) if enemy else COLOR_TEXT_GOLD, box, width=2, border_radius=4)
        screen.blit(font_title.render(fit(font_title, name, 165), True, COLOR_TEXT_WHITE), (LX + 132, LY + 2))
        role = "ENEMY" if enemy else ("BACKUP" if backup else "PARTY")
        screen.blit(font_sub.render(role, True, COLOR_ENEMY if enemy else COLOR_TEXT_GOLD), (LX + 132, LY + 32))
        screen.blit(font_sub.render(f"SPD {_nv(getattr(ent, 'speed', 0))}", True, COLOR_TEXT_MUTED), (LX + 132, LY + 56))
        if hasattr(ent, "ap"):
            screen.blit(font_sub.render(f"AP {_nv(ent.ap)}/{_nv(getattr(ent, 'max_ap', 0))}", True, COLOR_AP),
                        (LX + 132, LY + 76))
        bars = [("HP", _stat(ent, "hp"), _stat(ent, "max_hp", 1), COLOR_HP)]
        if hasattr(ent, "stg"):
            bars.append(("STG", _stat(ent, "stg"), _stat(ent, "max_stg", 1), COLOR_STG))
        if hasattr(ent, "sanity"):
            bars.append(("SANITY", _stat(ent, "sanity"), max(1, _stat(ent, "max_sanity", 1)), COLOR_SP))
        by = LY + 150
        for lbl, cur, mx, col in bars:
            draw_stat_bar2(screen, LX, by, 290, 9, lbl, cur, cur, mx, col)
            by += 36
        by += 6
        stats = getattr(ent, "stats", {}) or {}
        for i, (lbl, val) in enumerate((("STR", stats.get("str", 0)), ("IMG", stats.get("img", 0)),
                                        ("SPD", getattr(ent, "speed", 0)))):
            tile = pygame.Rect(LX + i * 100, by, 92, 54)
            pygame.draw.rect(screen, (24, 26, 38), tile, border_radius=6)
            pygame.draw.rect(screen, COLOR_PANEL_BORDER, tile, width=1, border_radius=6)
            screen.blit(font_sub.render(lbl, True, COLOR_TEXT_MUTED), (tile.x + 10, tile.y + 5))
            screen.blit(font_title.render(_fmt_val(val), True, COLOR_TEXT_WHITE), (tile.x + 10, tile.y + 24))
        extra = "   ".join(f"{k.upper()} {_fmt_val(v)}" for k, v in stats.items()
                          if k not in ("str", "img", "stg") and isinstance(v, (int, float)) and v)
        if extra:
            screen.blit(font_sub.render(fit(font_sub, extra, 290), True, COLOR_TEXT_MUTED), (LX, by + 62))
        # ---------------- right: tabs ----------------
        tx = R.x
        for t in order:
            _pbtn(hits, pygame.Rect(tx, R.y, 150, 34), f"{t} ({len(tabs[t])})", mouse,
                  lambda t=t: set_tab(t), active=(st["tab"] == t))
            tx += 158
        entries = tabs[st["tab"]]
        sel = min(st["sel"][st["tab"]], max(0, len(entries) - 1))
        # list
        pygame.draw.rect(screen, COLOR_LOG_BG, LA, border_radius=8)
        pygame.draw.rect(screen, COLOR_PANEL_BORDER, LA, width=1, border_radius=8)
        if not entries:
            screen.blit(font_sub.render("(none)", True, COLOR_TEXT_MUTED), (LA.x + 14, LA.y + 12))
        content = len(entries) * ROW_H + 8
        st["scroll"] = max(0, min(st["scroll"], max(0, content - LA.height)))
        screen.set_clip(LA.inflate(-4, -4))
        for i, en in enumerate(entries):
            rr = pygame.Rect(LA.x + 5, LA.y + 5 + i * ROW_H - st["scroll"], LA.w - 18, ROW_H - 5)
            if rr.bottom < LA.y or rr.y > LA.bottom:
                continue
            vis = rr.clip(LA)
            hov = vis.collidepoint(mouse)
            on = i == sel
            pygame.draw.rect(screen, (74, 64, 36) if on else ((65, 75, 105) if hov else (33, 37, 58)), rr, border_radius=6)
            pygame.draw.rect(screen, COLOR_TEXT_GOLD if on else COLOR_PANEL_BORDER, rr, width=2 if on else 1, border_radius=6)
            screen.blit(font_main.render(fit(font_main, en["title"], rr.w - 16), True,
                                         COLOR_TEXT_MUTED if en["dim"] else COLOR_TEXT_WHITE), (rr.x + 10, rr.y + 5))
            screen.blit(font_sub.render(fit(font_sub, en["sub"], rr.w - 16), True, COLOR_TEXT_MUTED), (rr.x + 10, rr.y + 28))
            hits.append((vis, lambda i=i: select(i)))
        screen.set_clip(None)
        _scrollbar(LA, content, st["scroll"])
        # description
        pygame.draw.rect(screen, COLOR_LOG_BG, DA, border_radius=8)
        pygame.draw.rect(screen, COLOR_PANEL_BORDER, DA, width=1, border_radius=8)
        if entries:
            en = entries[sel]
            screen.blit(font_title.render(fit(font_title, en["title"], DA.w - 28), True, COLOR_TEXT_GOLD), (DA.x + 14, DA.y + 10))
            screen.blit(font_sub.render(fit(font_sub, en["sub"], DA.w - 28), True, COLOR_INFO), (DA.x + 14, DA.y + 38))
            pygame.draw.line(screen, COLOR_PANEL_BORDER, (DA.x + 14, DA.y + 62), (DA.right - 14, DA.y + 62), 1)
            body = pygame.Rect(DA.x + 4, DA.y + 68, DA.w - 8, DA.height - 74)
            ops = []
            for s in en["lines"]:
                if s.startswith("# "):
                    ops.append(("h", s[2:]))
                    continue
                bullet = s.startswith("- ")
                for k, piece in enumerate(_wrap(font_sub, s[2:] if bullet else s, DA.w - 40 - (14 if bullet else 0))):
                    ops.append(("b" if (bullet and k == 0) else ("c" if bullet else "p"), piece))
            total_h = sum(26 if k == "h" else 18 for k, _ in ops) + 8
            st["dscroll"] = max(0, min(st["dscroll"], max(0, total_h - body.height)))
            screen.set_clip(body)
            yy = body.y - st["dscroll"]
            for k, piece in ops:
                if k == "h":
                    screen.blit(font_main.render(piece, True, COLOR_TEXT_GOLD), (DA.x + 14, yy + 4))
                    yy += 26
                    continue
                x = DA.x + 14 + (14 if k in ("b", "c") else 0)
                if k == "b":
                    pygame.draw.circle(screen, COLOR_TEXT_GOLD, (DA.x + 18, int(yy) + 8), 3)
                screen.blit(font_sub.render(piece, True, COLOR_TEXT_WHITE), (x, yy))
                yy += 18
            screen.set_clip(None)
            _scrollbar(body, total_h, st["dscroll"])
        # ---------------- footer ----------------
        _pbtn(hits, pygame.Rect(P.x + 18, P.bottom - 54, 230, 40), "OPEN IN TRELLO  (T)",
              mouse, lambda: _open_trello_gui(name), color=COLOR_INFO)
        if enemy:
            screen.blit(font_sub.render(fit(font_sub, "Enemy check: 1 AP was spent - your turn ends when you go back.", 500),
                                        True, COLOR_TEXT_MUTED), (P.x + 270, P.bottom - 42))
        _pbtn(hits, pygame.Rect(P.right - 18 - 220, P.bottom - 54, 220, 40), "BACK  (Esc)", mouse, lambda: "0")

    _run_modal(draw, esc="0", on_wheel=wheel, on_key=on_key)
    return "0"


def _try_check_popup():
    """Called when the game shows its '> ' prompt. Returns the text to answer, or None = use the normal buttons."""
    try:
        ctx = _check_context()
        if ctx is None:
            return None
        kind, lines = ctx
        if kind == "list":
            rows = _resolve_rows(_check_rows(lines))
            if not rows:
                return None
            return _check_list_popup(rows, _actor_ent())
        ent = _check_unit_ent()
        if ent is None:
            return None
        try:
            _check_unit_popup(ent)
        finally:
            _check_pick.update(ent=None, name="")
        return "0"
    except SystemExit:
        raise
    except Exception:
        sys.__stderr__.write(traceback.format_exc())
        return None


# ----------------------------------------------------------------------
#  DEBUG pop-up (admin): add stats / items / equipment / misc items / skills to ANY unit
# ----------------------------------------------------------------------
def debug_popup():
    g = _game()
    if g is None:
        show_toast("Debug", "The game is not loaded yet")
        return
    if ADMIN_PIN and not _admin_ok[0]:
        pin = _text_modal("ADMIN", "Enter the admin PIN", mask=True)
        if pin != ADMIN_PIN:
            if pin is not None:
                show_toast("Wrong PIN", "Debug tools stay locked")
            return
        _admin_ok[0] = True
    P = pygame.Rect(40, 24, 1040, 672)
    U = pygame.Rect(P.x + 16, P.y + 46, 250, P.height - 46 - 70)
    R = pygame.Rect(U.right + 16, P.y + 46, P.right - 16 - (U.right + 16), P.height - 46 - 70)
    C = pygame.Rect(R.x, R.y + 44, R.width, R.height - 44)
    TABS = ["STATS", "ITEMS", "EQUIPMENT", "MISC", "SKILLS"]
    st = {"eid": None, "tab": "STATS", "scroll": 0, "uscroll": 0, "filter": "", "msg": ""}

    def units():
        out = []
        for lab, attr in (("PARTY", "players"), ("BACKUP", "backup_party"), ("ENEMIES", "enemies")):
            out += [(lab, e) for e in _entities(attr)]
        return out

    def current():
        ul = units()
        for _, e in ul:
            if id(e) == st["eid"]:
                return e
        if ul:
            st["eid"] = id(ul[0][1])
            return ul[0][1]
        return None

    def say(m):
        st["msg"] = m

    def set_tab(t):
        st["tab"], st["scroll"], st["filter"] = t, 0, ""

    def pick_unit(e):
        st["eid"] = id(e)

    def change(ent, lab, key, kind, delta):
        cur = _dbg_get(ent, key, kind)
        new = _dbg_set(ent, key, kind, cur + delta)
        say(f"{ent.name}: {lab} {_nv(cur)} -> {_nv(new)}")

    def set_value(ent, lab, key, kind):
        cur = _dbg_get(ent, key, kind)
        txt = _text_modal(f"SET {lab.upper()}", f"{ent.name}: new value for {lab}  (now {_nv(cur)})",
                          str(_nv(cur)), numeric=True, under=draw)
        if txt is None or txt in ("", "-"):
            return None
        new = _dbg_set(ent, key, kind, int(txt))
        say(f"{ent.name}: {lab} {_nv(cur)} -> {_nv(new)}")
        return None

    def add(ent, tab, name, qty):
        ok, msg = _dbg_add(ent, tab, name, qty)
        say(msg)
        return None

    def restore(ent):
        _dbg_full_restore(ent)
        say(f"{ent.name}: HP / STG / Sanity / AP restored")
        return None

    def wheel(dy):
        if U.collidepoint(_mouse()):
            st["uscroll"] = max(0, st["uscroll"] - dy * 36)
        else:
            st["scroll"] = max(0, st["scroll"] - dy * 36)

    def on_key(ev):
        if st["tab"] == "STATS":
            return None
        if ev.key == pygame.K_BACKSPACE:
            st["filter"] = st["filter"][:-1]
        elif ev.unicode and ev.unicode.isprintable():
            st["filter"] += ev.unicode
            st["scroll"] = 0
        return None

    def draw(hits, mouse):
        ent = current()
        panel(P, "DEBUG  -  admin tools" + (f"   |   {ent.name}" if ent is not None else ""), (235, 95, 95))
        # ---------------- left: unit list ----------------
        pygame.draw.rect(screen, COLOR_LOG_BG, U, border_radius=8)
        pygame.draw.rect(screen, COLOR_PANEL_BORDER, U, width=1, border_radius=8)
        ul = units()
        n_rows = len(ul) + len({lab for lab, _ in ul})
        content = n_rows * 44 + 8
        st["uscroll"] = max(0, min(st["uscroll"], max(0, content - U.height)))
        screen.set_clip(U.inflate(-4, -4))
        yy, last = U.y + 5 - st["uscroll"], None
        for lab, e in ul:
            if lab != last:
                last = lab
                screen.blit(font_sub.render(lab, True, COLOR_ENEMY if lab == "ENEMIES" else COLOR_TEXT_GOLD), (U.x + 12, yy + 6))
                yy += 30
            rr = pygame.Rect(U.x + 5, yy, U.w - 18, 40)
            if rr.bottom >= U.y and rr.y <= U.bottom:
                vis = rr.clip(U)
                on = id(e) == st["eid"]
                hov = vis.collidepoint(mouse)
                pygame.draw.rect(screen, (74, 64, 36) if on else ((65, 75, 105) if hov else (33, 37, 58)), rr, border_radius=6)
                pygame.draw.rect(screen, COLOR_TEXT_GOLD if on else COLOR_PANEL_BORDER, rr, width=2 if on else 1, border_radius=6)
                screen.blit(font_main.render(fit(font_main, str(e.name), rr.w - 14), True,
                                             COLOR_TEXT_WHITE if _stat(e, "hp") > 0 else COLOR_TEXT_MUTED), (rr.x + 8, rr.y + 3))
                screen.blit(font_sub.render(f"HP {_nv(_stat(e, 'hp'))}/{_nv(_stat(e, 'max_hp'))}", True, COLOR_TEXT_MUTED),
                            (rr.x + 8, rr.y + 22))
                hits.append((vis, lambda e=e: pick_unit(e)))
            yy += 44
        screen.set_clip(None)
        _scrollbar(U, content, st["uscroll"])
        # ---------------- right: tabs ----------------
        tx = R.x
        for t in TABS:
            _pbtn(hits, pygame.Rect(tx, R.y, 140, 34), t, mouse, lambda t=t: set_tab(t), active=(st["tab"] == t))
            tx += 146
        pygame.draw.rect(screen, COLOR_LOG_BG, C, border_radius=8)
        pygame.draw.rect(screen, COLOR_PANEL_BORDER, C, width=1, border_radius=8)
        if ent is None:
            screen.blit(font_sub.render("No units yet - start a battle first.", True, COLOR_TEXT_MUTED), (C.x + 14, C.y + 14))
        elif st["tab"] == "STATS":
            ROW = 38
            st["scroll"] = max(0, min(st["scroll"], max(0, len(_DBG_STATS) * ROW + 8 - C.height)))
            screen.set_clip(C.inflate(-4, -4))
            for i, (lab, key, kind) in enumerate(_DBG_STATS):
                ry = C.y + 6 + i * ROW - st["scroll"]
                if ry + ROW < C.y or ry > C.bottom:
                    continue
                if i % 2 == 0:
                    pygame.draw.rect(screen, (22, 24, 34), (C.x + 4, ry, C.w - 18, ROW - 2), border_radius=5)
                screen.blit(font_main.render(lab, True, COLOR_TEXT_WHITE), (C.x + 14, ry + 8))
                screen.blit(font_title.render(_fmt_val(_dbg_get(ent, key, kind)), True, COLOR_TEXT_GOLD), (C.x + 150, ry + 6))
                big = 100 if key in ("gold", "credit") else 10
                bx = C.x + 290
                for txt, d in ((f"-{big}", -big), ("-1", -1), ("+1", 1), (f"+{big}", big)):
                    _pbtn(hits, pygame.Rect(bx, ry + 2, 58, 30), txt, mouse,
                          lambda d=d, lab=lab, key=key, kind=kind: change(ent, lab, key, kind, d),
                          small=True, clip=C)
                    bx += 64
                _pbtn(hits, pygame.Rect(bx + 8, ry + 2, 72, 30), "SET...", mouse,
                      lambda lab=lab, key=key, kind=kind: set_value(ent, lab, key, kind),
                      small=True, color=COLOR_INFO, clip=C)
            screen.set_clip(None)
        else:
            tab = st["tab"]
            flt = st["filter"].strip().lower()
            rows = [r for r in _dbg_catalog(tab, ent) if not flt or flt in r[0].lower()]
            ROW = 46
            screen.blit(font_sub.render(f"{len(rows)} found   -   type to search:  {st['filter']}_", True, COLOR_TEXT_MUTED),
                        (C.x + 12, C.y + 6))
            top = C.y + 28
            view = pygame.Rect(C.x, top, C.w, C.bottom - top)
            st["scroll"] = max(0, min(st["scroll"], max(0, len(rows) * ROW + 8 - view.height)))
            screen.set_clip(view.inflate(-4, -4))
            qty_tab = tab in ("ITEMS", "MISC")
            for i, (name, sub, owned) in enumerate(rows):
                ry = view.y + 2 + i * ROW - st["scroll"]
                if ry + ROW < view.y or ry > view.bottom:
                    continue
                pygame.draw.rect(screen, (22, 24, 34) if i % 2 == 0 else (28, 30, 42), (C.x + 4, ry, C.w - 18, ROW - 3), border_radius=5)
                bw = 3 * 58 if qty_tab else 84
                tw = C.w - 18 - bw - 30
                screen.blit(font_main.render(fit(font_main, name, tw - 110), True, COLOR_TEXT_WHITE), (C.x + 12, ry + 3))
                screen.blit(font_sub.render(fit(font_sub, sub, tw), True, COLOR_TEXT_MUTED), (C.x + 12, ry + 24))
                if owned:
                    _right_text(font_sub, owned, COLOR_HEAL, C.x + C.w - 18 - bw - 14, ry + 5)
                if qty_tab:
                    bx = C.right - 18 - bw
                    for q in (1, 5, 10):
                        _pbtn(hits, pygame.Rect(bx, ry + 5, 52, 30), f"+{q}", mouse,
                              lambda name=name, q=q: add(ent, tab, name, q), small=True, clip=view)
                        bx += 58
                else:
                    _pbtn(hits, pygame.Rect(C.right - 18 - bw, ry + 5, 78, 30), "EQUIP" if tab == "EQUIPMENT" else "ADD",
                          mouse, lambda name=name: add(ent, tab, name, 1), small=True, clip=view,
                          disabled=(owned in ("WORN", "KNOWN")))
            screen.set_clip(None)
            _scrollbar(view, len(rows) * ROW + 8, st["scroll"])
        # ---------------- footer ----------------
        if ent is not None:
            _pbtn(hits, pygame.Rect(P.x + 16, P.bottom - 54, 200, 40), "FULL RESTORE", mouse, lambda: restore(ent),
                  color=COLOR_HEAL)
        if st["msg"]:
            screen.blit(font_sub.render(fit(font_sub, st["msg"], 560), True, COLOR_TEXT_GOLD), (P.x + 236, P.bottom - 42))
        _pbtn(hits, pygame.Rect(P.right - 16 - 200, P.bottom - 54, 200, 40), "CLOSE  (Esc)", mouse, lambda: "close")

    _run_modal(draw, esc="close", on_wheel=wheel, on_key=on_key)


def _open_debug():
    """Click on the DEBUG tab / F9."""
    try:
        debug_popup()
    except SystemExit:
        raise
    except Exception:
        sys.__stderr__.write(traceback.format_exc())
        show_toast("Debug error", "see the console for details")
    try:
        take_snapshot()                             # HP etc. may have changed -> new 'before' numbers
    except Exception:
        pass


def reset_session():
    """Forget everything about the previous game so a NEW GAME starts clean (called before each game)."""
    global action_report, _report_open, _turn_ent, current_turn_actor, _last_prompt, _last_options, _last_disabled
    global _chosen_skill, _log_scroll, _log_last_total, battle, dynamic_buttons, _disabled_keys
    combat_logs[:] = ["System Initialized."]
    _log_version[0] += 1
    _log_cache.update({"ver": -1, "w": 0, "rows": []})
    _log_scroll, _log_last_total = 0, 0
    action_report, _report_open, _turn_ent, current_turn_actor = None, False, None, ""
    _last_prompt, _last_options, _last_disabled, _disabled_keys = None, {}, set(), set()
    _chosen_skill = None
    _check_pick.update(ent=None, name="")
    dynamic_buttons = []
    for d in (_snap, _seen, _disp, _card_rects, _alive_prev, _death, _shatter, _cracks, _ghosts, _last_display):
        d.clear()
    _ghost_done.clear()
    _fx.clear()
    _toasts.clear()
    _turn_badge.update({"n": None, "t": 0.0})
    _screen_fade["t0"] = None                      # fade in again, like a fresh start
    _clear_preview()
    battle = _new_battle()
    if isinstance(sys.stdout, StdoutCapture):
        sys.stdout.buf = ""


def _fmt_time(sec):
    sec = int(max(0, sec))
    return f"{sec // 60}:{sec % 60:02d}"


def _report_rows(side):
    rows = [r for r in battle["roster"].values() if r["side"] == side]
    names = {}
    for r in rows:
        names[r["name"]] = names.get(r["name"], 0) + 1
    seen = {}
    out = []
    for r in rows:
        label = r["name"]
        if names[label] > 1:
            seen[label] = seen.get(label, 0) + 1
            label = f"{label} #{seen[label]}"
        hp, mx = _stat(r["ent"], "hp"), _stat(r["ent"], "max_hp", 1)
        out.append(dict(r, label=label, hp=hp, max_hp=mx, alive=hp > 0))
    return out


def _best(rows, key):
    rows = [r for r in rows if r[key] > 0]
    return max(rows, key=lambda r: r[key]) if rows else None


def _draw_report_table(rect, title, color, rows, mvp):
    panel(rect, title, color)
    cols = [("Dealt", 215), ("Taken", 280), ("Healed", 345), ("Kills", 400)]
    y = rect.y + 44
    screen.blit(font_sub.render("Unit", True, COLOR_TEXT_MUTED), (rect.x + 15, y))
    for name, right in cols:
        _right_text(font_sub, name, COLOR_TEXT_MUTED, rect.x + right, y)
    _right_text(font_sub, "HP left", COLOR_TEXT_MUTED, rect.right - 15, y)
    pygame.draw.line(screen, COLOR_PANEL_BORDER, (rect.x + 12, y + 20), (rect.right - 12, y + 20), 1)
    y += 28
    cap = 7
    for r in rows[:cap]:
        star = r is mvp
        name_col = COLOR_TEXT_GOLD if star else (COLOR_TEXT_WHITE if r["alive"] else COLOR_TEXT_MUTED)
        screen.blit(font_main.render(fit(font_main, r["label"], 125), True, name_col), (rect.x + 15, y))
        vals = [r["dealt"], r["taken"], r["healed"], r["kills"]]
        colors = [COLOR_DMG, COLOR_TEXT_WHITE, COLOR_HEAL, COLOR_TEXT_GOLD]
        for (name, right), v, c in zip(cols, vals, colors):
            _right_text(font_main, str(_n(v)) if v else "-", c if v else COLOR_TEXT_MUTED, rect.x + right, y)
        if r["alive"]:
            _right_text(font_main, f"{_n(r['hp'])}/{_n(r['max_hp'])}", COLOR_HEAL, rect.right - 15, y)
        else:
            _right_text(font_main, "DOWN", COLOR_DMG, rect.right - 15, y)
        y += 32
    if len(rows) > cap:
        screen.blit(font_sub.render(f"+{len(rows) - cap} more", True, COLOR_TEXT_MUTED), (rect.x + 15, y))
    if not rows:
        screen.blit(font_sub.render("(no data)", True, COLOR_TEXT_MUTED), (rect.x + 15, y))


def show_end_screen(note="", is_error=False):
    """COMBAT REPORT. Shown when the battle is over (win or lose), when the player escapes, or if the game crashes.
    Returns "new" (start a new game) or "quit"."""
    res = battle["result"]
    title, color = {"victory": ("VICTORY", (120, 230, 140)), "defeat": ("DEFEAT", COLOR_ENEMY),
                    "escape": ("BATTLE ENDED", COLOR_TEXT_GOLD)}.get(res, ("GAME ENDED", COLOR_TEXT_GOLD))
    if is_error:
        title, color = "GAME CRASHED", COLOR_ENEMY
    rounds = battle["round"]
    if res in ("victory", "defeat") and rounds > 1:
        rounds -= 1                                   # the game prints the next TURN banner before it checks for the winner
    elapsed = ((battle["t1"] or time.time()) - battle["t0"]) if battle["t0"] else 0
    sub = note if (is_error and note) else (
        f"Rounds: {rounds}     Actions taken: {battle['actions']}     Battle time: {_fmt_time(elapsed)}"
        if battle["t0"] else "No battle was fought.")

    party, foes = _report_rows("player"), _report_rows("enemy")
    mvp = _best(party, "dealt")
    tank = _best(party, "taken")
    healer = _best(party, "healed")
    party_dealt = sum(r["dealt"] for r in party)
    foe_dealt = sum(r["dealt"] for r in foes)

    def pick(r, key, unit):
        return (r["label"], f"{_n(r[key])} {unit}") if r else ("-", "")
    cards = [("MVP - most damage", *pick(mvp, "dealt", "damage")),
             ("Took the most damage", *pick(tank, "taken", "damage")),
             ("Top healer", *pick(healer, "healed", "HP healed")),
             ("Party dealt / Enemy dealt", f"{_n(party_dealt)} / {_n(foe_dealt)}",
              f"Status effects: {_n(battle['dot'])}")]

    btn_new = Button(330, 600, 230, 56, "NEW GAME  (Enter)", "new")
    btn_quit = Button(580, 600, 230, 56, "QUIT", "quit")
    buttons = [btn_new, btn_quit]
    while True:
        mouse = _mouse()
        for b in buttons:
            b.check_hover(mouse)
        result = None
        for ev in pygame.event.get():
            if ev.type == pygame.QUIT:
                pygame.quit()
                os._exit(0)
            elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
                for b in buttons:
                    if b.is_hovered:
                        result = b.return_val
            elif ev.type == pygame.KEYDOWN:
                if ev.key in (pygame.K_RETURN, pygame.K_KP_ENTER) or ev.unicode.lower() == "n":
                    result = "new"
                elif ev.unicode.lower() == "q":
                    result = "quit"
        if result:
            return result

        draw_background()
        head = pygame.Rect(20, 20, 1080, 100)
        panel(head, "COMBAT REPORT", color)
        t = font_big.render(title, True, color)
        screen.blit(t, t.get_rect(center=(560, 66)))
        t = font_sub.render(fit(font_sub, sub, 1040), True, COLOR_ENEMY if is_error else COLOR_TEXT_MUTED)
        screen.blit(t, t.get_rect(center=(560, 99)))

        _draw_report_table(pygame.Rect(20, 140, 530, 300), "PARTY", COLOR_TEXT_GOLD, party, mvp)
        _draw_report_table(pygame.Rect(570, 140, 530, 300), "ENEMIES", COLOR_ENEMY, foes, None)

        hl = pygame.Rect(20, 460, 1080, 120)
        panel(hl, "HIGHLIGHTS", COLOR_TEXT_GOLD)
        for i, (label, main, subtext) in enumerate(cards):
            x = hl.x + 20 + i * 265
            screen.blit(font_sub.render(label, True, COLOR_TEXT_MUTED), (x, hl.y + 42))
            screen.blit(font_title.render(fit(font_title, main, 245), True, COLOR_TEXT_WHITE), (x, hl.y + 62))
            screen.blit(font_sub.render(fit(font_sub, subtext, 245), True, COLOR_TEXT_GOLD), (x, hl.y + 88))

        for b in buttons:
            b.draw(screen)
        t = font_sub.render("Enter = new game      Q = quit", True, COLOR_TEXT_MUTED)
        screen.blit(t, t.get_rect(center=(560, 680)))
        present()
        clock.tick(60)


def show_final_message(msg):                        # kept so old launchers still work
    return show_end_screen(msg, is_error=str(msg).startswith("ERROR"))
