"""Offscreen Qt integration checks for selection, markers and cancellation."""

import os
from datetime import date
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication

from reef_tag.db import connect
from reef_tag.repositories import Repository
from reef_tag.ui.main_window import MainWindow
from reef_tag.ui.species_dialog import SpeciesDialog


@pytest.fixture(scope="session")
def application():
    """Keep a Qt application alive for all widget tests."""
    return QApplication.instance() or QApplication([])


def test_workspace(application: QApplication, tmp_path: Path) -> None:
    """Load persisted markers, hit-test in source pixels and keep dates at folder level."""
    image = QImage(400, 200, QImage.Format.Format_RGB32)
    image.fill(QColor("teal"))
    first, second = tmp_path / "a.PNG", tmp_path / "b.jpg"
    image.save(str(first))
    image.save(str(second))
    connection = connect(tmp_path / "db.sqlite3")
    repository = Repository(connection)
    repository.create(first, date(2026, 10, 13), 200, 100, "A", "Alpha")
    window = MainWindow(repository)
    window.show()
    window.open_folder(tmp_path)
    window.files.selectRow(0)
    application.processEvents()
    assert window.current.rowCount() == 1
    assert window.catalogue.rowCount() == 1
    assert window.folder_default_date == date(2026, 10, 13)
    mapping = window.preview.geometry_map()
    x, y = mapping.to_preview(200, 100)
    window.preview.marker_clicked.disconnect(window.edit_identification)
    marker_spy = QSignalSpy(window.preview.marker_clicked)
    click_spy = QSignalSpy(window.preview.clicked)
    window.preview.clicked.disconnect(window.create_identification)
    QTest.mouseClick(
        window.preview, Qt.MouseButton.LeftButton, pos=QPoint(int(x + 8), int(y))
    )
    assert marker_spy.count() == 1
    assert click_spy.count() == 0
    QTest.mouseClick(window.preview, Qt.MouseButton.LeftButton, pos=QPoint(1, 1))
    assert click_spy.count() == 0
    window.files.selectRow(1)
    repository.save_folder_date(tmp_path, date(2026, 10, 15))
    window.open_folder(tmp_path)
    window.files.selectRow(0)
    window.files.selectRow(1)
    assert window.folder_default_date == date(2026, 10, 15)
    assert repository.image_date(second) is None
    dialog = SpeciesDialog(repository.species(), None, window)
    dialog.common.setText("Unsaved")
    dialog.scientific.setText("Unsaved species")
    dialog.reject()
    assert len(repository.species()) == 1
    window.refresh_folder()
    assert window.current_path == second
    window.grab().save("/tmp/reeftag-workspace.png")
    window.close()
    connection.close()


def test_dialog_workflow(
    application: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise dialog acceptance, local reassignment, cancellation and deletion."""
    image = QImage(400, 200, QImage.Format.Format_RGB32)
    image.fill(QColor("teal"))
    path = tmp_path / "frame.png"
    image.save(str(path))
    original_bytes = path.read_bytes()
    connection = connect(tmp_path / "db.sqlite3")
    repository = Repository(connection)
    window = MainWindow(repository)
    window.open_folder(tmp_path)
    window.files.selectRow(0)

    def accept_new(dialog: SpeciesDialog) -> int:
        """Supply a valid species pair as if entered and accepted by the user."""
        dialog.common.setText("Surgeonfish")
        dialog.scientific.setText("Acanthurus leucosternon")
        return dialog.DialogCode.Accepted

    assert window.files.item(0, 0).icon().isNull()
    monkeypatch.setattr(SpeciesDialog, "exec", accept_new)
    window.create_identification(200, 100)
    window.create_identification(210, 100)
    assert window.current.rowCount() == 2
    assert len(window.preview.annotations) == 2
    assert window.catalogue.rowCount() == 1
    assert not window.files.item(0, 0).icon().isNull()
    assert window.files.item(0, 0).toolTip() == "2 saved fish identifications"
    first = window.annotations[0]

    def accept_edit(dialog: SpeciesDialog) -> int:
        """Assign another species without changing the shared original entry."""
        dialog.common.setText("Butterflyfish")
        dialog.scientific.setText("Chaetodon auriga")
        return dialog.DialogCode.Accepted

    monkeypatch.setattr(SpeciesDialog, "exec", accept_edit)
    window.edit_identification(first.id)
    assert window.annotations[0].species.common_name == "Butterflyfish"
    assert window.annotations[1].species.common_name == "Surgeonfish"
    assert (window.annotations[0].id, window.annotations[0].x) == (first.id, first.x)
    monkeypatch.setattr(
        SpeciesDialog, "exec", lambda dialog: dialog.DialogCode.Rejected
    )
    window.create_identification(300, 100)
    assert len(repository.identifications(path)) == 2

    def accept_delete(dialog: SpeciesDialog) -> int:
        """Return a deletion already confirmed within the dialog."""
        dialog.deleted = True
        return dialog.DialogCode.Accepted

    monkeypatch.setattr(SpeciesDialog, "exec", accept_delete)
    window.edit_identification(first.id)
    assert [a.number for a in window.annotations] == [2]
    assert window.current.rowCount() == 1
    assert not window.files.item(0, 0).icon().isNull()
    assert window.files.item(0, 0).toolTip() == "1 saved fish identification"
    assert len(repository.species()) == 2
    assert path.read_bytes() == original_bytes
    window.show()
    application.processEvents()
    window.grab().save("/tmp/reeftag-annotated.png")
    window.edit_identification(window.annotations[0].id)
    assert window.files.item(0, 0).icon().isNull()
    window.refresh_folder()
    assert window.files.item(0, 0).icon().isNull()
    window.close()
    connection.close()


def test_invalid_image_is_recoverable(
    application: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unreadable images disable annotations, report the failure and write no rows."""
    (tmp_path / "broken.PNG").write_text("not an image")
    connection = connect(tmp_path / "db.sqlite3")
    repository = Repository(connection)
    window = MainWindow(repository)
    failures = []
    monkeypatch.setattr(window, "report_error", failures.append)
    window.open_folder(tmp_path)
    window.files.selectRow(0)
    assert failures and "Cannot load broken.PNG" in failures[0]
    assert window.current_path is None
    assert not hasattr(window, "footage_date")
    assert window.preview.pixmap.isNull()
    assert repository.species() == []
    assert connection.execute("SELECT COUNT(*) FROM IMAGE").fetchone()[0] == 0
    window.close()
    connection.close()


def test_preview_brightness(application: QApplication, tmp_path: Path) -> None:
    """Adjust rendered pixels while preserving source files, geometry, markers and data."""
    image = QImage(400, 200, QImage.Format.Format_RGB32)
    image.fill(QColor(40, 80, 120))
    path = tmp_path / "frame.png"
    image.save(str(path))
    original_bytes = path.read_bytes()
    connection = connect(tmp_path / "db.sqlite3")
    repository = Repository(connection)
    repository.create(path, date(2026, 10, 13), 200, 100, "A", "Alpha")
    original_annotations = repository.identifications(path)
    window = MainWindow(repository)
    assert not window.brightness_controls.isEnabled()
    assert window.brightness_slider.value() == 0
    window.open_folder(tmp_path)
    window.files.selectRow(0)
    window.show()
    application.processEvents()
    assert window.brightness_controls.isEnabled()
    mapping = window.preview.geometry_map()
    sample_x, sample_y = (int(value) for value in mapping.to_preview(50, 50))
    marker_x, marker_y = (int(value) for value in mapping.to_preview(200, 100))

    def rendered() -> QImage:
        """Capture logical preview pixels at the current display setting."""
        return window.preview.grab().toImage()

    neutral = rendered()
    window.brightness_slider.setValue(50)
    brighter = rendered()
    assert (
        brighter.pixelColor(sample_x, sample_y).red()
        > neutral.pixelColor(sample_x, sample_y).red()
    )
    assert window.brightness_value.text() == "+50"
    window.brightness_slider.setValue(-50)
    darker = rendered()
    assert (
        darker.pixelColor(sample_x, sample_y).red()
        < neutral.pixelColor(sample_x, sample_y).red()
    )
    for adjusted in (brighter, darker):
        assert adjusted.pixelColor(1, 1) == neutral.pixelColor(1, 1)
        assert adjusted.pixelColor(marker_x, marker_y) == neutral.pixelColor(
            marker_x, marker_y
        )
    assert window.preview.geometry_map() == mapping
    window.preview.marker_clicked.disconnect(window.edit_identification)
    marker_spy = QSignalSpy(window.preview.marker_clicked)
    QTest.mouseClick(
        window.preview, Qt.MouseButton.LeftButton, pos=QPoint(marker_x, marker_y)
    )
    assert marker_spy.count() == 1
    window.refresh_folder()
    assert window.brightness_slider.value() == -50
    assert window.preview.brightness == -50
    window.brightness_reset.click()
    assert window.brightness_slider.value() == 0
    assert window.brightness_value.text() == "0"
    assert rendered() == neutral
    assert window.preview.pixmap.toImage() == image
    assert path.read_bytes() == original_bytes
    assert repository.identifications(path) == original_annotations
    window.clear_image()
    assert not window.brightness_controls.isEnabled()
    window.close()
    connection.close()


def test_marker_click_preserves_large_integer_id(application: QApplication) -> None:
    """Keep SQLite's 64-bit integer IDs intact when emitting a marker click."""
    from PySide6.QtGui import QPixmap

    from reef_tag.models import Identification, Species
    from reef_tag.ui.image_view import ImageView

    view = ImageView()
    image = QPixmap(400, 200)
    image.fill(QColor("teal"))
    identification_id = 2**40
    view.set_image(
        image,
        [Identification(identification_id, 1, 200, 100, Species(1, "A", "Alpha"))],
    )
    view.show()
    application.processEvents()
    x, y = view.geometry_map().to_preview(200, 100)
    spy = QSignalSpy(view.marker_clicked)
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=QPoint(int(x), int(y)))
    assert spy.count() == 1
    assert spy.at(0)[0] == identification_id
    view.close()


def test_zoom_right_drag_and_reset(application: QApplication, tmp_path: Path) -> None:
    """Zoom and pan without writes, preserve source coordinates, and reset both controls."""
    image = QImage(400, 200, QImage.Format.Format_RGB32)
    image.fill(QColor("teal"))
    path = tmp_path / "frame.png"
    image.save(str(path))
    original_bytes = path.read_bytes()
    connection = connect(tmp_path / "db.sqlite3")
    repository = Repository(connection)
    repository.create(path, date(2026, 10, 13), 200, 100, "A", "Alpha")
    window = MainWindow(repository)
    window.open_folder(tmp_path)
    window.files.selectRow(0)
    window.show()
    application.processEvents()
    view = window.preview
    window.zoom_slider.setValue(300)
    assert view.zoom == 3
    assert window.zoom_value.text() == "300%"
    window.zoom_slider.setValue(0)
    assert view.zoom == 1  # The slider never permits zooming below the fitted view.
    window.zoom_slider.setValue(300)
    view.clicked.disconnect(window.create_identification)
    view.marker_clicked.disconnect(window.edit_identification)
    click_spy, marker_spy = QSignalSpy(view.clicked), QSignalSpy(view.marker_clicked)
    centre = QPoint(view.width() // 2, view.height() // 2)
    QTest.mousePress(view, Qt.MouseButton.RightButton, pos=centre)
    QTest.mouseMove(view, centre + QPoint(50, 30))
    QTest.mouseRelease(view, Qt.MouseButton.RightButton, pos=centre + QPoint(50, 30))
    assert view.geometry_map().bounded_pan == (50, 30)
    assert click_spy.count() == marker_spy.count() == 0
    mapping = view.geometry_map()
    x, y = mapping.to_preview(200, 100)
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=QPoint(int(x), int(y)))
    assert marker_spy.count() == 1
    click_point = centre - QPoint(100, 50)
    expected_source = mapping.to_source(click_point.x(), click_point.y())
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=click_point)
    assert click_spy.count() == 1
    assert tuple(click_spy.at(0)) == expected_source
    QTest.mousePress(view, Qt.MouseButton.RightButton, pos=centre)
    QTest.mouseMove(view, centre + QPoint(10000, 10000))
    QTest.mouseRelease(
        view, Qt.MouseButton.RightButton, pos=centre + QPoint(10000, 10000)
    )
    assert view.geometry_map().offset == (0, 0)
    window.resize(1400, 900)
    application.processEvents()
    mapping = view.geometry_map()
    left, top = mapping.offset
    assert left <= 0 and left + image.width() * mapping.scale >= mapping.viewport_width
    assert top <= 0 and top + image.height() * mapping.scale >= mapping.viewport_height
    window.brightness_slider.setValue(40)
    window.brightness_reset.click()
    assert view.zoom == 1
    assert view.brightness == 0
    assert view.geometry_map().bounded_pan == (0, 0)
    assert window.zoom_slider.value() == 100
    assert path.read_bytes() == original_bytes
    assert len(repository.identifications(path)) == 1
    window.grab().save("/tmp/reeftag-zoom-controls.png")
    window.close()
    connection.close()


def test_last_folder_restored_on_restart(
    application: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Remember an accepted folder, leave cancellation unchanged and ignore a removed folder."""
    from PySide6.QtWidgets import QFileDialog

    from reef_tag.preferences import Preferences

    folder = tmp_path / "stills"
    folder.mkdir()
    (folder / "frame.png").touch()
    (folder / "ignore.txt").touch()
    preferences_path = tmp_path / "settings" / "preferences.ini"
    connection = connect(tmp_path / "db.sqlite3")
    repository = Repository(connection)
    window = MainWindow(repository, Preferences(preferences_path))
    assert window.folder is None
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(folder))
    window.choose_folder()
    assert window.folder == folder
    assert window.paths == [folder / "frame.png"]
    saved_bytes = preferences_path.read_bytes()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: "")
    window.choose_folder()
    assert preferences_path.read_bytes() == saved_bytes
    window.close()
    restarted = MainWindow(repository, Preferences(preferences_path))
    assert restarted.folder == folder
    assert restarted.folder_text.text() == str(folder)
    assert restarted.refresh.isEnabled()
    assert restarted.paths == [folder / "frame.png"]
    assert restarted.current_path is None
    restarted.close()
    for path in folder.iterdir():
        path.unlink()
    folder.rmdir()
    missing = MainWindow(repository, Preferences(preferences_path))
    assert missing.folder is None
    assert missing.paths == []
    missing.close()
    connection.close()


def test_last_image_restored_on_restart(
    application: QApplication, tmp_path: Path
) -> None:
    """Restore the selected row, photograph, date and annotations; tolerate its later removal."""
    from reef_tag.preferences import Preferences

    folder = tmp_path / "stills"
    folder.mkdir()
    image = QImage(400, 200, QImage.Format.Format_RGB32)
    image.fill(QColor("teal"))
    for filename in ("a.png", "b.png"):
        image.save(str(folder / filename))
    path = folder / "b.png"
    settings_path = tmp_path / "settings/preferences.ini"
    connection = connect(tmp_path / "db.sqlite3")
    repository = Repository(connection)
    repository.create(path, date(2026, 10, 13), 10, 20, "A", "Alpha")
    window = MainWindow(repository, Preferences(settings_path))
    window.open_folder(folder)
    window.files.selectRow(1)
    assert window.current_path == path
    window.close()
    restarted = MainWindow(repository, Preferences(settings_path))
    assert restarted.current_path == path
    assert restarted.files.currentRow() == 1
    assert restarted.files.item(0, 0).icon().isNull()
    assert not restarted.files.item(1, 0).icon().isNull()
    assert not restarted.preview.pixmap.isNull()
    assert restarted.current.rowCount() == 1
    assert restarted.folder_default_date == date(2026, 10, 13)
    restarted.close()
    path.unlink()
    missing = MainWindow(repository, Preferences(settings_path))
    assert missing.folder == folder
    assert missing.current_path is None
    assert missing.paths == [folder / "a.png"]
    missing.close()
    connection.close()


def test_preview_settings_restore_and_reset_for_new_image(
    application: QApplication, tmp_path: Path
) -> None:
    """Restore controls for the last image only, and save neutral controls on image switches."""
    from reef_tag.preferences import Preferences, PreviewSettings

    folder = tmp_path / "stills"
    folder.mkdir()
    image = QImage(400, 200, QImage.Format.Format_RGB32)
    image.fill(QColor("teal"))
    for name in ("a.png", "b.png"):
        image.save(str(folder / name))
    preferences_path = tmp_path / "preferences.ini"
    connection = connect(tmp_path / "db.sqlite3")
    repository = Repository(connection)
    window = MainWindow(repository, Preferences(preferences_path))
    window.open_folder(folder)
    window.files.selectRow(0)
    window.brightness_slider.setValue(35)
    window.zoom_slider.setValue(250)
    window.close()
    restored = MainWindow(repository, Preferences(preferences_path))
    assert restored.current_path == folder / "a.png"
    assert restored.preview.brightness == 35
    assert restored.preview.zoom == 2.5
    assert restored.brightness_slider.value() == 35
    assert restored.zoom_slider.value() == 250
    restored.files.selectRow(1)
    assert restored.preview.brightness == 0
    assert restored.preview.zoom == 1
    assert restored.preferences.preview_settings() == PreviewSettings()
    restored.files.selectRow(0)
    assert restored.preview.brightness == 0
    assert restored.preview.zoom == 1
    restored.brightness_slider.setValue(-20)
    restored.zoom_slider.setValue(200)
    restored.brightness_reset.click()
    assert restored.preferences.preview_settings() == PreviewSettings()
    restored.close()
    (folder / "a.png").unlink()
    missing = MainWindow(repository, Preferences(preferences_path))
    assert missing.current_path is None
    assert missing.preview.brightness == 0
    assert missing.preview.zoom == 1
    missing.close()
    connection.close()


def test_further_examination_toggle(application: QApplication, tmp_path: Path) -> None:
    """Click flags independently of identifications and retain unflagged empty records."""
    image = QImage(400, 200, QImage.Format.Format_RGB32)
    image.fill(QColor("teal"))
    path = tmp_path / "frame.png"
    image.save(str(path))
    database = tmp_path / "db.sqlite3"
    connection = connect(database)
    repository = Repository(connection)
    window = MainWindow(repository)
    window.open_folder(tmp_path)
    window.show()
    application.processEvents()

    def click_flag() -> None:
        """Click the second narrow column as a user would."""
        QTest.mouseClick(
            window.files.viewport(),
            Qt.MouseButton.LeftButton,
            pos=window.files.visualItemRect(window.files.item(0, 1)).center(),
        )

    window.files.selectRow(0)
    selected_date = repository.folder_date(tmp_path)
    click_flag()
    assert not window.files.item(0, 1).icon().isNull()
    assert window.files.item(0, 0).icon().isNull()
    assert repository.identifications(path) == []
    assert repository.image_date(path) == selected_date
    window.refresh_folder()
    assert not window.files.item(0, 1).icon().isNull()
    repository.create(path, date.today(), 1, 2, "A", "Alpha")
    window.refresh_folder()
    assert not window.files.item(0, 0).icon().isNull()
    assert not window.files.item(0, 1).icon().isNull()
    repository.delete(repository.identifications(path)[0].id)
    click_flag()
    assert window.files.item(0, 1).icon().isNull()
    assert repository.image_date(path) == selected_date
    window.close()
    connection.close()
    connection = connect(database)
    assert Repository(connection).further_examination_images() == set()
    assert Repository(connection).image_date(path) == selected_date
    connection.close()


def test_unknown_marker_workflow(
    application: QApplication, tmp_path: Path, monkeypatch
) -> None:
    """Create, reload, click and resolve an unknown through the dialog workflow."""
    image = QImage(400, 200, QImage.Format.Format_RGB32)
    image.fill(QColor("teal"))
    path = tmp_path / "unknown.png"
    image.save(str(path))
    connection = connect(tmp_path / "db.sqlite3")
    repository = Repository(connection)
    window = MainWindow(repository)
    window.open_folder(tmp_path)
    window.files.selectRow(0)
    monkeypatch.setattr(
        SpeciesDialog, "exec", lambda self: self.mark_unknown() or self.result()
    )
    window.create_identification(200, 100)
    assert len(window.preview.pending) == 1
    assert window.annotations == []
    window.toggle_further_examination(0, 1)
    assert repository.further_examination_images() == {str(path.resolve())}
    window.refresh_folder()
    assert len(window.preview.pending) == 1
    window.show()
    application.processEvents()
    window.preview.pending_clicked.disconnect(window.edit_pending)
    spy = QSignalSpy(window.preview.pending_clicked)
    x, y = window.preview.geometry_map().to_preview(200, 100)
    QTest.mouseClick(
        window.preview, Qt.MouseButton.LeftButton, pos=QPoint(int(x), int(y))
    )
    assert spy.count() == 1

    def identify(dialog):
        """Select a species for the pending marker."""
        dialog.common.setText("Fish")
        dialog.scientific.setText("Fish species")
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(SpeciesDialog, "exec", identify)
    window.edit_pending(window.pending[0].id)
    assert window.preview.pending == []
    assert window.annotations[0].number == 1
    window.toggle_further_examination(0, 1)
    assert repository.further_examination_images() == set()
    window.close()
    connection.close()


def test_species_filters(
    application: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Toggle combined filters, browse, refresh, and restart without retaining filters."""
    image = QImage(40, 20, QImage.Format.Format_RGB32)
    image.fill(QColor("teal"))
    for name in ("a.png", "b.png", "c.png", "unknown.png"):
        image.save(str(tmp_path / name))
    connection = connect(tmp_path / "db.sqlite3")
    repository = Repository(connection)
    for name, common, scientific in (
        ("a.png", "A", "Alpha"),
        ("b.png", "A", "Alpha"),
        ("c.png", "B", "Beta"),
    ):
        repository.create(tmp_path / name, date.today(), 1, 2, common, scientific)
    repository.create_pending(tmp_path / "unknown.png", date.today(), 1, 2)
    window = MainWindow(repository)
    window.open_folder(tmp_path)
    window.show()
    window.tabs.setCurrentIndex(1)
    application.processEvents()
    inactive = window.catalogue.item(0, 2).icon().pixmap(20, 20).toImage()
    QTest.mouseClick(
        window.catalogue.viewport(),
        Qt.MouseButton.LeftButton,
        pos=window.catalogue.visualItemRect(window.catalogue.item(0, 2)).center(),
    )
    assert window.filtered_species == {repository.species()[0].id}
    assert window.catalogue.item(0, 2).icon().pixmap(20, 20).toImage() != inactive
    assert [window.files.isRowHidden(row) for row in range(4)] == [
        False,
        False,
        True,
        True,
    ]
    window.files.selectRow(0)
    window.files.selectRow(1)
    assert window.current_path == tmp_path / "b.png"
    window.refresh_folder()
    assert window.current_path == tmp_path / "b.png"
    assert window.files.isRowHidden(2)
    window.toggle_species_filter(1, 2)
    assert not window.files.isRowHidden(2)
    window.toggle_species_filter(0, 2)
    assert window.current_path is None
    assert [window.files.isRowHidden(row) for row in range(4)] == [
        True,
        True,
        False,
        True,
    ]
    window.toggle_species_filter(1, 2)
    assert not any(window.files.isRowHidden(row) for row in range(4))
    window.toggle_species_filter(0, 2)
    window.files.selectRow(0)
    observation = repository.identifications(tmp_path / "a.png")[0]

    def delete_identification(dialog: SpeciesDialog) -> int:
        """Accept a deletion of the selected image's last matching observation."""
        dialog.deleted = True
        return dialog.DialogCode.Accepted

    monkeypatch.setattr(SpeciesDialog, "exec", delete_identification)
    window.edit_identification(observation.id)
    assert window.current_path is None
    assert window.files.isRowHidden(0)
    repository.delete(repository.identifications(tmp_path / "b.png")[0].id)
    window.refresh_folder()
    assert all(window.files.isRowHidden(row) for row in range(4))
    assert window.filtered_species == {repository.species()[0].id}
    window.close()
    restarted = MainWindow(repository)
    assert restarted.filtered_species == set()
    assert not any(restarted.files.isRowHidden(row) for row in range(4))
    restarted.close()
    connection.close()


def test_preview_scrollbars(application: QApplication) -> None:
    """Scroll both axes, synchronize drag, and restore full tracks at fit zoom."""
    from PySide6.QtGui import QPixmap

    from reef_tag.ui.image_view import ImageView

    view = ImageView()
    view.resize(600, 400)
    view.show()
    view.set_image(QPixmap(800, 600), [])
    application.processEvents()
    horizontal, vertical = view.horizontal_scrollbar, view.vertical_scrollbar
    assert horizontal.isVisible() and vertical.isVisible()
    assert horizontal.maximum() == vertical.maximum() == 0
    view.set_zoom(300)
    assert horizontal.maximum() > 0 and vertical.maximum() > 0
    horizontal.setValue(horizontal.maximum())
    vertical.setValue(vertical.maximum())
    mapping = view.geometry_map()
    left, top = mapping.offset
    assert abs(left + 800 * mapping.scale - mapping.viewport_width) <= 1
    assert abs(top + 600 * mapping.scale - mapping.viewport_height) <= 1
    horizontal.setValue(0)
    vertical.setValue(0)
    assert view.geometry_map().offset == (0, 0)
    centre = QPoint(250, 180)
    QTest.mousePress(view, Qt.MouseButton.RightButton, pos=centre)
    QTest.mouseMove(view, centre - QPoint(60, 40))
    QTest.mouseRelease(view, Qt.MouseButton.RightButton, pos=centre - QPoint(60, 40))
    assert horizontal.value() == 60
    assert vertical.value() == 40
    view.resize(700, 450)
    application.processEvents()
    assert horizontal.pageStep() == view.geometry_map().viewport_width
    assert vertical.pageStep() == view.geometry_map().viewport_height
    view.set_zoom(100)
    assert horizontal.maximum() == vertical.maximum() == 0
    assert view.geometry_map().bounded_pan == (0, 0)
    view.set_zoom(300)
    view.set_image(QPixmap(), [])
    assert horizontal.maximum() == vertical.maximum() == 0
    view.close()


def test_folder_default_dates(
    application: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Use one folder date for all images and edit it solely through folder management."""
    from PySide6.QtCore import QDate

    from reef_tag.preferences import Preferences
    from reef_tag.ui import folder_mapping_dialog as management

    connection = connect(tmp_path / "dates.sqlite3")
    repository = Repository(connection)
    preferences = Preferences(tmp_path / "preferences.ini")
    folder = tmp_path / "stills"
    folder.mkdir()
    image = QImage(20, 20, QImage.Format.Format_RGB32)
    image.fill(QColor("teal"))
    for name in ("a.png", "b.png"):
        image.save(str(folder / name))
    window = MainWindow(repository, preferences)
    assert not hasattr(window, "footage_date")
    assert not hasattr(window, "change_date")
    assert window.manage_folders_action.isEnabled()
    first, second = date(2026, 10, 13), date(2026, 10, 15)
    prompts = []

    def choose_default(self, selected_folder, initial):
        """Record the date prompt for a previously unseen folder."""
        prompts.append(selected_folder)
        return first

    monkeypatch.setattr(MainWindow, "prompt_default_date", choose_default)
    window.open_folder(folder)
    assert prompts == [folder]
    assert repository.folder_date(folder) == first
    window.files.selectRow(0)
    assert repository.image_paths() == {}
    repository.create_pending(folder / "a.png", first, 1, 2)
    repository.create(folder / "b.png", first, 1, 2, "Fish", "Fish species")

    def save_default(editor):
        """Save the selected date through the real folder editor."""
        editor.default_date.setDate(QDate(second.year, second.month, second.day))
        editor.accept()
        return editor.result()

    monkeypatch.setattr(management.FolderEditorDialog, "exec", save_default)
    monkeypatch.setattr(
        management.FolderManagementDialog, "exec", lambda dialog: dialog.edit_cell(0, 3)
    )
    window.manage_folders()
    assert window.folder_default_date == second
    for name in ("a.png", "b.png"):
        assert repository.image_date(folder / name) == second
    assert len(repository.pending_identifications(folder / "a.png")) == 1
    assert len(repository.identifications(folder / "b.png")) == 1
    window.files.selectRow(1)
    window.clear_image()
    monkeypatch.setattr(
        MainWindow, "prompt_default_date", lambda *args: pytest.fail("Repeat prompt")
    )
    window.open_folder(folder)
    window.close()
    restarted = MainWindow(repository, preferences)
    restarted.open_folder(folder)
    restarted.files.selectRow(0)
    assert restarted.folder_default_date == second
    monkeypatch.setattr(MainWindow, "prompt_default_date", lambda *args: None)
    other = tmp_path / "other"
    other.mkdir()
    restarted.open_folder(other)
    assert restarted.folder == folder
    assert repository.folder_date(other) is None
    restarted.close()
    connection.close()


def test_folder_date_write_failure_preserves_saved_value(
    application: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep a failed folder edit open and retain the original date for every image."""
    from PySide6.QtCore import QDate
    from PySide6.QtWidgets import QDialog, QMessageBox

    from reef_tag.ui.folder_editor_dialog import FolderEditorDialog

    connection = connect(tmp_path / "dates.sqlite3")
    repository = Repository(connection)
    saved_date = date(2026, 10, 13)
    path = tmp_path / "frame.png"
    repository.create_pending(path, saved_date, 1, 2)
    editor = FolderEditorDialog(repository, repository.folders()[0])
    failures = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: failures.append(args[2]))
    connection.execute(
        "CREATE TRIGGER reject_date BEFORE UPDATE OF Date ON FOLDER "
        "BEGIN SELECT RAISE(ABORT, 'date rejected'); END"
    )
    editor.default_date.setDate(QDate(2026, 10, 14))
    editor.accept()
    assert failures and "date rejected" in failures[0]
    assert editor.result() != QDialog.DialogCode.Accepted
    assert repository.folder_date(tmp_path) == saved_date
    assert repository.image_date(path) == saved_date
    editor.reject()
    connection.close()


def test_csv_menu_workflow(
    application: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Gate export by folder, honour save cancellation and refresh imported markers."""
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    from reef_tag.data_transfer import export_csv, folder_records

    connection = connect(tmp_path / "transfer.sqlite3")
    repository = Repository(connection)
    image_path = tmp_path / "fish.png"
    image = QImage(40, 20, QImage.Format.Format_RGB32)
    image.fill(QColor("teal"))
    image.save(str(image_path))
    window = MainWindow(repository)
    assert window.import_action.isEnabled()
    assert not window.export_action.isEnabled()
    assert [action.text() for action in window.menuBar().actions()] == [
        "File",
        "Edit",
        "Tools",
    ]
    window.open_folder(tmp_path)
    assert window.export_action.isEnabled()
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args))
    window.export_data()
    assert len(warnings) == 1
    repository.create_pending(image_path, date(2026, 10, 13), 10, 12)
    source = tmp_path / "source.csv"
    export_csv(source, folder_records(repository, tmp_path))
    destination = tmp_path / "destination.csv"
    destination.write_text("keep me", encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: ("", ""))
    messages = []
    monkeypatch.setattr(QMessageBox, "information", lambda *args: messages.append(args))
    window.export_data()
    assert destination.read_text() == "keep me"
    assert messages == []
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", lambda *args: (str(destination), "")
    )
    window.export_data()
    assert destination.read_bytes() == source.read_bytes()
    repository.delete_pending(repository.pending_identifications(image_path)[0].id)
    window.refresh_folder()
    window.files.selectRow(0)
    assert window.pending == []
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(source), ""))
    window.import_data()
    assert len(window.pending) == 1
    assert window.current_path == image_path
    assert "Unknown markers: 1" in messages[-1][-1]
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: ("", ""))
    window.import_data()
    assert len(messages) == 2
    window.close()
    connection.close()
