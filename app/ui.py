from __future__ import annotations

import os
from pathlib import Path

from PIL import Image, ImageOps
from PyQt6.QtCore import QSize, Qt, QThread, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDropEvent,
    QIcon,
    QImage,
    QKeyEvent,
    QPainter,
    QPalette,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.autostart import is_autostart_enabled, set_autostart_enabled
from app.paths import resource_path
from app.converter import ConversionResult, convert_file
from app.formats import (
    ALL_INPUT_EXTENSIONS,
    HAS_AVIF,
    HAS_HEIF,
    SCALE_OPTIONS,
    SUPPORTED_FORMATS,
)


def _is_dark_theme(widget: QWidget) -> bool:
    bg = widget.palette().color(QPalette.ColorRole.Window)
    return bg.lightness() < 128


def _inspect_image_file(path: Path) -> tuple[tuple[int, int] | None, bool, Image.Image | None]:
    try:
        with Image.open(path) as raw_img:
            oriented = ImageOps.exif_transpose(raw_img)
            has_alpha = (
                oriented.mode in ("RGBA", "LA")
                or ("transparency" in oriented.info)
                or (
                    oriented.mode == "P"
                    and isinstance(oriented.info.get("transparency"), (bytes, bytearray))
                )
            )
            preview = oriented.copy()
            preview.thumbnail((160, 120), Image.Resampling.LANCZOS)
            return oriented.size, has_alpha, preview
    except Exception:
        return None, False, None


def _pil_to_qpixmap(img: Image.Image) -> QPixmap:
    rgba = img.convert("RGBA")
    w, h = rgba.size
    data = rgba.tobytes("raw", "RGBA")
    qimg = QImage(data, w, h, w * 4, QImage.Format.Format_RGBA8888)
    return QPixmap.fromImage(qimg)


def _describe_image_file(path: Path, dims: tuple[int, int] | None) -> str:
    ext = path.suffix.upper().lstrip(".")
    if dims is not None:
        return f"{path.name}   ·   {ext} · {dims[0]}×{dims[1]}"
    return path.name


class DropFileListWidget(QListWidget):
    remove_requested = pyqtSignal(int)

    def __init__(self, placeholder_text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._placeholder_text = placeholder_text
        self._drag_active = False

    def set_drag_active(self, active: bool) -> None:
        if self._drag_active != active:
            self._drag_active = active
            self.viewport().update()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # type: ignore[override]
        if event.key() == Qt.Key.Key_Delete:
            row = self.currentRow()
            if row >= 0:
                self.remove_requested.emit(row)
                return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        super().paintEvent(event)
        if self.count() == 0:
            painter = QPainter(self.viewport())
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            color = QColor(20, 184, 166) if self._drag_active else QColor(148, 163, 184)
            painter.setPen(color)
            text = (
                "Отпустите файлы здесь, чтобы добавить в очередь"
                if self._drag_active
                else self._placeholder_text
            )
            painter.drawText(
                self.viewport().rect().adjusted(20, 20, -20, -20),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                text,
            )


class ConvertWorker(QThread):
    progress = pyqtSignal(int, int, str)
    finished_batch = pyqtSignal(list)

    def __init__(
        self,
        files: list[Path],
        format_key: str,
        scale_percent: int,
        quality: int | None = None,
    ) -> None:
        super().__init__()
        self.files = files
        self.format_key = format_key
        self.scale_percent = scale_percent
        self.quality = quality

    def run(self) -> None:
        results: list[ConversionResult] = []
        total = len(self.files)
        for index, file_path in enumerate(self.files, start=1):
            self.progress.emit(index - 1, total, f"Обработка: {file_path.name}")
            res = convert_file(
                file_path,
                self.format_key,
                self.scale_percent,
                quality=self.quality,
            )
            results.append(res)
            self.progress.emit(index, total, f"Обработано: {file_path.name}")
        self.finished_batch.emit(results)


class SnapScaleWindow(QWidget):
    paths_received = pyqtSignal(list)

    def __init__(self, initial_paths: list[str] | None = None) -> None:
        super().__init__()
        self.setWindowTitle("SnapScale")
        self.setMinimumSize(560, 540)
        self.setAcceptDrops(True)

        self._icon_path = resource_path("assets", "snapscale.ico")
        if self._icon_path.exists():
            self.setWindowIcon(QIcon(str(self._icon_path)))

        self.files: list[Path] = []
        self._file_meta: dict[Path, tuple[tuple[int, int] | None, bool, QPixmap | None]] = {}
        self.last_output_dir: Path | None = None
        self.worker: ConvertWorker | None = None
        self._scale_buttons: dict[int, QPushButton] = {}

        self._build_ui()
        self._apply_theme()
        self._load_autostart_state()
        self._refresh_inspector()

        self.paths_received.connect(self._on_external_paths)
        if initial_paths:
            self.add_paths(initial_paths)

    def _on_external_paths(self, paths: list[str]) -> None:
        if paths:
            self.add_paths(paths)
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _make_field_label(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setMinimumHeight(34)
        lbl.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        return lbl

    def _build_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(18, 16, 18, 16)
        root_layout.setSpacing(12)

        header_row = QHBoxLayout()
        header_row.setSpacing(12)

        icon_label = QLabel()
        if self._icon_path.exists():
            icon_label.setPixmap(QIcon(str(self._icon_path)).pixmap(QSize(40, 40)))
        icon_label.setFixedSize(42, 42)
        header_row.addWidget(icon_label)

        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        title_label = QLabel("SnapScale")
        title_label.setObjectName("TitleLabel")
        subtitle_label = QLabel("Пакетная конвертация и ресайз · исходники остаются нетронутыми")
        subtitle_label.setObjectName("SubtitleLabel")
        title_col.addWidget(title_label)
        title_col.addWidget(subtitle_label)
        header_row.addLayout(title_col)
        header_row.addStretch()

        self.count_badge = QLabel("0 файлов")
        self.count_badge.setObjectName("BadgeLabel")
        header_row.addWidget(self.count_badge)

        root_layout.addLayout(header_row)

        accent_line = QFrame()
        accent_line.setObjectName("AccentLine")
        accent_line.setFixedHeight(2)
        root_layout.addWidget(accent_line)

        # Карточка очереди + предпросмотр
        self.files_card = QFrame()
        self.files_card.setObjectName("Card")
        files_outer = QVBoxLayout(self.files_card)
        files_outer.setContentsMargins(12, 12, 12, 12)
        files_outer.setSpacing(8)

        queue_preview_row = QHBoxLayout()
        queue_preview_row.setSpacing(12)

        self.file_list = DropFileListWidget(
            "Перетащите сюда изображения мышкой\nили нажмите «Добавить файлы...»\n\nDelete или двойной клик — удалить файл из очереди"
        )
        self.file_list.setMinimumHeight(145)
        self.file_list.remove_requested.connect(self._remove_file_at)
        self.file_list.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.file_list.currentRowChanged.connect(lambda _row: self._refresh_inspector())
        queue_preview_row.addWidget(self.file_list, stretch=3)

        preview_box = QFrame()
        preview_box.setObjectName("PreviewBox")
        preview_box.setFixedWidth(168)
        preview_layout = QVBoxLayout(preview_box)
        preview_layout.setContentsMargins(8, 8, 8, 8)
        preview_layout.setSpacing(6)

        self.preview_label = QLabel("Нет превью")
        self.preview_label.setObjectName("PreviewImage")
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setMinimumHeight(104)
        preview_layout.addWidget(self.preview_label)

        self.dims_label = QLabel("Размер: —")
        self.dims_label.setObjectName("MetaLabel")
        self.dims_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.dims_label.setWordWrap(True)
        preview_layout.addWidget(self.dims_label)

        queue_preview_row.addWidget(preview_box)
        files_outer.addLayout(queue_preview_row)

        self.alpha_hint_label = QLabel("")
        self.alpha_hint_label.setObjectName("AlphaHintLabel")
        self.alpha_hint_label.setWordWrap(True)
        self.alpha_hint_label.hide()
        files_outer.addWidget(self.alpha_hint_label)

        files_btn_row = QHBoxLayout()
        files_btn_row.setSpacing(8)
        self.add_btn = QPushButton("Добавить файлы...")
        self.add_btn.clicked.connect(self._on_add_files)
        self.clear_btn = QPushButton("Очистить")
        self.clear_btn.setObjectName("SecondaryButton")
        self.clear_btn.clicked.connect(self._on_clear_files)
        files_btn_row.addWidget(self.add_btn)
        files_btn_row.addWidget(self.clear_btn)
        files_btn_row.addStretch()
        files_outer.addLayout(files_btn_row)

        root_layout.addWidget(self.files_card)

        # Карточка параметров
        settings_card = QFrame()
        settings_card.setObjectName("Card")
        settings_layout = QVBoxLayout(settings_card)
        settings_layout.setContentsMargins(12, 12, 12, 12)
        settings_layout.setSpacing(10)

        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        form.setFormAlignment(Qt.AlignmentFlag.AlignVCenter)

        self.format_combo = QComboBox()
        for key, spec in SUPPORTED_FORMATS.items():
            suffix = ""
            if key == "HEIC" and not HAS_HEIF:
                suffix = " (нужен pillow-heif)"
            elif key == "AVIF" and not HAS_AVIF:
                suffix = " (нужен pillow-avif-plugin)"
            self.format_combo.addItem(f"{spec.label}{suffix}", userData=key)
        default_idx = self.format_combo.findData("JPG")
        if default_idx >= 0:
            self.format_combo.setCurrentIndex(default_idx)
        self.format_combo.currentIndexChanged.connect(self._on_format_changed)
        form.addRow(self._make_field_label("Формат:"), self.format_combo)

        self.quality_label = self._make_field_label("????????:")
        self.quality_combo = QComboBox()
        for q_label, q_val in (
            ("95% ? ????????", 95),
            ("92% ? ?? ????????? ??? JPG", 92),
            ("90% ? ???????", 90),
            ("85% ? ????????????????", 85),
            ("75% ? ??????????", 75),
            ("60% ? ??????????? ???", 60),
        ):
            self.quality_combo.addItem(q_label, userData=q_val)
        form.addRow(self.quality_label, self.quality_combo)
        self._sync_quality_visibility_for_current_format(set_default=True)

        scale_row = QHBoxLayout()
        scale_row.setSpacing(6)
        self.scale_combo = QComboBox()
        for label, percent in SCALE_OPTIONS:
            self.scale_combo.addItem(label, userData=percent)
        self.scale_combo.currentIndexChanged.connect(self._on_scale_combo_changed)
        scale_row.addWidget(self.scale_combo, stretch=1)

        self._scale_group = QButtonGroup(self)
        self._scale_group.setExclusive(True)
        for percent in (100, 80, 60, 40):
            chip = QPushButton(f"{percent}%")
            chip.setObjectName("ScaleChip")
            chip.setCheckable(True)
            chip.setFixedWidth(48)
            chip.setMinimumHeight(34)
            chip.clicked.connect(lambda _checked=False, p=percent: self._select_scale(p))
            self._scale_group.addButton(chip)
            self._scale_buttons[percent] = chip
            scale_row.addWidget(chip)

        self._scale_buttons[100].setChecked(True)
        form.addRow(self._make_field_label("Размер:"), scale_row)

        settings_layout.addLayout(form)

        self.autostart_checkbox = QCheckBox("Запускать SnapScale при входе в Windows")
        self.autostart_checkbox.toggled.connect(self._on_autostart_toggled)
        settings_layout.addWidget(self.autostart_checkbox)

        root_layout.addWidget(settings_card)

        self.progress_bar = QProgressBar()
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        root_layout.addWidget(self.progress_bar)

        self.status_label = QLabel("Очередь пуста — добавьте файлы или перетащите их в окно.")
        self.status_label.setObjectName("StatusLabel")
        self.status_label.setWordWrap(True)
        root_layout.addWidget(self.status_label)

        action_row = QHBoxLayout()
        action_row.setSpacing(10)
        self.open_folder_btn = QPushButton("Открыть папку")
        self.open_folder_btn.setObjectName("SecondaryButton")
        self.open_folder_btn.setEnabled(False)
        self.open_folder_btn.clicked.connect(self._on_open_folder)
        action_row.addWidget(self.open_folder_btn)
        action_row.addStretch()

        self.convert_btn = QPushButton("Конвертировать")
        self.convert_btn.setObjectName("PrimaryButton")
        self.convert_btn.setMinimumHeight(38)
        self.convert_btn.setMinimumWidth(156)
        self.convert_btn.setDefault(True)
        self.convert_btn.clicked.connect(self._on_convert_clicked)
        action_row.addWidget(self.convert_btn)
        root_layout.addLayout(action_row)

    def _refresh_inspector(self) -> None:
        row = self.file_list.currentRow()
        if row < 0 and self.files:
            row = 0
        if row < 0 or row >= len(self.files):
            self.preview_label.setPixmap(QPixmap())
            self.preview_label.setText("Нет превью")
            self.dims_label.setText("Размер: —")
            self.alpha_hint_label.hide()
            return

        path = self.files[row]
        dims, has_alpha, pixmap = self._file_meta.get(path, (None, False, None))
        if pixmap is not None and not pixmap.isNull():
            self.preview_label.setPixmap(
                pixmap.scaled(148, 100, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            )
            self.preview_label.setText("")
        else:
            self.preview_label.setPixmap(QPixmap())
            self.preview_label.setText("Превью недоступно")

        scale = int(self.scale_combo.currentData() or 100)
        if dims is not None:
            w, h = dims
            if scale >= 100:
                self.dims_label.setText(f"{w}×{h} → {w}×{h}")
            else:
                nw = max(1, round(w * scale / 100.0))
                nh = max(1, round(h * scale / 100.0))
                self.dims_label.setText(f"{w}×{h} → {nw}×{nh}")
        else:
            self.dims_label.setText("Размер: —")

        fmt_key = str(self.format_combo.currentData() or "JPG")
        spec = SUPPORTED_FORMATS.get(fmt_key)
        if has_alpha and spec is not None and not spec.supports_alpha:
            self.alpha_hint_label.setText(
                f"Прозрачность есть: в {spec.key} альфа-канал ляжет на белый фон."
            )
            self.alpha_hint_label.show()
        else:
            self.alpha_hint_label.hide()

    def _select_scale(self, percent: int) -> None:
        idx = self.scale_combo.findData(percent)
        if idx >= 0 and self.scale_combo.currentIndex() != idx:
            self.scale_combo.setCurrentIndex(idx)
        btn = self._scale_buttons.get(percent)
        if btn is not None:
            btn.setChecked(True)
        self._refresh_inspector()

    def _sync_quality_visibility_for_current_format(self, set_default: bool = False) -> None:
        fmt_key = str(self.format_combo.currentData() or "JPG")
        spec = SUPPORTED_FORMATS.get(fmt_key)
        supports_lossy = spec is not None and spec.lossy_quality is not None
        self.quality_label.setVisible(supports_lossy)
        self.quality_combo.setVisible(supports_lossy)
        if supports_lossy and set_default and spec is not None and spec.lossy_quality is not None:
            idx = self.quality_combo.findData(spec.lossy_quality)
            if idx >= 0:
                self.quality_combo.setCurrentIndex(idx)

    def _on_format_changed(self, _index: int) -> None:
        self._sync_quality_visibility_for_current_format(set_default=True)
        self._refresh_inspector()

    def _on_scale_combo_changed(self, index: int) -> None:
        percent = self.scale_combo.itemData(index)
        if isinstance(percent, int) and percent in self._scale_buttons:
            self._scale_buttons[percent].setChecked(True)
        self._refresh_inspector()

    def _apply_theme(self) -> None:
        dark = _is_dark_theme(self)
        if dark:
            win_bg = "#0b1120"
            card_bg = "#131c31"
            card_border = "#24324d"
            text_main = "#f8fafc"
            text_muted = "#94a3b8"
            input_bg = "#0b1120"
            sec_bg = "#1e293b"
            sec_hover = "#334155"
            prog_bg = "#131c31"
            badge_bg = "#132e35"
            badge_fg = "#2dd4bf"
            hint_bg = "#3b2314"
            hint_fg = "#fdba74"
        else:
            win_bg = "#eef2f6"
            card_bg = "#ffffff"
            card_border = "#dbe3ec"
            text_main = "#0f172a"
            text_muted = "#475569"
            input_bg = "#f8fafc"
            sec_bg = "#e2e8f0"
            sec_hover = "#cbd5e1"
            prog_bg = "#e2e8f0"
            badge_bg = "#ccfbf1"
            badge_fg = "#0f766e"
            hint_bg = "#fff7ed"
            hint_fg = "#c2410c"

        self.setStyleSheet(f"""
            QWidget {{
                color: {text_main};
                font-family: "Segoe UI Variable", "Segoe UI";
                font-size: 9.5pt;
            }}
            SnapScaleWindow {{
                background-color: {win_bg};
            }}
            QLabel#TitleLabel {{
                font-size: 15pt;
                font-weight: 700;
                color: {text_main};
            }}
            QLabel#SubtitleLabel, QLabel#StatusLabel, QLabel#MetaLabel {{
                color: {text_muted};
            }}
            QLabel#MetaLabel {{
                font-size: 8.5pt;
                font-weight: 600;
            }}
            QLabel#AlphaHintLabel {{
                background-color: {hint_bg};
                color: {hint_fg};
                border-radius: 7px;
                padding: 6px 10px;
                font-size: 8.5pt;
            }}
            QLabel#BadgeLabel {{
                background-color: {badge_bg};
                color: {badge_fg};
                border-radius: 10px;
                padding: 4px 10px;
                font-weight: 600;
            }}
            QFrame#AccentLine {{
                background-color: qlineargradient(
                    x1:0, y1:0, x2:1, y2:0,
                    stop:0 #14b8a6, stop:0.55 #0ea5e9, stop:1 #f97316
                );
                border: none;
            }}
            QFrame#Card, QFrame#PreviewBox {{
                background-color: {card_bg};
                border: 1px solid {card_border};
                border-radius: 12px;
            }}
            QFrame#PreviewBox {{
                background-color: {input_bg};
                border-radius: 9px;
            }}
            QListWidget {{
                background-color: {input_bg};
                border: 1px solid {card_border};
                border-radius: 8px;
                padding: 6px;
            }}
            QListWidget::item {{
                padding: 6px 8px;
                border-radius: 6px;
            }}
            QListWidget::item:selected {{
                background-color: #0d9488;
                color: #ffffff;
            }}
            QComboBox {{
                background-color: {input_bg};
                border: 1px solid {card_border};
                border-radius: 8px;
                padding: 5px 28px 5px 10px;
                min-height: 34px;
            }}
            QComboBox:hover {{
                border-color: #14b8a6;
            }}
            QComboBox::drop-down {{
                subcontrol-origin: border;
                subcontrol-position: top right;
                width: 24px;
                border: none;
                background: transparent;
            }}
            QComboBox::down-arrow {{
                image: none;
                width: 0px;
                height: 0px;
            }}
            QComboBox QAbstractItemView {{
                background-color: {card_bg};
                color: {text_main};
                border: 1px solid {card_border};
                border-radius: 8px;
                padding: 4px;
                selection-background-color: #0d9488;
                selection-color: #ffffff;
            }}
            QPushButton {{
                background-color: #0d9488;
                color: #ffffff;
                border: none;
                border-radius: 8px;
                padding: 6px 14px;
                font-weight: 600;
            }}
            QPushButton:hover {{
                background-color: #0f766e;
            }}
            QPushButton:pressed {{
                background-color: #115e59;
            }}
            QPushButton:disabled {{
                background-color: {sec_bg};
                color: {text_muted};
            }}
            QPushButton#SecondaryButton {{
                background-color: {sec_bg};
                color: {text_main};
            }}
            QPushButton#SecondaryButton:hover {{
                background-color: {sec_hover};
            }}
            QPushButton#ScaleChip {{
                background-color: {sec_bg};
                color: {text_main};
                border-radius: 7px;
                padding: 5px 4px;
                font-size: 8.5pt;
            }}
            QPushButton#ScaleChip:hover {{
                background-color: {sec_hover};
            }}
            QPushButton#ScaleChip:checked {{
                background-color: #0d9488;
                color: #ffffff;
            }}
            QPushButton#PrimaryButton {{
                background-color: #ea580c;
                color: #ffffff;
                font-size: 10pt;
            }}
            QPushButton#PrimaryButton:hover {{
                background-color: #c2410c;
            }}
            QPushButton#PrimaryButton:pressed {{
                background-color: #9a3412;
            }}
            QProgressBar {{
                background-color: {prog_bg};
                border: 1px solid {card_border};
                border-radius: 7px;
                text-align: center;
                height: 20px;
                font-weight: 600;
            }}
            QProgressBar::chunk {{
                background-color: qlineargradient(
                    x1:0, y1:0, x2:1, y2:0,
                    stop:0 #0d9488, stop:1 #14b8a6
                );
                border-radius: 6px;
            }}
        """)

    def _update_count_badge(self) -> None:
        n = len(self.files)
        if n % 10 == 1 and n % 100 != 11:
            word = "файл"
        elif 2 <= n % 10 <= 4 and not (12 <= n % 100 <= 14):
            word = "файла"
        else:
            word = "файлов"
        self.count_badge.setText(f"{n} {word}")

    def _load_autostart_state(self) -> None:
        self.autostart_checkbox.blockSignals(True)
        self.autostart_checkbox.setChecked(is_autostart_enabled())
        self.autostart_checkbox.blockSignals(False)

    def _on_autostart_toggled(self, checked: bool) -> None:
        ok = set_autostart_enabled(checked)
        if not ok:
            QMessageBox.warning(
                self,
                "SnapScale",
                "Не удалось изменить параметр автозапуска в реестре Windows.",
            )
            self._load_autostart_state()
            return
        state_text = "включён" if checked else "отключён"
        self.status_label.setText(f"Автозапуск {state_text}.")

    def _on_item_double_clicked(self, item: QListWidgetItem) -> None:
        row = self.file_list.row(item)
        if row >= 0:
            self._remove_file_at(row)

    def _remove_file_at(self, row: int) -> None:
        if 0 <= row < len(self.files):
            removed = self.files.pop(row)
            self._file_meta.pop(removed, None)
            self.file_list.takeItem(row)
            self._update_count_badge()
            self.status_label.setText(f"В очереди: {len(self.files)}")
            self._refresh_inspector()
            self.file_list.viewport().update()

    def add_paths(self, raw_paths: list[str]) -> None:
        existing = {p.resolve() for p in self.files if p.exists()}
        added = 0
        for raw in raw_paths:
            p = Path(raw)
            if not p.exists() or not p.is_file():
                continue
            if p.suffix.lower() not in ALL_INPUT_EXTENSIONS:
                continue
            resolved = p.resolve()
            if resolved not in existing:
                dims, has_alpha, thumb = _inspect_image_file(p)
                pm = _pil_to_qpixmap(thumb) if thumb is not None else None
                self.files.append(p)
                self._file_meta[p] = (dims, has_alpha, pm)
                existing.add(resolved)
                item = QListWidgetItem(_describe_image_file(p, dims))
                item.setToolTip(str(resolved))
                self.file_list.addItem(item)
                added += 1
        if added > 0:
            if self.file_list.currentRow() < 0:
                self.file_list.setCurrentRow(0)
            self._update_count_badge()
            self.last_output_dir = self.files[-1].parent
            self.open_folder_btn.setEnabled(True)
            self.status_label.setText(f"В очереди: {len(self.files)}")
            self._refresh_inspector()
            self.file_list.viewport().update()

    def _on_add_files(self) -> None:
        exts = " ".join(f"*{ext}" for ext in sorted(ALL_INPUT_EXTENSIONS))
        selected, _ = QFileDialog.getOpenFileNames(
            self,
            "Выберите изображения",
            "",
            f"Изображения ({exts});;Все файлы (*.*)",
        )
        if selected:
            self.add_paths(selected)

    def _on_clear_files(self) -> None:
        self.files.clear()
        self._file_meta.clear()
        self.file_list.clear()
        self._update_count_badge()
        self.progress_bar.setValue(0)
        self.status_label.setText("Очередь очищена.")
        self._refresh_inspector()
        self.file_list.viewport().update()

    def _on_open_folder(self) -> None:
        target_dir = self.last_output_dir or (self.files[-1].parent if self.files else None)
        if target_dir and target_dir.exists():
            os.startfile(str(target_dir))

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            self.file_list.set_drag_active(True)
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:  # type: ignore[override]
        self.file_list.set_drag_active(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self.file_list.set_drag_active(False)
        paths = [
            url.toLocalFile()
            for url in event.mimeData().urls()
            if url.isLocalFile()
        ]
        if paths:
            self.add_paths(paths)
            event.acceptProposedAction()

    def _on_convert_clicked(self) -> None:
        if not self.files:
            QMessageBox.information(self, "SnapScale", "Сначала добавьте хотя бы один файл.")
            return

        format_key = str(self.format_combo.currentData())
        scale_percent = int(self.scale_combo.currentData())

        self._set_controls_enabled(False)
        self.progress_bar.setMaximum(len(self.files))
        self.progress_bar.setValue(0)

        spec = SUPPORTED_FORMATS.get(format_key)
        quality: int | None = None
        if spec is not None and spec.lossy_quality is not None:
            q_data = self.quality_combo.currentData()
            if isinstance(q_data, int):
                quality = q_data

        self.worker = ConvertWorker(
            list(self.files),
            format_key,
            scale_percent,
            quality=quality,
        )
        self.worker.progress.connect(self._on_progress)
        self.worker.finished_batch.connect(self._on_finished_batch)
        self.worker.start()

    def _on_progress(self, current: int, total: int, text: str) -> None:
        self.progress_bar.setMaximum(total)
        self.progress_bar.setValue(current)
        self.status_label.setText(text)

    def _on_finished_batch(self, results: list[ConversionResult]) -> None:
        self._set_controls_enabled(True)
        self.progress_bar.setValue(len(results))

        ok_items = [r for r in results if r.success and r.output is not None]
        fail_items = [r for r in results if not r.success]

        if ok_items:
            self.last_output_dir = ok_items[-1].output.parent
            self.open_folder_btn.setEnabled(True)

        if not fail_items:
            self.status_label.setText(f"Готово: {len(ok_items)} из {len(results)} успешно.")
        else:
            self.status_label.setText(
                f"Готово: {len(ok_items)} из {len(results)}, ошибок: {len(fail_items)}."
            )
            details = "\n".join(f"{r.source.name}: {r.message}" for r in fail_items[:10])
            QMessageBox.warning(
                self,
                "SnapScale — завершено с ошибками",
                f"Успешно: {len(ok_items)} из {len(results)}\n\n{details}",
            )

    def _set_controls_enabled(self, enabled: bool) -> None:
        self.add_btn.setEnabled(enabled)
        self.clear_btn.setEnabled(enabled)
        self.format_combo.setEnabled(enabled)
        self.scale_combo.setEnabled(enabled)
        self.convert_btn.setEnabled(enabled)
        for btn in self._scale_buttons.values():
            btn.setEnabled(enabled)
        if self.last_output_dir is not None:
            self.open_folder_btn.setEnabled(enabled)
