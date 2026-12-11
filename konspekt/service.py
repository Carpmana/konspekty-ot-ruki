"""Действия приложения без интерфейса: профили, импорт, генерация, экспорт.

Окно (gui.py) только вызывает эти функции, поэтому всё, что здесь, можно
проверить тестами без Qt.
"""

import math
import os
import sys
from functools import lru_cache, partial
from typing import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
from PIL import Image

from . import layout as lay
from .extract import ExtractedSample, ImportReport, import_files
from .profile import PROFILE_FILE, GlyphSample, Profile, safe_folder_name
from .render import render_page, save_pdf
from .units import mm_to_px

PAPERS = [("grid", "В клетку"), ("lines", "В линейку"), ("blank", "Без линий")]


@dataclass(frozen=True)
class PageFormat:
    key: str
    title: str
    size_mm: tuple[float, float]
    outer_mm: float  # от края до красной линии поля
    inner_mm: float  # от другого края до текста
    margins: str  # поля по умолчанию: left | outer | none
    pitch_mm: float  # шаг строк по умолчанию для клетки; у линейки — шаг линеек


# Тетрадь 12–18 листов: страница 170×205 мм, клетка 5 мм, поле снаружи.
# Двойной листок — это четыре таких страницы: 1 и 3 правые, 2 и 4 левые.
FORMATS = [
    PageFormat("notebook", "Тетрадный листок 170×205", (170.0, 205.0), 20.0, 4.0, "outer", 10.0),
    PageFormat("A4", "Лист A4", (210.0, 297.0), 25.0, 8.0, "left", 10.0),
    PageFormat("A5", "Лист A5", (148.0, 210.0), 20.0, 6.0, "left", 10.0),
]
FORMAT_BY_KEY = {f.key: f for f in FORMATS}
MAX_SHIFT_LEFT_MM = 30.0  # сдвиг под принтер влево (вправо и по вертикали — до 15 мм)
PAGES = [f.key for f in FORMATS]
MARGINS = [("left", "Поле слева"), ("outer", "Снаружи, как в тетради"), ("none", "Без поля")]
INKS = [("", "Синяя"), ("black", "Чёрная")]  # пусто — цвет чернил профиля
INK_COLORS = {"black": (24, 24, 28)}
NOTEBOOK_LINE_PITCH_MM = 8.0  # тетрадь в линейку
DEFAULT_SEED = 3  # вариант оформления, который выбрали в прототипе
PREVIEW_DPI = 110
EXPORT_DPI = 300
PRINT_DPI = 400  # буквы хранятся в 600 dpi; 400 — чётче 300 и ещё не тяжело для памяти


def default_profiles_dir() -> Path:
    """Где хранятся профили почерков.

    Из исходников — папка profiles/ рядом с кодом (как у командной строки).
    В собранной программе — %APPDATA%\\Konspekt\\profiles, чтобы профили не
    пропадали при обновлении .exe.
    """
    env = os.environ.get("KONSPEKT_PROFILES")
    if env:
        return Path(env)
    if getattr(sys, "frozen", False):
        base = os.environ.get("APPDATA") or str(Path.home())
        return Path(base) / "Konspekt" / "profiles"
    return Path(__file__).resolve().parents[1] / "profiles"


@lru_cache(maxsize=1024)
def _profile_name(directory: Path, mtime_ns: int, size: int, inode: int) -> str:
    """Кэшируем только имя. Изменение или замена profile.json меняет ключ."""
    return Profile.load(directory).name


def list_profiles(profiles_dir: str | Path, errors: list[str] | None = None) -> list[tuple[str, Path]]:
    """(имя, папка) всех профилей в папке, по алфавиту.

    Повреждённый профиль не мешает остальным; почему он не открылся,
    дописывается в errors, чтобы окно могло это показать."""
    root = Path(profiles_dir)
    if not root.is_dir():
        return []
    out = []
    for d in sorted(root.iterdir()):
        try:
            info = (d / PROFILE_FILE).stat()
            name = _profile_name(d, info.st_mtime_ns, info.st_size, info.st_ino)
            out.append((name, d))
        except (FileNotFoundError, NotADirectoryError):
            continue
        except Exception as e:
            if errors is not None:
                errors.append(f"{d.name}: {type(e).__name__}: {e}")
    return sorted(out, key=lambda p: p[0].lower())


def profile_dir_for(profiles_dir: str | Path, name: str) -> Path:
    return Path(profiles_dir) / safe_folder_name(name)


def removed_profiles_dir(profiles_dir: str | Path) -> Path:
    """Куда уходит удалённый почерк, если Корзина недоступна: рядом с папкой
    профилей, а не внутри неё, чтобы он не появлялся в списке."""
    root = Path(profiles_dir)
    return root.parent / f"{root.name} (удалённые)"


def delete_profile(profiles_dir: str | Path, path: str | Path, trash=None) -> Path | None:
    """Убирает папку профиля: в Корзину (trash(путь) -> bool), а если не
    вышло — переносит в removed_profiles_dir. Насовсем ничего не стирается.

    Возвращает, куда перенесена папка (None — в Корзину). Трогает только
    папку профиля внутри profiles_dir, иначе ValueError."""
    import shutil
    import time

    root = Path(profiles_dir).resolve()
    d = Path(path).resolve()
    if d.parent != root or not (d / PROFILE_FILE).exists():
        raise ValueError(f"Это не папка почерка в {root}: {d}")
    if trash is not None:
        try:
            if trash(str(d)) and not d.exists():
                return None
        except Exception:
            pass
    dest_root = removed_profiles_dir(root)
    dest_root.mkdir(parents=True, exist_ok=True)
    dest = dest_root / d.name
    if dest.exists():
        dest = dest_root / f"{d.name} {time.strftime('%Y-%m-%d %H-%M-%S')}"
    shutil.move(str(d), str(dest))
    return dest


# что входит в шаблон вида: значения элементов окна, как они хранятся в настройках
VIEW_TEMPLATE_KEYS = ("page", "paper", "margins", "ink", "neatness10", "tiredness10", "corrections10",
                      "live_edge10", "join_enabled", "join_percent", "smooth10", "weight10", "size_mm", "pitch_mm")


def load_view_templates(raw) -> dict[str, dict]:
    """Шаблоны вида из настроек (строка JSON). Испорченная строка — пустой список,
    лишние ключи отбрасываются."""
    import json

    try:
        data = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(name): {k: v for k, v in vals.items() if k in VIEW_TEMPLATE_KEYS}
            for name, vals in data.items() if isinstance(vals, dict) and str(name).strip()}


def dump_view_templates(templates: dict[str, dict]) -> str:
    import json

    return json.dumps(templates, ensure_ascii=False, sort_keys=True)


@dataclass
class ImportResult:
    profile_dir: Path
    profile_name: str
    pages_found: list[int] = field(default_factory=list)
    added: int = 0
    empty_cells: int = 0
    files_without_markers: list[str] = field(default_factory=list)
    total_samples: int = 0
    skipped: list[str] = field(default_factory=list)  # уже импортированы раньше
    crossed: list[str] = field(default_factory=list)  # отключённые зачёркнутые образцы
    turned_off: int = 0  # отключены при просмотре импорта

    def summary(self) -> str:
        pages = ", ".join(str(p + 1) for p in sorted(set(self.pages_found))) or "нет"
        lines = [f"Профиль «{self.profile_name}»", f"Найдены страницы бланка: {pages}",
                 f"Добавлено образцов: {self.added} (всего в профиле: {self.total_samples})"]
        if self.turned_off:
            lines.append(f"Отключено при просмотре: {self.turned_off}. Вернуть их можно в меню "
                         "Почерк → Редактор букв.")
        if self.crossed:
            lines.append(f"Отключены образцы, похожие на зачёркнутые: {' '.join(self.crossed)}. "
                         "Вернуть их можно в меню Почерк → Редактор букв.")
        if self.skipped:
            lines.append("Пропущены, уже импортированы раньше:")
            lines += [f"  • {Path(f).name}" for f in self.skipped]
        if self.files_without_markers:
            lines.append("Не найдены угловые метки бланка (лист должен быть виден целиком):")
            lines += [f"  • {f}" for f in self.files_without_markers]
        return "\n".join(lines)


@dataclass
class ImportPreview:
    """Вырезанные из сканов буквы до того, как они попадут в профиль."""
    profile_dir: Path
    profile_name: str
    new_files: list[Path]
    skipped: list[str]
    report: ImportReport

    @property
    def samples(self) -> list[ExtractedSample]:
        return self.report.samples


def scan_import(profile_dir: str | Path, name: str, files: list[str | Path], progress=None) -> ImportPreview:
    """Вырезает буквы из сканов, профиль пока не меняет."""
    root = Path(profile_dir)
    prof = Profile.load(root) if (root / PROFILE_FILE).exists() else None
    new, skipped = [], []
    for f in map(Path, files):
        (skipped if prof is not None and f.exists() and prof.is_imported(f) else new).append(f)
    rep = import_files(new, progress) if new else ImportReport()
    return ImportPreview(root, prof.name if prof else name, new, [str(f) for f in skipped], rep)


def finish_import(preview: ImportPreview, keep: list[bool] | None = None, progress=None) -> ImportResult:
    """Добавляет вырезанные буквы в профиль (создаёт его, если нет).

    keep — для каждого образца: брать ли его. Не взятые тоже сохраняются,
    но отключёнными: их можно вернуть в «Редакторе букв»."""
    root = preview.profile_dir
    prof = Profile.load(root) if (root / PROFILE_FILE).exists() else Profile.create(root, preview.profile_name)
    rep = preview.report
    if not preview.new_files:
        return ImportResult(root, prof.name, total_samples=len(prof.samples), skipped=preview.skipped)
    added = prof.add_extracted(rep.samples, progress=progress)
    if keep is not None:
        for s, k in zip(added, keep):
            s.enabled = bool(k)
        prof.measure()
    crossed = disable_crossed(prof, among=[s for s in added if s.enabled], save=False)
    for f in preview.new_files:
        prof.mark_imported(f)
    prof.save()
    off = sum(1 for s in added if not s.enabled) - len(crossed)
    return ImportResult(root, prof.name, list(rep.pages_found), len(added), rep.empty_cells,
                        list(rep.files_without_markers), len(prof.samples), preview.skipped,
                        [s.text for s in crossed], off)


def import_scans(profile_dir: str | Path, name: str, files: list[str | Path]) -> ImportResult:
    """Добавляет образцы из сканов бланка в профиль; создаёт профиль, если его нет."""
    return finish_import(scan_import(profile_dir, name, files))


DEMO_NAME = "Пример почерка"
DEMO_FONT = Path(__file__).parent / "assets" / "Caveat.ttf"
DEMO_TEXT = """# Фотосинтез
>> Двадцать пятое октября
Фотосинтез — образование органических веществ из углекислого газа и воды на свету.
Где происходит: в _хлоропластах_ клеток листа.
- световая фаза: вода расщепляется, выделяется кислород
- темновая фаза: из CO_2 образуется глюкоза
6CO_2 + 6H_2O -> C_6H_12O_6 + 6O_2
[[Свет — источник энергии]]

1. Какой газ выделяют растения на свету?
2. Где в клетке идёт фотосинтез?"""


def make_demo_profile(profiles_dir: str | Path) -> Path:
    """Пример почерка, чтобы посмотреть программу до того, как заполнен свой бланк.

    Бланк заполняется рукописным шрифтом Caveat и импортируется как обычный
    скан, поэтому пример ведёт себя как настоящий профиль (только буквы
    ровнее, чем у живой руки)."""
    import tempfile

    from .synthetic import fill_template

    root = profile_dir_for(profiles_dir, DEMO_NAME)
    if (root / PROFILE_FILE).exists():
        return root
    with tempfile.TemporaryDirectory() as d:
        files = []
        for i, page in enumerate(fill_template(str(DEMO_FONT), seed=5)):
            files.append(Path(d) / f"пример_{i + 1}.png")
            Image.fromarray(page).save(files[-1])
        rep = import_files(files)
    prof = Profile.create(root, DEMO_NAME)
    prof.add_extracted(rep.samples)
    prof.save()
    return root


def disable_crossed(prof: Profile, among: list[GlyphSample] | None = None, save: bool = True) -> list[GlyphSample]:
    """Отключает образцы, похожие на зачёркнутые (при импорте — только среди
    новых, чтобы не трогать то, что пользователь вернул сам). Они остаются в
    профиле, и их можно вернуть в окне «Редактор букв»."""
    crossed = prof.find_crossed()
    if among is not None:
        ids = {s.id for s in among}
        crossed = [s for s in crossed if s.id in ids]
    for s in crossed:
        s.enabled = False
    if crossed:
        prof.measure()
        if save:
            prof.save()
    return crossed


Stroke = list[tuple[float, float]]  # точки штриха в мм от левого верхнего угла клетки


def _smooth(pts: Stroke, k: int = 2) -> Stroke:
    """Сглаживание дрожи тачпада: скользящее среднее, концы на месте."""
    if len(pts) < 3:
        return pts
    a = np.asarray(pts, np.float64)
    out = a.copy()
    for i in range(1, len(a) - 1):
        lo, hi = max(0, i - k), min(len(a), i + k + 1)
        out[i] = a[lo:hi].mean(axis=0)
    return [tuple(p) for p in out]


def strokes_to_alpha(strokes: list[Stroke], stroke_mm: float, baseline_mm: float,
                     dpi: int = 300) -> tuple[np.ndarray, float]:
    """Штрихи (мм) → картинка образца, как у отсканированных: плотность чернил
    0..1 при 300 dpi, обрезанная по чернилам; и базовая линия в пикселях."""
    import cv2
    from PIL import ImageDraw

    ss = 3  # рисуем крупнее и уменьшаем — края штриха сглаживаются
    k = dpi / 25.4 * ss
    pts_all = [p for st in strokes for p in st]
    if not pts_all:
        raise ValueError("Пустой рисунок")
    xs, ys = [p[0] for p in pts_all], [p[1] for p in pts_all]
    pad = stroke_mm * 2 + 0.5
    x0, y0 = min(xs) - pad, min(ys) - pad
    w = int((max(xs) - x0 + pad) * k) + 1
    h = int((max(ys) - y0 + pad) * k) + 1
    im = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(im)
    r = max(stroke_mm * k / 2, 1.0)
    for st in strokes:
        pts = [((x - x0) * k, (y - y0) * k) for x, y in _smooth(st)]
        if len(pts) > 1:
            d.line(pts, fill=255, width=int(round(2 * r)), joint="curve")
        for x, y in (pts[0], pts[-1]) if len(pts) > 1 else pts:
            d.ellipse((x - r, y - r, x + r, y + r), fill=255)
    im = im.resize((max(1, w // ss), max(1, h // ss)), Image.LANCZOS)
    alpha = cv2.GaussianBlur(np.asarray(im, np.float32) / 255.0, (0, 0), 0.6)
    return alpha, (baseline_mm - y0) * dpi / 25.4


def add_drawn_sample(prof: Profile, text: str, strokes: list[Stroke], baseline_mm: float,
                     style: str = "body") -> GlyphSample:
    alpha, baseline = strokes_to_alpha(strokes, prof.params.stroke_mm, baseline_mm)
    s = prof.add_drawn(text, alpha, baseline, style)
    prof.save()
    return s


def coverage_text(prof: Profile) -> str:
    lines = [f"Профиль «{prof.name}»: {len(prof.samples)} образцов", ""]
    for group, info in prof.coverage().items():
        if group == "стоит добавить":
            lines.append("")
            lines.append(f"Мало вариантов у частых букв (меньше 6): {info}. Заполните ещё раз дополнительный бланк."
                         if info else "Частых букв достаточно.")
        elif isinstance(info, dict):
            lines.append(f"{group.capitalize()}: нет — {info['нет'] or '—'}; "
                         f"один вариант — {info['один вариант'] or '—'}")
        else:
            lines.append(f"{group.capitalize()}: {', '.join(info) or '—'}")
    return "\n".join(lines)


@dataclass
class Options:
    """То, что пользователь выбирает в окне."""
    paper: str = "grid"
    page: str = "A4"
    seed: int = DEFAULT_SEED
    neatness: float = 1.0
    size_mm: float | None = None  # None — как в образцах
    pitch_mm: float = 10.0
    show_missing: bool = False
    margins: str = ""  # left | outer | none; пусто — как принято для формата
    real_paper: bool = False  # печать на настоящий листок: только чернила
    offset_x_mm: float = 0.0  # подстройка под принтер (для печати на листок)
    offset_y_mm: float = 0.0
    spread: bool = False  # двойной листок целиком: две страницы рядом, с оборотом
    nested: bool = True  # листки вкладываются друг в друга, как в тетради (иначе — стопкой)
    tiredness: float = 0.0  # 0–1: рука устаёт к концу конспекта
    corrections: float = 0.0  # доля слов с зачёркнутой опиской перед ними
    live_edge: float = 1.0  # 0–2: насколько гуляет начало строк у левого края
    flip_back: bool = False  # двойной листок: внутренняя сторона печатается повёрнутой на 180°
    smoothness: float = 0.5  # 0–1: насколько плавные контуры букв (0 — как в скане)
    ink: str = ""  # цвет ручки из INKS; пусто — как в профиле
    weight: float = 1.0  # толщина линии: 1 — как на скане

    join_rate: float | None = None
    notebook_pages: int = 0  # вместимость одной тетради, 0 — по тексту
    black_print: bool = True
    a4_feed: bool = False
    a4_centered: bool = False
    fold_adjust_mm: float = 0.0

    notebook_width_mm: float = 170.0
    notebook_height_mm: float = 205.0
    red_line_mm: float = 20.0
    # Непечатаемая область в ориентации задания: слева, сверху, справа, снизу.
    printer_margins_mm: tuple = (4., 4., 4., 4.)

    @property
    def a4_spread(self):
        return self.use_spread and self.real_paper and self.a4_feed

    @property
    def second_start_mm(self):
        return self.fmt.size_mm[0] + self.fold_adjust_mm

    @property
    def a4_origin_x_mm(self) -> float:
        if self.a4_spread and self.a4_centered:
            return (297.0 - 2 * self.fmt.size_mm[0]) / 2
        return 0.0

    @property
    def fmt(self) -> PageFormat:
        fmt = FORMAT_BY_KEY.get(self.page, FORMAT_BY_KEY["A4"])
        if self.page == "notebook" and self.real_paper:
            return replace(fmt, size_mm=(self.notebook_width_mm, self.notebook_height_mm),
                           outer_mm=self.red_line_mm)
        return fmt

    @property
    def use_spread(self) -> bool:
        return self.spread and self.page == "notebook"

    @property
    def margin_mode(self) -> str:
        return self.margins or self.fmt.margins

    def settings(self, dpi: int) -> lay.Settings:
        f = self.fmt
        mode = self.margin_mode
        top = 0.0 if self.page == "notebook" else lay.Settings.margin_top_mm
        if self.paper == "lines":
            # Линейки рисуются от верхнего поля, а строки встают на клетку 5 мм:
            # подбираем поле так, чтобы первая строка легла ровно на линейку.
            g = lay.Settings.grid_mm
            top = math.ceil((top + self.pitch_mm) / g) * g - self.pitch_mm
        return lay.Settings(margin_top_mm=top, page=self.page if self.page in ("A4", "A5") else "A4", page_size_mm=f.size_mm,
                            paper=self.paper, dpi=dpi, seed=self.seed, neatness=self.neatness,
                            x_height_mm=self.size_mm, line_pitch_mm=self.pitch_mm,
                            highlight_missing=self.show_missing and not self.real_paper,
                            margin_line=mode != "none",
                            margin_left_mm=f.outer_mm if mode != "none" else f.inner_mm,
                            margin_right_mm=f.inner_mm,
                            tiredness=self.tiredness, corrections=self.corrections, live_edge=self.live_edge,
                            smoothness=self.smoothness, ink_color=INK_COLORS.get(self.ink),
                            weight=self.weight, join_rate=self.join_rate)


@dataclass
class PrintImage:
    """Одна сторона. Храним команды отрисовки, пока она не понадобится принтеру."""
    size: tuple[int, int]
    draw: Callable[[], Image.Image]
    ready: Image.Image | None = None

    def take(self) -> Image.Image:
        if self.ready is None:
            return self.draw()
        image, self.ready = self.ready, None
        return image


def _adjust_print(image, opts, dpi, rotate):
    if isinstance(image, PrintImage):
        return PrintImage(image.size, lambda: _adjust_print(image.take(), opts, dpi, rotate))
    return printer_shift(image.rotate(180) if rotate else image, opts, dpi)


def prepare_print(text, prof, opts, page_range="", preview=None):
    plan = render_text(text, prof, opts, PRINT_DPI, True, page_range, deferred=True, preview=preview)
    if plan.images:
        first = 1 if plan.blank and plan.blank[0] else 0
        image = plan.images[first]
        image.ready = image.draw()
    return plan


@dataclass
class Rendered:
    images: list[Image.Image | PrintImage]
    missing: set[str]
    dpi: int
    size_mm: tuple[float, float] = (210.0, 297.0)
    labels: list[str] = field(default_factory=list)  # подписи сторон листков (для разворота)
    blank: list[bool] = field(default_factory=list)  # сторона листка без текста: не печатается

    fold_x_px: list[int] = field(default_factory=list)
    preview_layout: lay.Layout | None = None
    preview_text: str = ""
    preview_profile: Profile | None = None

    @property
    def is_spread(self) -> bool:
        return bool(self.labels)

    def side_indices(self, inner: bool) -> list[int]:
        """Стороны разворота: снаружи (чётные) или внутри (нечётные)."""
        return list(range(int(inner), len(self.images), 2))

    def sheets(self) -> list[tuple[int, int | None]]:
        """Двойные листки по порядку: (наружная сторона, внутренняя или None, если она пустая)."""
        out = []
        for k in range(0, len(self.images), 2):
            inner = k + 1 if not (self.blank and self.blank[k + 1]) else None
            out.append((k, inner))
        return out


def _mirror_page(page: lay.Page, dx: float) -> lay.Page:
    """Сдвигает строки правой страницы тетради: поле у неё справа."""
    glyphs = [replace(g, x=g.x + dx) for g in page.glyphs]
    conns = [replace(c, p0=(c.p0[0] + dx, c.p0[1]), p1=(c.p1[0] + dx, c.p1[1])) for c in page.connectors]
    lines = [replace(ln, points=[(x + dx, y) for x, y in ln.points]) for ln in page.lines]
    return replace(page, glyphs=glyphs, connectors=conns, lines=lines)


def printer_shift(im: Image.Image, opts: Options, dpi: int) -> Image.Image:
    """Сдвиг под принтер. Применяется к тому, что целиком ложится в лоток:
    к странице или ко всей стороне двойного листка. Если сдвигать каждую
    страницу разворота по отдельности, правая страница обрезается по линии
    сгиба — буквы в начале строк теряют пару миллиметров."""
    dx, dy = round(mm_to_px(opts.offset_x_mm, dpi)), round(mm_to_px(opts.offset_y_mm, dpi))
    if not (dx or dy):
        return im
    moved = Image.new("RGB", im.size, (255, 255, 255))
    moved.paste(im, (dx, dy))
    return moved


def selected_pages(expression: str, count: int) -> set[int]:
    if not expression.strip():
        return set(range(1, count + 1))
    import re
    pages = set()
    for item in expression.split(","):
        match = re.fullmatch(r"\s*(\d+)\s*(?:[-–—]\s*(\d+))?\s*", item)
        if not match:
            raise ValueError("Введите номера страниц через запятую, например 1, 3–5.")
        start = int(match[1])
        end = int(match[2] or start)
        if not 1 <= start <= end <= count:
            raise ValueError(f"В конспекте {count} стр. Проверьте диапазон {item.strip()}.")
        pages.update(range(start, end + 1))
    return pages


def spread_text_area(opts: Options):
    """Начало текста для каждой колонки и ширина каждой строки в миллиметрах."""
    fmt = opts.fmt
    w, h = fmt.size_mm
    step = opts.second_start_mm if opts.a4_spread else w
    canvas_w, canvas_h = (297., 210.) if opts.a4_spread else (2*w, h)
    ml, mt, mr, mb = opts.printer_margins_mm
    # Запас для выступающих штрихов и небольших вариаций начала строк.
    # Keep nominal line breaks unless the correction would move ink outside
    # the printable area. Extra driver space must not lengthen the lines.
    xmin = ml + 3 - opts.a4_origin_x_mm + max(0., -opts.offset_x_mm)
    xmax = canvas_w - mr - 3 - opts.a4_origin_x_mm - max(0., opts.offset_x_mm)
    ymin = mt - opts.offset_y_mm
    ymax = canvas_h - mb - opts.offset_y_mm
    if opts.flip_back:
        xmin, xmax = max(xmin, step + w - xmax), min(xmax, step + w - xmin)
        ymin, ymax = max(ymin, h - ymax), min(ymax, h - ymin)
    starts, widths = [], []
    for col, origin in enumerate((0., step)):
        line_left = opts.margin_mode == "left" or (opts.margin_mode == "outer" and col == 0)
        line_right = opts.margin_mode == "outer" and col == 1
        left = max(fmt.outer_mm + 2 if line_left else fmt.inner_mm, xmin - origin)
        right = min(w - (fmt.outer_mm + 2 if line_right else fmt.inner_mm), xmax - origin)
        if col == 0:
            right = min(right, step - fmt.inner_mm)
        starts.append(left)
        widths.append(right - left)
    if min(widths) < 30 or min(h, ymax) - max(0, ymin) < 40:
        raise ValueError("Слишком мало места для текста. Проверьте размеры листка и сдвиг принтера.")
    return starts, tuple(widths), max(0., ymin), max(0., h - ymax)


def render_text(text: str, prof: Profile, opts: Options, dpi: int = PREVIEW_DPI,
                for_print: bool = False, page_range: str = "", cancelled=None,
                first_page=None, *, deferred=False, preview: Rendered | None = None, progress=None) -> Rendered:
    """Текст → картинки страниц. Вёрстка в миллиметрах, поэтому предпросмотр
    и печать при разном dpi дают одинаковые страницы.

    for_print: чернила сплошным цветом на белом (см. render._draw_solid); с
    real_paper на картинке только текст (бумага — настоящий листок)."""
    f = opts.fmt
    if not text.strip() or (cancelled is not None and cancelled()):
        return Rendered([], set(), dpi, f.size_mm)
    s = opts.settings(dpi)
    calibrated = opts.real_paper and opts.use_spread
    if calibrated:
        starts, widths, top, bottom = spread_text_area(opts)
        base = s.margin_left_mm + (2. if s.margin_line else 0.)
        # Верстаем один раз, затем ставим строку в измеренную область своей страницы.
        # Ограничение принтера относится к верхнему краю букв.
        # Вёрстка сама прибавляет шаг строки к полю, чтобы получить базовую линию.
        ascent = max(6.0, 1.5 * (s.x_height_mm or prof.params.x_height_mm))
        min_top_margin = top + ascent - s.line_pitch_mm
        s = replace(s, spread_widths=widths,
                    margin_top_mm=max(s.margin_top_mm, min_top_margin),
                    margin_bottom_mm=max(s.margin_bottom_mm, bottom + 5))
    # Координаты вёрстки заданы в мм. Поля драйвера могут изменить ширину строк.
    layout = None
    if preview and preview.preview_profile is prof and preview.preview_text == text:
        previous = preview.preview_layout
        if previous and replace(previous.settings, dpi=dpi) == s:
            layout = previous
    if layout is None:
        layout = lay.typeset(text, prof, s)
    ink_only = for_print and opts.real_paper
    W = s.page_mm[0]
    pages = list(layout.pages)
    if opts.use_spread:
        pages += [lay.Page() for _ in range(-len(pages) % 4)]  # листок — четыре страницы
    chosen = selected_pages(page_range, len(layout.pages))
    images = []
    placeholder = None
    for i, page in enumerate(pages):
        if progress:
            progress(i, len(pages))
        if cancelled is not None and cancelled():
            return Rendered([], set(), dpi, f.size_mm)
        if page_range and i + 1 not in chosen:
            if opts.use_spread:
                if placeholder is None:
                    placeholder = Image.new("RGB", tuple(round(mm_to_px(v, dpi)) for v in s.page_mm), "white")
                images.append(placeholder)
            continue
        ps = s
        if calibrated:
            col = 1 - i % 2
            page = _mirror_page(page, starts[col] - base)
            if col and opts.margin_mode == "outer":
                ps = replace(s, margin_left_mm=W - f.outer_mm)
        elif opts.margin_mode == "outer" and i % 2 == 0:  # правая страница: поле справа
            page = _mirror_page(page, f.inner_mm - (f.outer_mm + 2.0))
            ps = replace(s, margin_left_mm=W - f.outer_mm)
        if for_print:
            ps = replace(ps, solid_print=True, ink_color=(0, 0, 0) if opts.black_print else ps.ink_color)
        if ink_only:
            ps = replace(ps, paper="blank")
        if deferred:
            size = tuple(round(mm_to_px(v, dpi)) for v in s.page_mm)
            images.append(PrintImage(size, partial(render_page, page, prof, ps, i)))
        else:
            images.append(render_page(page, prof, ps, i))
        if i == 0 and first_page is not None and len(layout.pages) > 4:
            first_page(images[0], len(layout.pages))
    r = Rendered(images, set(layout.missing), dpi, s.page_mm)
    if opts.use_spread:
        r = to_spreads(r, len(layout.pages), opts.nested, opts if opts.a4_spread else None,
                       opts.notebook_pages, chosen if page_range else None, release_pages=True)
    if first_page is not None or cancelled is not None:
        r.preview_layout = layout
        r.preview_text = text
        r.preview_profile = prof
    if ink_only and not opts.a4_spread:
        # Сдвиг принтера одинаков для каждой стороны в лотке, поэтому оборот
        # сначала поворачиваем, а потом сдвигаем.
        r.images = [_adjust_print(im, opts, dpi, r.is_spread and k % 2 and opts.flip_back)
                    for k, im in enumerate(r.images)]
    return r


def sheet_pages(sheets: int, nested: bool) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    """Номера страниц на сторонах каждого листка: ((снаружи слева, справа), (внутри слева, справа)).

    Стопкой: листок 1 — страницы 1–4, листок 2 — 5–8… Тетрадкой (вложены друг
    в друга): листок 1 самый внешний, на нём первые две и последние две страницы,
    самый внутренний листок — середина конспекта."""
    out = []
    for i in range(sheets):
        if nested:
            last = 4 * sheets
            out.append(((last - 2 * i, 2 * i + 1), (2 * i + 2, last - 2 * i - 1)))
        else:
            k = 4 * i
            out.append(((k + 4, k + 1), (k + 2, k + 3)))
    return out


def _compose_side(sources, step, paper_size, canvas_size, rotate, dx, dy, release_pages):
    side = Image.new("RGB", paper_size, "white")
    for col, source in sources:
        image = source.take() if isinstance(source, PrintImage) else source
        side.paste(image, (col * step, 0))
        if release_pages:
            image.close()
    if rotate:
        side = side.rotate(180)
    if canvas_size == paper_size and not (dx or dy):
        return side
    canvas = Image.new("RGB", canvas_size, "white")
    canvas.paste(side, (dx, dy))
    return canvas


def to_spreads(r: Rendered, real: int | None = None, nested: bool = False, feed: Options | None = None,
               notebook_pages: int = 0, chosen: set[int] | None = None, *,
               release_pages: bool = False) -> Rendered:
    """Страницы тетради → стороны развёрнутых двойных листков (две страницы рядом).

    У каждого листка сначала печатается наружная сторона, потом листок
    переворачивают и печатают внутреннюю. real — сколько страниц с текстом;
    сторона, где обе страницы пустые, помечается в blank и не печатается."""
    w, h = r.images[0].size
    deferred = any(isinstance(image, PrintImage) for image in r.images)
    real = len(r.images) if real is None else real
    sheets = len(r.images) // 4
    sides, labels, blank, folds = [], [], [], []
    capacity = notebook_pages // 4 or sheets
    plan = []
    for start in range(0, sheets, capacity):
        for outer, inner in sheet_pages(capacity, nested):
            pair = tuple(tuple(n + 4 * start for n in side) for side in (outer, inner))
            plan.append(pair)
    visible = set(range(1, real + 1)) if chosen is None else chosen
    for i, (outer, inner) in enumerate(plan):
        if not visible.intersection(outer + inner):
            continue
        for nums, where in ((outer, "снаружи"), (inner, "внутри")):
            step = round(mm_to_px(feed.second_start_mm, r.dpi)) if feed else w
            sources = [(col, r.images[num - 1]) for col, num in enumerate(nums)
                       if num <= len(r.images) and (chosen is None or num in chosen)]
            rotate = bool(feed and feed.flip_back and where == "внутри")
            dx = round(mm_to_px(feed.a4_origin_x_mm + feed.offset_x_mm, r.dpi)) if feed else 0
            dy = round(mm_to_px(feed.offset_y_mm, r.dpi)) if feed else 0
            fold = (w if rotate else step) + dx
            size = tuple(round(mm_to_px(v, r.dpi)) for v in (297, 210)) if feed else (step + w, h)
            draw = partial(_compose_side, sources, step, (step + w, h), size, rotate, dx, dy, release_pages)
            if deferred:
                side = PrintImage(size, draw)
            else:
                side = draw()
            sides.append(side)
            folds.append(fold)
            empty = not visible.intersection(nums)
            shown = [str(x) if x in visible else "пусто" for x in nums]
            sheet_name = (f"Тетрадь {i // capacity + 1} · листок {i % capacity + 1}" if notebook_pages
                          else f"Листок {i + 1}")
            labels.append(f"{sheet_name}, {where}: " + ("пусто, не печатается" if empty
                                                          else f"слева {shown[0]}, справа {shown[1]}"))
            blank.append(empty)
    W, H = r.size_mm
    return Rendered(sides, r.missing, r.dpi, (297., 210.) if feed else (2 * W, H), labels, blank, folds)


def export_pdf(text: str, prof: Profile, opts: Options, path: str | Path, dpi: int = EXPORT_DPI, progress=None) -> Rendered:
    r = render_text(text, prof, opts, dpi, for_print=True, progress=progress)
    if progress:
        progress(0, 0)
    save_pdf(r.images, path, dpi)
    return r


# ---------- текст из файлов и вставки ----------

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def docx_text(path: str | Path) -> str:
    """Текст документа Word: заголовки → «# », списки → «- », абзацы — строки."""
    import zipfile
    from xml.etree import ElementTree as ET

    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    lines = []
    for p in root.iter(f"{_W}p"):
        parts = []
        for el in p.iter():
            if el.tag == f"{_W}t" and el.text:
                parts.append(el.text)
            elif el.tag in (f"{_W}tab", f"{_W}br"):
                parts.append(" ")
        text = " ".join("".join(parts).split())
        style = p.find(f"{_W}pPr/{_W}pStyle")
        name = (style.get(f"{_W}val") or "").lower() if style is not None else ""
        if not text:
            if lines and lines[-1]:
                lines.append("")
            continue
        if "heading" in name or "заголов" in name or name == "title":
            lines.append("# " + text)
        elif p.find(f"{_W}pPr/{_W}numPr") is not None or "list" in name:
            lines.append("- " + text)
        else:
            lines.append(text)
    return "\n".join(lines).strip()


def read_text_file(path: str | Path) -> str:
    path = Path(path)
    if path.suffix.lower() == ".docx":
        return docx_text(path)
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1251"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


_DAYS = ("первое второе третье четвёртое пятое шестое седьмое восьмое девятое десятое одиннадцатое "
         "двенадцатое тринадцатое четырнадцатое пятнадцатое шестнадцатое семнадцатое восемнадцатое "
         "девятнадцатое двадцатое").split()
_MONTHS = ("января февраля марта апреля мая июня июля августа сентября октября ноября декабря").split()


def date_words(d) -> str:
    """23 октября → «Двадцать третье октября», как пишут в школьных тетрадях."""
    n = d.day
    if n <= 20:
        day = _DAYS[n - 1]
    elif n == 30:
        day = "тридцатое"
    else:
        day = ("двадцать " if n < 30 else "тридцать ") + _DAYS[n % 10 - 1]
    return f"{day[0].upper()}{day[1:]} {_MONTHS[d.month - 1]}"


def next_question_number(text_before: str) -> int:
    """Номер следующего вопроса: на единицу больше последнего «N.» выше курсора."""
    import re

    nums = re.findall(r"^\s*(\d{1,3})[.)]\s", text_before, re.M)
    return int(nums[-1]) + 1 if nums else 1
