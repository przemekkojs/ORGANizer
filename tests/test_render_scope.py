from organizer.ui.render_scope import PANEL_TAB_KEYS, DirtyTracker, Panel


def test_mark_then_take_returns_only_panels_of_that_tab():
    tracker = DirtyTracker()
    tracker.mark(Panel.KEYBOARDS, Panel.VOICES)
    assert tracker.take_for_tab(PANEL_TAB_KEYS[Panel.KEYBOARDS]) == {Panel.KEYBOARDS}


def test_take_clears_dirty():
    tracker = DirtyTracker()
    tracker.mark(Panel.GENERALS)
    tracker.take_for_tab(PANEL_TAB_KEYS[Panel.GENERALS])
    assert not tracker.is_dirty(Panel.GENERALS)
    assert tracker.take_for_tab(PANEL_TAB_KEYS[Panel.GENERALS]) == set()


def test_mark_all_marks_every_panel():
    tracker = DirtyTracker()
    tracker.mark_all()
    assert all(tracker.is_dirty(panel) for panel in Panel)


def test_hidden_tab_panel_stays_dirty_until_its_tab_is_taken():
    tracker = DirtyTracker()
    tracker.mark(Panel.VOICES, Panel.COMBINATIONS)
    tracker.take_for_tab(PANEL_TAB_KEYS[Panel.COMBINATIONS])
    assert tracker.is_dirty(Panel.VOICES)
    assert tracker.take_for_tab(PANEL_TAB_KEYS[Panel.VOICES]) == {Panel.VOICES}


def test_crescendo_is_its_own_tab_panel():
    tracker = DirtyTracker()
    tracker.mark(Panel.CONTROLLERS, Panel.CRESCENDO)
    assert tracker.take_for_tab("Crescendo") == {Panel.CRESCENDO}
    assert tracker.take_for_tab("Swells") == {Panel.CONTROLLERS}


def test_take_on_clean_tab_returns_empty():
    tracker = DirtyTracker()
    assert tracker.take_for_tab("Keyboards") == set()
    assert tracker.take_for_tab("NoSuchTab") == set()
