

def test_the_kwin_helper_looks_for_the_lesson_window_s_own_title(qapp):
    from dateacher.desktop import kwin
    from dateacher.gui.lesson_window import LessonWindow
    w = LessonWindow()
    assert w.windowTitle() == kwin.LESSON_TITLE
    assert f'const TITLE = "{w.windowTitle()}";' in kwin.script_text("bottom-right")
