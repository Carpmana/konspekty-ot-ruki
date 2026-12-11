"""Окно запускается без экрана (offscreen) и делает основные действия."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtCore = pytest.importorskip("PySide6.QtCore", exc_type=ImportError)
QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from konspekt import gui  # noqa: E402
from konspekt import service as sv  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def window(app, profile, tmp_path):
    qs = QtCore.QSettings(str(tmp_path / "settings.ini"), QtCore.QSettings.IniFormat)
    w = gui.MainWindow(profile.root.parent, qs)
    yield w
    wait_idle(app, w)
    w.close()


def wait_idle(app, w, timeout_s=60):
    timer = QtCore.QElapsedTimer()
    timer.start()
    while w.busy() or w.timer.isActive():
        app.processEvents(QtCore.QEventLoop.AllEvents, 50)
        assert timer.elapsed() < timeout_s * 1000, "фоновая задача не закончилась"


def test_defaults(window):
    assert window.profile_box.currentText() == "Тест"
    assert window.profile is not None
    assert window.paper_box.currentData() == "grid"
    assert window.seed_spin.value() == sv.DEFAULT_SEED
    assert window.options().size_mm is None
    assert window.page_box.currentData() == "notebook"
    assert window.margin_box.currentData() == "outer"
    assert not window.off_x.isVisibleTo(window)


def test_format_switch_sets_margin_and_pitch(window):
    window.page_box.setCurrentIndex(window.page_box.findData("A4"))
    assert window.margin_box.currentData() == "left"
    window.page_box.setCurrentIndex(window.page_box.findData("notebook"))
    window.paper_box.setCurrentIndex(window.paper_box.findData("lines"))
    assert window.pitch_spin.value() == sv.NOTEBOOK_LINE_PITCH_MM
    window.paper_box.setCurrentIndex(window.paper_box.findData("grid"))
    assert window.pitch_spin.value() == 10.0
    window.real_paper.setChecked(True)
    assert window.off_x.isVisibleTo(window.print_page)
    assert window.options().real_paper


def test_preview_and_regenerate(app, window):
    window.text_edit.setPlainText("# Заголовок\nОщущение — это отражение свойств предметов. Ъ")
    window.refresh_preview()
    wait_idle(app, window)
    assert window.pages.page_count() == 1
    window.next_variant()
    assert window.seed_spin.value() == sv.DEFAULT_SEED + 1
    wait_idle(app, window)
    assert window.pages.page_count() == 1


def test_settings_are_remembered(app, profile, tmp_path):
    qs = QtCore.QSettings(str(tmp_path / "s.ini"), QtCore.QSettings.IniFormat)
    w = gui.MainWindow(profile.root.parent, qs)
    w.text_edit.setPlainText("привет")
    w.paper_box.setCurrentIndex(w.paper_box.findData("lines"))
    w.seed_spin.setValue(11)
    wait_idle(app, w)
    w.close()
    w2 = gui.MainWindow(profile.root.parent, qs)
    assert w2.text_edit.toPlainText() == "привет"
    assert w2.paper_box.currentData() == "lines"
    assert w2.seed_spin.value() == 11
    wait_idle(app, w2)
    w2.close()


def test_no_profiles_shows_hint(app, tmp_path):
    qs = QtCore.QSettings(str(tmp_path / "s.ini"), QtCore.QSettings.IniFormat)
    w = gui.MainWindow(tmp_path / "пусто", qs)
    assert w.profile is None
    assert w.pages.page_count() == 0
    assert "Импорт" in w.pages._hint.text()
    w.close()


def test_broken_profile_reason_is_shown(app, tmp_path):
    bad = tmp_path / "profiles" / "Мой_почерк"
    bad.mkdir(parents=True)
    (bad / "profile.json").write_text('{"format": 99}', encoding="utf-8")
    qs = QtCore.QSettings(str(tmp_path / "s.ini"), QtCore.QSettings.IniFormat)
    w = gui.MainWindow(tmp_path / "profiles", qs)
    assert w.profile is None
    hint = w.pages._hint.text()
    assert "не открылся" in hint and "Мой_почерк" in hint and "99" in hint
    w.close()


def test_print_is_real_size(app, window, profile, tmp_path):
    from PySide6.QtGui import QPageLayout, QPageSize
    from PySide6.QtPrintSupport import QPrinter

    import pymupdf

    out = tmp_path / "печать.pdf"
    printer = QPrinter(QPrinter.HighResolution)
    printer.setOutputFormat(QPrinter.PdfFormat)
    printer.setOutputFileName(str(out))
    printer.setPageLayout(QPageLayout(QPageSize(QPageSize.A4), QPageLayout.Portrait, printer.pageLayout().margins()))
    printer.setFullPage(True)
    pages = sv.render_text("Ощущение — это отражение свойств.", profile, sv.Options(page="A4"), dpi=72)
    window._paint_to_printer(printer, pages, ask_flip=False)
    with pymupdf.open(out) as d:
        assert d.page_count == 1
        assert abs(d[0].rect.width / 72 * 25.4 - 210) < 1.5

    out2 = tmp_path / "листок.pdf"
    printer.setOutputFileName(str(out2))
    printer.setPageLayout(QPageLayout(gui.page_size("notebook"), QPageLayout.Portrait,
                                      printer.pageLayout().margins()))
    pages = sv.render_text("Ощущение.", profile, sv.Options(page="notebook", real_paper=True), 72, True)
    window._paint_to_printer(printer, pages, ask_flip=False)
    with pymupdf.open(out2) as d:
        assert abs(d[0].rect.width / 72 * 25.4 - 170) < 1.5
        assert abs(d[0].rect.height / 72 * 25.4 - 205) < 1.5


def test_samples_dialog_disables_and_saves(app, window):
    from konspekt.profile import Profile

    dlg = gui.SamplesDialog(window, window.profile, "а")
    buttons = dlg.buttons_for_current()
    assert len(buttons) == len(window.profile.variants("а")) >= 2
    sid = buttons[0].property("sample_id")
    buttons[0].click()
    assert dlg.changed() == 1
    dlg.reject()  # отмена ничего не сохраняет
    assert all(s.enabled for s in Profile.load(window.profile.root).samples if s.id == sid)


def test_crossed_offer_and_samples_save(app, profile, tmp_path, monkeypatch):
    from test_service import crossed_copy

    from konspekt.profile import Profile

    prof, sid = crossed_copy(profile, tmp_path)
    monkeypatch.setattr(gui.QMessageBox, "question", lambda *a, **k: gui.QMessageBox.Yes)
    qs = QtCore.QSettings(str(tmp_path / "s.ini"), QtCore.QSettings.IniFormat)
    w = gui.MainWindow(tmp_path, qs)
    assert not next(s for s in w.profile.samples if s.id == sid).enabled
    assert not next(s for s in Profile.load(prof.root).samples if s.id == sid).enabled

    dlg = gui.SamplesDialog(w, w.profile, "п")
    b = next(b for b in dlg.buttons_for_current() if b.property("sample_id") == sid)
    assert not b.isChecked()
    b.click()  # вернуть образец
    dlg._save()
    assert next(s for s in Profile.load(prof.root).samples if s.id == sid).enabled
    wait_idle(app, w)
    w.close()


def test_print_double_sheet(app, window, profile, tmp_path):
    from PySide6.QtGui import QPageLayout
    from PySide6.QtPrintSupport import QPrinter

    import pymupdf

    out = tmp_path / "двойной.pdf"
    printer = QPrinter(QPrinter.HighResolution)
    printer.setOutputFormat(QPrinter.PdfFormat)
    printer.setOutputFileName(str(out))
    printer.setPageLayout(QPageLayout(gui.page_size("notebook", True), QPageLayout.Landscape,
                                      printer.pageLayout().margins()))
    printer.setFullPage(True)
    r = sv.render_text("Ощущение.", profile, sv.Options(page="notebook", spread=True, real_paper=True), 72, True)
    window._paint_to_printer(printer, r, ask_flip=False)
    with pymupdf.open(out) as d:  # второй проход (оборот) перезаписал файл: одна сторона
        w, h = d[0].rect.width / 72 * 25.4, d[0].rect.height / 72 * 25.4
    assert abs(w - 340) < 1.5 and abs(h - 205) < 1.5


def test_spread_option_only_for_notebook(app, window):
    window.page_box.setCurrentIndex(window.page_box.findData("A4"))
    assert window.spread_box.isHidden()
    window.page_box.setCurrentIndex(window.page_box.findData("notebook"))
    assert not window.spread_box.isHidden()
    window.spread_box.setChecked(True)
    assert window.options().use_spread
    assert not window.flip_back.isHidden()
    assert not window.nested_box.isHidden() and window.options().nested


def test_draw_dialog_save_and_delete(app, window, tmp_path):
    import shutil

    from konspekt.profile import Profile

    root = tmp_path / "Тест"
    shutil.copytree(window.profile.root, root)
    prof = Profile.load(root)
    dlg = gui.DrawDialog(window, prof, "ж")
    n = len(dlg.strip_buttons())
    dlg.canvas.strokes = [[(10, 12), (14, 16)], [(14, 12), (10, 16)]]
    dlg.save_variant()
    assert dlg.canvas.strokes == []
    buttons = dlg.strip_buttons()
    assert len(buttons) == n + 1
    drawn = buttons[-1]
    assert "удаляет" in drawn.toolTip()
    drawn.click()
    app.processEvents()
    assert len(dlg.strip_buttons()) == n
    assert len(Profile.load(root).variants("ж")) == n
    dlg.close()


def test_light_theme_dialogs_readable(app, window):
    from PySide6.QtGui import QPalette
    from PySide6.QtWidgets import QMessageBox

    gui.apply_light_theme(app)
    box = QMessageBox(QMessageBox.Question, gui.APP_NAME, "Проверка", QMessageBox.Yes | QMessageBox.No, window)
    pal = box.palette()
    assert pal.color(QPalette.Window).lightness() > 200
    assert pal.color(QPalette.WindowText).lightness() < 80


def test_insert_helpers(app, window):
    window.text_edit.setPlainText("1. Первый\nтекст")
    c = window.text_edit.textCursor()
    c.movePosition(c.MoveOperation.End)
    window.text_edit.setTextCursor(c)
    window.insert_question()
    assert window.text_edit.toPlainText().endswith("2. \nтекст")
    window.text_edit.setPlainText("важное слово")
    c = window.text_edit.textCursor()
    c.select(c.SelectionType.WordUnderCursor)
    window.text_edit.setTextCursor(c)
    window.wrap_selection("_", "_")
    assert window.text_edit.toPlainText() == "_важное_ слово"
    window.tired_slider.setValue(5)
    window.fix_slider.setValue(4)
    o = window.options()
    assert o.tiredness == 0.5 and abs(o.corrections - 0.02) < 1e-9


def test_letter_editor_delete_and_size(app, window, tmp_path):
    import shutil

    from konspekt.profile import Profile

    root = tmp_path / "Тест"
    shutil.copytree(window.profile.root, root)
    prof = Profile.load(root)
    dlg = gui.SamplesDialog(window, prof, "о")
    n = len(dlg.buttons_for_current())
    victim = dlg.buttons_for_current()[0].property("sample_id")
    dlg.delete_sample(victim)
    assert len(dlg.buttons_for_current()) == n - 1
    dlg.scale_slider.setValue(120)
    dlg.raise_spin.setValue(-0.4)
    spin = next(w for w in dlg.grid_box.findChildren(gui.QSpinBox) if w.property("scale_for"))
    spin.setValue(90)
    dlg._render_preview()
    assert dlg.preview.pixmap() is not None and not dlg.preview.pixmap().isNull()
    assert dlg.changed() == 3
    # Отмена: профиль на диске и в памяти не меняется
    dlg.reject()
    assert victim in {s.id for s in prof.samples} and not prof.letter_adjust
    assert victim in {s.id for s in Profile.load(root).samples}

    dlg = gui.SamplesDialog(window, prof, "о")
    dlg.delete_sample(victim)
    dlg.scale_slider.setValue(120)
    dlg._save()
    again = Profile.load(root)
    assert victim not in {s.id for s in again.samples}
    assert not (root / next(s for s in window.profile.samples if s.id == victim).file).exists()
    assert again.letter_scale("о") == 1.2


def test_live_edge_slider(app, window):
    assert window.options().live_edge == 1.0  # по умолчанию край живой
    window.edge_slider.setValue(0)
    assert window.options().live_edge == 0.0
    window.flip_back.setChecked(True)
    assert window.options().flip_back


def test_new_text_and_blank_window(app, window, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings

    window.text_edit.setPlainText("старый текст")
    window.new_text()
    assert window.text_edit.toPlainText() == ""
    window.text_edit.undo()
    assert window.text_edit.toPlainText() == "старый текст"

    qs = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    qs.setValue("text", "конспект главного окна")
    second = gui.MainWindow(tmp_path / "profiles", qs, blank=True)
    assert second.text_edit.toPlainText() == ""
    second.text_edit.setPlainText("второй")
    second._save_settings()
    assert qs.value("text") == "конспект главного окна"  # второе окно не затирает текст первого
    second.close()

    calls = []
    monkeypatch.setattr(gui.QProcess, "startDetached", lambda prog, args: calls.append(args) or (True, 1))
    assert window.new_window() and calls[-1][-1] == "--new"


def test_viewer_modes(app):
    from PySide6.QtGui import QColor, QImage

    v = gui.PagesView()
    v.resize(800, 600)
    images = []
    for _ in range(3):
        im = QImage(170, 205, QImage.Format_RGB888)
        im.fill(QColor("white"))
        images.append(im)
    v.set_pages(images)
    assert v.page_count() == 3 and v._hint.isHidden()
    v.set_mode("pair")
    assert [k for k, _ in v.canvas.rects] == [0, 1]
    assert v.pos_label.text() == "1–2 из 3"
    v.step(1)
    assert [k for k, _ in v.canvas.rects] == [2]
    v.set_mode("page")
    v.step(-1)
    assert [k for k, _ in v.canvas.rects] == [1]
    before = v.canvas.rects[0][1].width()
    v.zoom_by(1)
    assert v.canvas.rects[0][1].width() > before
    v.fit()
    assert v.canvas.rects[0][1].width() == before
    v.set_mode("all")
    assert len(v.canvas.rects) == 3
    v.show_hint("пусто")
    assert v.page_count() == 0 and v.canvas.rects == []


def test_print_wizard_steps(app, window, profile, tmp_path):
    from PySide6.QtPrintSupport import QPrinter

    import pymupdf

    text = "Ощущение и восприятие. " * 120
    r = sv.render_text(text, profile, sv.Options(page="notebook", spread=True, real_paper=True), 72, True)
    sheets = r.sheets()
    assert len(sheets) >= 2
    printer = QPrinter(QPrinter.HighResolution)
    printer.setOutputFormat(QPrinter.PdfFormat)
    out = tmp_path / "шаги.pdf"
    printer.setOutputFileName(str(out))
    steps = window.print_steps(printer, r)
    # на каждый листок: вставить и напечатать снаружи, перевернуть и напечатать внутри; в конце — сложить
    sides = sum(1 + (inner is not None) for _, inner in sheets)
    assert len(steps) == sides + 1
    assert [s.scene for s in steps[:2]] == ["insert", "flip"]
    assert steps[-1].scene == "fold" and steps[-1].action is None
    assert all(s.title[0].isupper() for s in steps)
    assert all(s.action() for s in steps if s.action)
    with pymupdf.open(out) as d:
        assert d.page_count == 1  # каждый заход в принтер — отдельное задание
    page = window.print_page
    page.refeed_box.setChecked(False)  # проверяем ручной переворот независимо от принтера Windows
    page.set_plan(steps, True)
    assert window.stack.currentIndex() == 0
    page._advance()
    assert page.index == 1 and page.rows[0][1].text() == "✓"
    page.face_box.setCurrentIndex(1)
    assert "вверх" in page.text.text()
    page.stop()
    assert not page.running and page.next_btn.text() == "Выбрать принтер…"


def test_steps_and_plan(app, window):
    window.text_edit.setPlainText("Ощущение и восприятие.")
    window.go_step(1)
    assert window.stack.currentIndex() == 1 and window.step_buttons[1].isChecked()
    window.refresh_preview()
    wait_idle(app, window)
    window.go_step(2)
    plan = window.print_page
    assert plan.steps and not plan.running
    assert all(s.action is None for s in plan.steps)  # без принтера — только план
    window.real_paper.setChecked(True)
    window.spread_box.setChecked(True)
    window.refresh_preview()
    wait_idle(app, window)
    assert [s.scene for s in plan.steps][-1] == "fold"
    plan.back_btn.click()
    assert window.stack.currentIndex() == 1


def test_print_wizard_single_sheet(app, window, profile, tmp_path):
    from PySide6.QtPrintSupport import QPrinter

    r = sv.render_text("Ощущение.", profile, sv.Options(page="notebook", real_paper=True), 72, True)
    printer = QPrinter(QPrinter.HighResolution)
    printer.setOutputFormat(QPrinter.PdfFormat)
    printer.setOutputFileName(str(tmp_path / "листок.pdf"))
    window.real_paper.setChecked(True)
    steps = window.print_steps(printer, r)
    assert [s.scene for s in steps] == ["insert", "done"]
    assert steps[0].action()


def test_update_check(app, window, monkeypatch):
    rel = gui.updates.Release("0.2.99", "Что нового", "https://example/rel", "", 0)
    monkeypatch.setattr(gui.updates, "fetch_latest", lambda: rel)
    monkeypatch.setattr(gui.updates, "current_version", lambda: "0.2.20")
    shown = []
    monkeypatch.setattr(gui.QMessageBox, "exec", lambda box: shown.append(box.text()) or 0)
    window.check_updates()
    wait_idle(app, window)
    assert shown and "0.2.99" in shown[0] and "0.2.20" in shown[0]

    window.qs.setValue("skip_version", "0.2.99")  # пропущенную версию при запуске не предлагаем
    window.check_updates()
    wait_idle(app, window)
    assert len(shown) == 1


def test_failed_update_is_explained_not_offered_again(app, window, monkeypatch, tmp_path):
    """Обновились до 0.2.40, а после перезапуска снова старая 0.2.38 (запуск
    из архива, другая копия по ярлыку): объясняем, а не предлагаем по кругу."""
    monkeypatch.setattr(gui.updates, "current_version", lambda: "0.2.38")
    monkeypatch.setattr(gui.updates, "app_dir", lambda: tmp_path / "старая")
    monkeypatch.setattr(gui.updates, "in_temp", lambda path=None: False)
    window.qs.setValue("update_pending", "0.2.40")
    window.qs.setValue("update_dir", str(tmp_path / "новая"))
    shown = []
    monkeypatch.setattr(gui.QMessageBox, "exec", lambda box: shown.append(box.text()) or 0)
    window.check_update_result()
    assert len(shown) == 1 and "другая" in shown[0] and "новая" in shown[0]
    assert not window.qs.value("update_pending", "")

    rel = gui.updates.Release("0.2.40", "", "https://example/rel", "", 0)
    monkeypatch.setattr(gui.updates, "fetch_latest", lambda: rel)
    window.check_updates()  # проверка при запуске молчит
    wait_idle(app, window)
    assert len(shown) == 1


def test_successful_update_is_quiet(app, window, monkeypatch):
    monkeypatch.setattr(gui.updates, "current_version", lambda: "0.2.40")
    window.qs.setValue("update_pending", "0.2.40")
    window.qs.setValue("update_dir", str(gui.updates.app_dir()))
    shown = []
    monkeypatch.setattr(gui.QMessageBox, "exec", lambda box: shown.append(box.text()) or 0)
    window.check_update_result()
    assert shown == [] and "0.2.40" in window.statusBar().currentMessage()


def test_update_from_archive_copy_is_refused(app, window, monkeypatch):
    rel = gui.updates.Release("0.2.40", "", "https://example/rel", "https://example/k.zip", 5)
    monkeypatch.setattr(gui.updates, "fetch_latest", lambda: rel)
    monkeypatch.setattr(gui.updates, "current_version", lambda: "0.2.38")
    monkeypatch.setattr(gui.updates, "in_temp", lambda path=None: True)
    monkeypatch.setattr(gui.QMessageBox, "clickedButton", lambda box: box.buttons()[0])
    monkeypatch.setattr(gui.QMessageBox, "exec", lambda box: 0)
    infos, downloads = [], []
    monkeypatch.setattr(gui.QMessageBox, "information", lambda *a: infos.append(a[2]))
    monkeypatch.setattr(window, "_download_update", downloads.append)
    window.check_updates()
    wait_idle(app, window)
    assert downloads == [] and infos and "архив" in infos[0]


def test_update_check_offline_is_silent(app, window, monkeypatch):
    def offline():
        raise OSError("нет сети")
    monkeypatch.setattr(gui.updates, "fetch_latest", offline)
    monkeypatch.setattr(gui.updates, "current_version", lambda: "0.2.20")
    infos = []
    monkeypatch.setattr(gui.QMessageBox, "information", lambda *a: infos.append(a[2]))
    window.check_updates(silent=True)
    wait_idle(app, window)
    assert infos == []
    window.check_updates(silent=False)
    wait_idle(app, window)
    assert infos and "нет связи" in infos[0]


def test_import_preview_unchecks_clipped(app, import_report, tmp_path):
    from dataclasses import replace

    samples = [replace(s) for s in import_report.samples[:6]]
    samples[2].clipped = True
    rep = replace(import_report, samples=samples)
    preview = sv.ImportPreview(tmp_path / "п", "П", [tmp_path / "скан.png"], [], rep)
    dlg = gui.ImportPreviewDialog(None, preview)
    assert dlg.keep == [True, True, False, True, True, True]
    dlg.only_bad.setChecked(True)
    assert sum(t.isVisibleTo(dlg) for t in dlg.tiles) == 1
    dlg.close()


def test_smooth_slider_in_options(window):
    window.smooth_slider.setValue(8)
    assert window.options().smoothness == 0.8
    assert window.options().settings(100).smoothness == 0.8


def test_weight_slider_in_options(window):
    assert window.options().settings(100).weight == 1.0  # посередине — как на скане
    window.weight_slider.setValue(10)
    assert window.options().settings(100).weight == 2.0
    window.weight_slider.setValue(-10)
    assert abs(window.options().weight - 0.62) < 0.01
    window.weight_slider.setValue(0)


def test_black_ink_switch(window):
    assert window.options().settings(100).ink_color is None  # как в образцах
    window.ink_box.setCurrentIndex(window.ink_box.findData("black"))
    assert window.options().settings(100).ink_color == sv.INK_COLORS["black"]


def test_every_slider_has_help(window, monkeypatch):
    shown = []
    monkeypatch.setattr(gui.QMessageBox, "information", lambda parent, title, text: shown.append((title, text)))
    helps = [b for b in window.findChildren(QtWidgets.QToolButton) if b.property("help_for")]
    sliders = window.findChildren(QtWidgets.QSlider)
    assert len(helps) == len(sliders) == 6
    for b in helps:
        b.click()
    assert [t for t, _ in shown] == [b.property("help_for") for b in helps]
    assert all(len(text) > 60 for _, text in shown)


def test_welcome_until_own_profile(app, tmp_path, monkeypatch):
    qs = QtCore.QSettings(str(tmp_path / "s.ini"), QtCore.QSettings.IniFormat)
    w = gui.MainWindow(tmp_path / "profiles", qs)
    assert w.should_welcome()
    dlg = w.show_welcome()
    assert len(dlg.step_buttons) == 2
    saved = []
    monkeypatch.setattr(w, "save_template", lambda key: saved.append(key))
    dlg.step_buttons[0].click()
    assert saved == ["main"]
    dlg.show_box.setChecked(False)
    assert not w.should_welcome()
    dlg.close()
    qs.setValue("show_welcome", True)
    sv.Profile.create(tmp_path / "profiles" / sv.DEMO_NAME, sv.DEMO_NAME)
    assert w.should_welcome()  # пример почерка не считается своим
    sv.Profile.create(tmp_path / "profiles" / "Мой", "Мой")
    assert not w.should_welcome()
    w.close()


def test_view_templates_save_apply_delete(app, window, monkeypatch):
    answers = []
    monkeypatch.setattr(gui.QMessageBox, "question", lambda *a, **k: answers.pop(0))
    window.paper_box.setCurrentIndex(window.paper_box.findData("lines"))
    window.weight_slider.setValue(4)
    window.ink_box.setCurrentIndex(window.ink_box.findData("black"))
    window.size_spin.setValue(3.5)
    assert window.save_view_template("Чёрная линейка")
    assert window.tpl_box.currentText() == "Чёрная линейка" and window.del_tpl.isEnabled()

    window.paper_box.setCurrentIndex(window.paper_box.findData("grid"))
    assert window.tpl_box.currentIndex() == -1  # настройки уже не как в шаблоне
    window.weight_slider.setValue(-6)
    window.page_box.setCurrentIndex(window.page_box.findData("A4"))
    assert window.save_view_template("Клетка A4")

    window.tpl_box.setCurrentIndex(window.tpl_box.findText("Чёрная линейка"))
    window.tpl_box.activated.emit(window.tpl_box.currentIndex())
    o = window.options()
    assert (o.paper, o.page, o.ink, o.size_mm) == ("lines", "notebook", "black", 3.5)
    assert window.weight_slider.value() == 4
    assert window.tpl_box.currentText() == "Чёрная линейка"

    window.size_spin.setValue(4.0)  # перезаписать: «нет» — шаблон прежний, «да» — новый
    answers[:] = [gui.QMessageBox.No]
    assert not window.save_view_template("Чёрная линейка")
    assert window.view_templates()["Чёрная линейка"]["size_mm"] == 3.5
    answers[:] = [gui.QMessageBox.Yes]
    assert window.save_view_template("Чёрная линейка")
    assert window.view_templates()["Чёрная линейка"]["size_mm"] == 4.0

    answers[:] = [gui.QMessageBox.Yes]
    assert window.delete_view_template("Клетка A4")
    assert list(window.view_templates()) == ["Чёрная линейка"]
    assert [window.tpl_box.itemText(i) for i in range(window.tpl_box.count())] == ["Чёрная линейка"]
    assert window.size_spin.value() == 4.0  # удаление шаблона не меняет вид


def test_view_template_remembered(app, profile, tmp_path):
    qs = QtCore.QSettings(str(tmp_path / "s.ini"), QtCore.QSettings.IniFormat)
    w = gui.MainWindow(profile.root.parent, qs)
    w.weight_slider.setValue(5)
    w.save_view_template("Мой вид")
    w.close()
    w2 = gui.MainWindow(profile.root.parent, qs)
    assert w2.tpl_box.currentText() == "Мой вид" and w2.weight_slider.value() == 5
    w2.close()


def test_delete_profile(app, tmp_path, monkeypatch):
    root = tmp_path / "profiles"
    sv.Profile.create(root / sv.DEMO_NAME, sv.DEMO_NAME)
    sv.Profile.create(root / "Мой почерк", "Мой почерк")
    qs = QtCore.QSettings(str(tmp_path / "s.ini"), QtCore.QSettings.IniFormat)
    w = gui.MainWindow(root, qs)
    monkeypatch.setattr(gui, "_move_to_trash", lambda p: False)
    asked = []
    monkeypatch.setattr(w, "confirm_delete_profile", lambda name, path: asked.append(name) or False)
    w.profile_box.setCurrentIndex(w.profile_box.findText("Мой почерк"))
    assert not w.delete_profile()  # отказ: ничего не тронуто
    assert (root / "Мой почерк" / "profile.json").exists()

    monkeypatch.setattr(w, "confirm_delete_profile", lambda name, path: asked.append(name) or True)
    shown = []
    monkeypatch.setattr(gui.QMessageBox, "information", lambda *a: shown.append(a[2]))
    w.profile_box.setCurrentIndex(w.profile_box.findText(sv.DEMO_NAME))
    assert w.delete_profile()
    assert [w.profile_box.itemText(i) for i in range(w.profile_box.count())] == ["Мой почерк"]
    assert w.profile is not None and w.profile.name == "Мой почерк"
    assert asked == ["Мой почерк", sv.DEMO_NAME]
    assert (sv.removed_profiles_dir(root) / sv.DEMO_NAME / "profile.json").exists()
    assert "перенесена" in shown[-1]
    w.close()


def test_delete_own_profile_needs_checkbox(app, tmp_path, monkeypatch):
    root = tmp_path / "profiles"
    sv.Profile.create(root / "Мой почерк", "Мой почерк")
    qs = QtCore.QSettings(str(tmp_path / "s.ini"), QtCore.QSettings.IniFormat)
    w = gui.MainWindow(root, qs)
    seen = {}

    def fake_exec(box):
        delete = next(b for b in box.buttons() if b.text() == "Удалить")
        seen["disabled"] = not delete.isEnabled()
        seen["text"] = box.informativeText()
        box.checkBox().setChecked(True)
        seen["enabled"] = delete.isEnabled()
        delete.click()
        return 0

    monkeypatch.setattr(gui.QMessageBox, "exec", fake_exec)
    assert w.confirm_delete_profile("Мой почерк", root / "Мой почерк")
    assert seen["disabled"] and seen["enabled"]
    assert "единственный" in seen["text"] and "Корзину" in seen["text"]
    w.close()



def test_spread_print_layout_restores_measured_width(app):
    from PySide6.QtGui import QPageLayout
    from PySide6.QtPrintSupport import QPrinter

    printer = QPrinter()
    printer.setOutputFormat(QPrinter.PdfFormat)
    printer.setPageSize(gui.page_size("notebook", True, (165, 203)))
    printer.setPageOrientation(QPageLayout.Portrait)
    opts = sv.Options(page="notebook", spread=True, real_paper=True, notebook_width_mm=160,
                      notebook_height_mm=203)
    paper = gui.spread_print_layout(printer, opts).fullRect()
    assert paper.width() == pytest.approx(320, abs=1)
    assert paper.height() == pytest.approx(203, abs=1)

def test_batch_print_order(window, monkeypatch):
    from types import SimpleNamespace
    from PySide6.QtGui import QImage

    images = [QImage(10, 10, QImage.Format_RGB32) for _ in range(6)]
    rendered = SimpleNamespace(is_spread=True, images=images, labels=[
        f"Листок {i // 2 + 1}, сторона" for i in range(6)
    ], blank=[False, False, False, True, False, False], dpi=72,
        sheets=lambda: [(0, 1), (2, None), (4, 5)])
    jobs = []
    monkeypatch.setattr(window, "_paint_images", lambda p, imgs, dpi: jobs.append(
        [next(i for i, im in enumerate(images) if im is item) for item in imgs]))
    for mode, expected in [(1, [1, 5]), (2, [5, 1])]:
        window.print_page.batch_box.setCurrentIndex(mode)
        steps = window.print_steps(object(), rendered)
        assert [s.scene for s in steps] == ["insert", "flip", "fold"]
        steps[0].action()
        steps[1].action()
        assert jobs[-2:] == [[0, 2, 4], expected]
        assert "Листок 2" in steps[1].text


def test_batch_pdf_passes_and_flip_button(window, tmp_path):
    from PIL import Image
    from PySide6.QtPrintSupport import QPrinter
    import pymupdf

    images = [Image.new("RGB", (80, 80), (30 * i, 0, 0)) for i in range(6)]
    rendered = sv.Rendered(images, set(), 72, (80, 80),
                           [f"Листок {1 + i // 2}, сторона" for i in range(6)],
                           [True, False, False, False, False, False])
    printer = QPrinter()
    printer.setOutputFormat(QPrinter.PdfFormat)
    printer.setFullPage(True)
    page = window.print_page
    page.batch_box.setCurrentIndex(2)
    steps = window.print_steps(printer, rendered)
    assert "Листок 1" in steps[1].text
    for step, expected in zip(steps[:2], ([1, 2, 4], [5, 3])):
        path = tmp_path / f"pass-{expected[0]}.pdf"
        printer.setOutputFileName(str(path))
        assert step.action()
        with pymupdf.open(path) as doc:
            assert len(doc) == len(expected)
            for pdf_page, index in zip(doc, expected):
                pixel = pdf_page.get_pixmap().pixel(10, 10)
                assert abs(pixel[0] - 30 * index) <= 2
    page.set_plan(steps, True)
    page.printed = 1
    page._advance()
    page.back_btn.click()
    assert not page.running


def test_print_interrupted_between_pages(window, tmp_path, monkeypatch):
    from PIL import Image
    from PySide6.QtPrintSupport import QPrinter

    class InterruptedPrinter(QPrinter):
        def newPage(self):
            return False

    printer = InterruptedPrinter()
    printer.setOutputFormat(QPrinter.PdfFormat)
    printer.setOutputFileName(str(tmp_path / "interrupted.pdf"))
    messages = []
    monkeypatch.setattr(gui.QMessageBox, "warning", lambda *args: messages.append(args[-1]))
    sheet = Image.new("RGB", (80, 80), "white")
    assert not window._paint_images(printer, [sheet, sheet], 72)
    assert messages and "прервал" in messages[0]


def test_canon_refeed_default_and_override(window):
    device = "Canon MF3010"
    window._load_refeed(device)
    assert window.print_page.refeed_box.isChecked()
    window.print_page.refeed_box.click()
    window._load_refeed("Other printer")
    assert not window.print_page.refeed_box.isChecked()
    window._load_refeed(device)
    assert not window.print_page.refeed_box.isChecked()
    window.print_page.refeed_box.click()
    window._load_refeed(device)
    assert window.print_page.refeed_box.isChecked()


def test_streamed_print_batches(window, app, profile, tmp_path, monkeypatch):
    import pymupdf
    from PySide6.QtPrintSupport import QPrinter

    monkeypatch.setattr(sv, "PRINT_DPI", 72)
    opts = sv.Options(page="notebook", spread=True, real_paper=True, flip_back=True,
                      offset_y_mm=2, nested=True)
    text = "Ощущение и восприятие. " * 150
    expected = sv.render_text(text, profile, opts, 72, True)
    plan = sv.prepare_print(text, profile, opts)
    assert plan.labels == expected.labels and len(plan.sheets()) > 1
    assert sum(side.ready is not None for side in plan.images) == 1
    for side, original in zip(plan.images, expected.images):
        with side.take() as rendered:
            assert rendered.tobytes() == original.tobytes()

    printer = QPrinter()
    printer.setOutputFormat(QPrinter.PdfFormat)
    page = window.print_page
    page.batch_box.setCurrentIndex(2)
    page.set_plan(window.print_steps(printer, plan), True)
    for i in range(2):
        out = tmp_path / f"pass{i}.pdf"
        printer.setOutputFileName(str(out))
        page.next_btn.click()
        timer = QtCore.QElapsedTimer()
        timer.start()
        while page.index == i:
            app.processEvents(QtCore.QEventLoop.AllEvents, 50)
            assert timer.elapsed() < 30000
        with pymupdf.open(out) as pdf:
            assert len(pdf) == sum(not value for value in plan.blank[i::2])
    assert page.printed == 2
    page.stop()
