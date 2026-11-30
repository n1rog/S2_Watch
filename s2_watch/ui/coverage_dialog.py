"""Configuration → Coverage…: tick any number of areas, then OK (or Cancel to change nothing)."""

from PySide6.QtWidgets import QCheckBox, QDialog, QDialogButtonBox, QLabel, QVBoxLayout

from s2_watch import world


class CoverageDialog(QDialog):
    def __init__(self, parent=None, chosen=()) -> None:
        super().__init__(parent)
        self.setWindowTitle("Coverage")
        layout = QVBoxLayout(self)
        intro = QLabel("The parts of the world S2 Watch reports from: official and open sources about them,\n"
                       "and messages placed in them. Reports and events elsewhere are hidden.")
        layout.addWidget(intro)
        self.boxes: dict[str, QCheckBox] = {}
        for key, label in world.AREAS:
            box = QCheckBox(label)
            box.setChecked(key in chosen)
            box.toggled.connect(self._update_ok)
            layout.addWidget(box)
            self.boxes[key] = box
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self._update_ok()

    def chosen(self) -> set[str]:
        return {key for key, box in self.boxes.items() if box.isChecked()}

    def _update_ok(self) -> None:
        # Something must be covered.
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(bool(self.chosen()))
