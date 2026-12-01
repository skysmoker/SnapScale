from __future__ import annotations

import os
from pathlib import Path

from PIL import Image, ImageOps
from PyQt6.QtCore import QSettings, QSignalBlocker, QSize, Qt, QThread, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDropEvent,
    QIcon,
    QImage,
    QKeyEvent,
    QPainter, QPainterPath,
    QPalette,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import (
    QProxyStyle,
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
    QApplication,
    QPlainTextEdit,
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


def _is_converted_name(path: Path) -> bool:
    """Собственные результаты конвертации не должны снова попадать в очередь."""
    return path.stem.endswith("_converted")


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

    def _local_urls_from_event(self, event) -> list[str]:
        mime = event.mimeData() if event is not None else None
        if mime is None or not mime.hasUrls():
            return []
        return [
            url.toLocalFile()
            for url in mime.urls()
            if url.isLocalFile() and url.toLocalFile()
        ]

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # type: ignore[override]
        if self._local_urls_from_event(event):
            self.set_drag_active(True)
            event.acceptProposedAction()
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._local_urls_from_event(event):
            self.set_drag_active(True)
            event.acceptProposedAction()
            event.accept()
        else:
            event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:  # type: ignore[override]
        self.set_drag_active(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # type: ignore[override]
        self.set_drag_active(False)
        paths = self._local_urls_from_event(event)
        if paths:
            win = self.window()
            if hasattr(win, "add_paths"):
                win.add_paths(paths)
            event.acceptProposedAction()
            event.accept()
        else:
            event.ignore()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        super().paintEvent(event)
        if self.count() == 0:
            painter = QPainter(self.viewport())
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            color = QColor(20, 184, 166) if self._drag_active else QColor(148, 163, 184)
            painter.setPen(color)
            text = (
                "Отпустите файлы или папки здесь, чтобы добавить в очередь"
                if self._drag_active
                else self._placeholder_text
            )
            painter.drawText(
                self.viewport().rect().adjusted(16, 12, -16, -12),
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
        output_dir: Path | None = None,
    ) -> None:
        super().__init__()
        self.files = files
        self.format_key = format_key
        self.scale_percent = scale_percent
        self.quality = quality
        self.output_dir = output_dir
        self._cancelled = False

    def stop(self) -> None:
        """Просит поток завершиться после текущего файла."""
        self._cancelled = True

    def run(self) -> None:
        results: list[ConversionResult] = []
        total = len(self.files)
        for index, file_path in enumerate(self.files, start=1):
            if self._cancelled:
                break
            self.progress.emit(index - 1, total, f"Обработка: {file_path.name}")
            res = convert_file(
                file_path,
                self.format_key,
                self.scale_percent,
                quality=self.quality,
                output_dir=self.output_dir,
            )
            results.append(res)
            self.progress.emit(index, total, f"Обработано: {file_path.name}")
        self.finished_batch.emit(results)

class _ArrowProxyStyle(QProxyStyle):
    def drawPrimitive(self, element, option, painter, widget=None):
        if element == self.PrimitiveElement.PE_IndicatorArrowDown and isinstance(painter, QPainter):
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            pen = painter.pen()
            pen.setWidthF(1.8)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            r = option.rect
            cx = r.center().x()
            cy = r.center().y()
            painter.drawLine(int(cx - 4), int(cy - 2), int(cx), int(cy + 2))
            painter.drawLine(int(cx), int(cy + 2), int(cx + 4), int(cy - 2))
            painter.restore()
            return
        super().drawPrimitive(element, option, painter, widget)


def _format_file_size(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} Б"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} КБ"
    return f"{num_bytes / (1024 * 1024):.2f} МБ"


class _ComboBox(QComboBox):
    def paintEvent(self, event) -> None:
        super().paintEvent(event)

        w = self.width()
        h = self.height()
        arrow_w = 22
        x0 = max(1, w - arrow_w)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        clip_path = QPainterPath()
        clip_path.addRoundedRect(1.0, 1.0, float(max(1, w - 2)), float(max(1, h - 2)), 7.0, 7.0)
        painter.setClipPath(clip_path)

        bg = self.palette().color(QWidget.backgroundRole(self))
        if not self.isEnabled():
            bg.setAlpha(150)
        painter.fillRect(x0, 1, max(1, w - x0 - 1), max(1, h - 2), bg)

        fg = self.palette().color(self.foregroundRole())
        fg.setAlpha(110 if not self.isEnabled() else 215)

        pen = painter.pen()
        pen.setColor(fg)
        pen.setWidthF(1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)

        cx = x0 + arrow_w // 2
        cy = h // 2
        painter.drawLine(cx - 4, cy - 2, cx, cy + 2)
        painter.drawLine(cx, cy + 2, cx + 4, cy - 2)
        painter.end()

class SnapScaleWindow(QWidget):
    paths_received = pyqtSignal(list)

    def __init__(self, initial_paths: list[str] | None = None) -> None:
        super().__init__()
        self.setWindowTitle("SnapScale")
        self.setMinimumSize(580, 560)
        self.setAcceptDrops(True)

        self._icon_path = resource_path("assets", "snapscale.ico")
        if self._icon_path.exists():
            self.setWindowIcon(QIcon(str(self._icon_path)))

        self.files: list[Path] = []
        self._file_meta: dict[Path, tuple[tuple[int, int] | None, bool, QPixmap | None]] = {}
        self.last_output_dir: Path | None = None
        self.worker: ConvertWorker | None = None
        self.preview_workers: list[QThread] = []
        self._scale_buttons: dict[int, QPushButton] = {}

        self.setStyle(_ArrowProxyStyle(self.style()))
        self._build_ui()
        self._apply_theme()
        self._load_autostart_state()
        self._load_settings()
        self.remove_btn.setEnabled(False)
        self.clear_btn.setEnabled(False)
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
        lbl.setMinimumHeight(22)
        lbl.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        return lbl

    def _build_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(12, 7, 12, 7)
        root_layout.setSpacing(5)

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
        files_outer.setContentsMargins(9, 6, 9, 6)
        files_outer.setSpacing(4)

        queue_preview_row = QHBoxLayout()
        queue_preview_row.setSpacing(12)

        self.file_list = DropFileListWidget(
            "Перетащите сюда файлы или папки\n"
            "Форматы: JPG, PNG, WEBP, BMP, GIF, TIFF, ICO, TGA (и HEIC/AVIF при наличии плагинов)\n"
            "Любое разрешение\n"
            "Delete или двойной клик — убрать из очереди"
        )
        self.file_list.setMinimumHeight(88)
        self.file_list.setAcceptDrops(True)
        self.file_list.viewport().setAcceptDrops(True)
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
        self.preview_label.setMinimumHeight(68)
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
        self.remove_btn = QPushButton("Удалить")
        self.remove_btn.setObjectName("SecondaryButton")
        self.remove_btn.clicked.connect(lambda: self._remove_file_at(self.file_list.currentRow()))

        self.clear_btn = QPushButton("Очистить")
        self.clear_btn.setObjectName("SecondaryButton")
        self.clear_btn.clicked.connect(self._on_clear_files)
        files_btn_row.addWidget(self.add_btn)
        files_btn_row.addWidget(self.remove_btn)
        files_btn_row.addWidget(self.clear_btn)
        files_btn_row.addStretch()
        files_outer.addLayout(files_btn_row)

        self.add_folder_btn = QPushButton("Добавить папку...")
        self.add_folder_btn.setObjectName("SecondaryButton")
        self.add_folder_btn.clicked.connect(self._on_add_folder)
        files_btn_row.addWidget(self.add_folder_btn)

        self.include_subfolders_checkbox = QCheckBox("Включать подпапки")
        self.include_subfolders_checkbox.setChecked(True)
        files_outer.addWidget(self.include_subfolders_checkbox)

        root_layout.addWidget(self.files_card)

        # Карточка параметров
        settings_card = QFrame()
        settings_card.setObjectName("Card")
        settings_layout = QVBoxLayout(settings_card)
        settings_layout.setContentsMargins(9, 6, 9, 6)
        settings_layout.setSpacing(4)

        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(4)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        form.setFormAlignment(Qt.AlignmentFlag.AlignVCenter)

        self.preset_combo = _ComboBox()
        self.preset_combo.addItem("Свой выбор", userData=None)
        self.preset_combo.addItem("Web / Мессенджер (WEBP, 80%, q85)", userData=("WEBP", 80, 85))
        self.preset_combo.addItem("Миниатюра (JPG, 40%, q75)", userData=("JPG", 40, 75))
        self.preset_combo.addItem("Высокое качество (PNG, 100%)", userData=("PNG", 100, None))
        self.preset_combo.currentIndexChanged.connect(self._on_preset_changed)
        form.addRow(self._make_field_label("Пресет:"), self.preset_combo)

        self.format_combo = _ComboBox()
        for key, spec in SUPPORTED_FORMATS.items():
            suffix = ""
            if key == "HEIC" and not HAS_HEIF:
                suffix = " (нужен pillow-heif)"
            elif key == "AVIF" and not HAS_AVIF:
                suffix = " (нужен pillow-avif-plugin)"
            self.format_combo.addItem(f"{spec.label}{suffix}", userData=key)
        # Недоступные кодеки отключаем, чтобы не получать пачку ошибок.
        for index in range(self.format_combo.count()):
            key = self.format_combo.itemData(index)
            if (key == "HEIC" and not HAS_HEIF) or (key == "AVIF" and not HAS_AVIF):
                item = self.format_combo.model().item(index)
                if item is not None:
                    item.setEnabled(False)
        default_idx = self.format_combo.findData("JPG")
        if default_idx >= 0:
            self.format_combo.setCurrentIndex(default_idx)
        self.format_combo.currentIndexChanged.connect(self._on_format_changed)
        form.addRow(self._make_field_label("Формат:"), self.format_combo)

        self.quality_label = self._make_field_label("Качество:")
        self.quality_combo = _ComboBox()
        for q_label, q_val in (
            ("95% — максимум", 95),
            ("92% — по умолчанию для JPG", 92),
            ("90% — высокое", 90),
            ("85% — сбалансированное", 85),
            ("75% — компактное", 75),
            ("60% — минимальный вес", 60),
        ):
            self.quality_combo.addItem(q_label, userData=q_val)
        form.addRow(self.quality_label, self.quality_combo)
        self._sync_quality_visibility_for_current_format(set_default=True)

        scale_row = QHBoxLayout()
        scale_row.setSpacing(6)
        self.scale_combo = _ComboBox()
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
            chip.setMinimumHeight(22)
            chip.clicked.connect(lambda _checked=False, p=percent: self._select_scale(p))
            self._scale_group.addButton(chip)
            self._scale_buttons[percent] = chip
            scale_row.addWidget(chip)

        self._scale_buttons[100].setChecked(True)
        form.addRow(self._make_field_label("Размер:"), scale_row)

        settings_layout.addLayout(form)

        dest_row = QHBoxLayout()
        dest_row.setSpacing(6)
        self.output_mode_combo = _ComboBox()
        self.output_mode_combo.addItem("Рядом с исходником", userData="source")
        self.output_mode_combo.addItem("Указанная папка", userData="custom")
        self.output_mode_combo.currentIndexChanged.connect(self._on_output_mode_changed)
        dest_row.addWidget(self.output_mode_combo)

        self.output_dir_label = QLabel("Папка не выбрана")
        self.output_dir_label.setObjectName("MutedLabel")
        self.output_dir_label.setMinimumWidth(120)
        dest_row.addWidget(self.output_dir_label, stretch=1)

        self.browse_output_btn = QPushButton("Обзор...")
        self.browse_output_btn.setObjectName("SecondaryButton")
        self.browse_output_btn.clicked.connect(self._on_browse_output_dir)
        dest_row.addWidget(self.browse_output_btn)
        form.addRow(self._make_field_label("Сохранять:"), dest_row)
        self._custom_output_dir: Path | None = None
        self._sync_output_dir_controls()

        checks_box = QVBoxLayout()
        checks_box.setSpacing(5)
        self.auto_open_folder_checkbox = QCheckBox("Открывать папку после завершения")
        self.autostart_checkbox = QCheckBox("Запускать SnapScale при входе в Windows")
        self.autostart_checkbox.toggled.connect(self._on_autostart_toggled)
        checks_box.addWidget(self.auto_open_folder_checkbox)
        checks_box.addWidget(self.autostart_checkbox)
        settings_layout.addLayout(checks_box)

        root_layout.addWidget(settings_card)

        self.progress_bar = QProgressBar()
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        root_layout.addWidget(self.progress_bar)

        status_row = QHBoxLayout()
        status_row.setSpacing(8)

        self.status_label = QLabel("Очередь пуста — добавьте файлы или перетащите их в окно.")
        self.status_label.setObjectName("StatusLabel")
        self.status_label.setMinimumHeight(20)
        self.status_label.setMaximumHeight(22)
        status_row.addWidget(self.status_label, stretch=1)

        self.step_counter_label = QLabel("0 / 0")
        self.step_counter_label.setObjectName("MonoCounterLabel")
        self.step_counter_label.setMinimumHeight(20)
        self.step_counter_label.setMaximumHeight(22)
        status_row.addWidget(self.step_counter_label)

        self.stage_badge = QLabel("Готов")
        self.stage_badge.setObjectName("StageBadgeIdle")
        self.stage_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stage_badge.setMinimumSize(76, 20)
        self.stage_badge.setMaximumHeight(22)
        status_row.addWidget(self.stage_badge)

        root_layout.addLayout(status_row)

        self.summary_label = QLabel("")
        self.summary_label.setObjectName("MutedLabel")
        self.summary_label.setWordWrap(True)
        self.summary_label.hide()
        root_layout.addWidget(self.summary_label)

        self.error_log_box = QPlainTextEdit()
        self.error_log_box.setReadOnly(True)
        self.error_log_box.setMaximumHeight(120)
        self.error_log_box.setPlaceholderText("Подробный лог ошибок появится при сбоях конвертации.")
        self.error_log_box.hide()
        root_layout.addWidget(self.error_log_box)

        self.copy_log_btn = QPushButton("Скопировать лог")
        self.copy_log_btn.setObjectName("SecondaryButton")
        self.copy_log_btn.clicked.connect(self._on_copy_error_log)
        self.copy_log_btn.hide()

        action_row = QHBoxLayout()
        action_row.setSpacing(10)
        self.open_folder_btn = QPushButton("Открыть папку")
        self.open_folder_btn.setObjectName("SecondaryButton")
        self.open_folder_btn.setEnabled(False)
        self.open_folder_btn.clicked.connect(self._on_open_folder)
        action_row.addWidget(self.open_folder_btn)
        action_row.addWidget(self.copy_log_btn)
        action_row.addStretch()

        self.convert_btn = QPushButton("Конвертировать")
        self.convert_btn.setObjectName("PrimaryButton")
        self.convert_btn.setMinimumHeight(28)
        self.convert_btn.setMinimumWidth(156)
        self.convert_btn.setDefault(True)
        self.convert_btn.clicked.connect(self._on_convert_clicked)
        action_row.addWidget(self.convert_btn)
        root_layout.addLayout(action_row)

        footer_row = QHBoxLayout()
        footer_row.setContentsMargins(2, 2, 2, 0)
        self.copyright_label = QLabel("© Ivan Cherkez")
        self.copyright_label.setObjectName("MutedLabel")
        footer_row.addWidget(self.copyright_label)
        footer_row.addStretch()

        self.repo_link_label = QLabel('<a href="https://github.com/skysmoker">GitHub</a> | <a href="https://t.me/SkySmoker">@skysmoker</a>')
        self.repo_link_label.setTextFormat(Qt.TextFormat.RichText)
        self.repo_link_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.repo_link_label.setOpenExternalLinks(True)
        footer_row.addWidget(self.repo_link_label)
        root_layout.addLayout(footer_row)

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

        try:
            size_str = _format_file_size(path.stat().st_size)
        except OSError:
            size_str = "—"

        scale = int(self.scale_combo.currentData() or 100)
        if dims is not None:
            w, h = dims
            if scale >= 100:
                self.dims_label.setText(f"{w}×{h} → {w}×{h} · {size_str}")
            else:
                nw = max(1, round(w * scale / 100.0))
                nh = max(1, round(h * scale / 100.0))
                self.dims_label.setText(f"{w}×{h} → {nw}×{nh} ({scale}%) · {size_str}")
        else:
            self.dims_label.setText(f"Размер: — · {size_str}")

        fmt_key = str(self.format_combo.currentData() or "JPG")
        spec = SUPPORTED_FORMATS.get(fmt_key)
        if has_alpha and spec is not None and not spec.supports_alpha:
            self.alpha_hint_label.setText(
                f"Прозрачность есть: в {spec.key} альфа-канал ляжет на белый фон."
            )
            self.alpha_hint_label.show()
        else:
            self.alpha_hint_label.hide()

    def _apply_preset(self, format_key: str, scale_percent: int, quality: int | None) -> None:
        fmt_idx = self.format_combo.findData(format_key)
        if fmt_idx >= 0:
            self.format_combo.setCurrentIndex(fmt_idx)
        self._select_scale(scale_percent)
        if quality is not None:
            q_idx = self.quality_combo.findData(quality)
            if q_idx >= 0:
                self.quality_combo.setCurrentIndex(q_idx)
        self._refresh_inspector()

    def _on_preset_changed(self, index: int) -> None:
        preset = self.preset_combo.itemData(index)
        if isinstance(preset, tuple) and len(preset) == 3:
            fmt_key, scale_percent, quality = preset
            self._apply_preset(fmt_key, scale_percent, quality)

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
                font-size: 8.5pt;
            }}
            SnapScaleWindow {{
                background-color: {win_bg};
            }}
            QLabel#TitleLabel {{
                font-size: 13pt;
                font-weight: 700;
                color: {text_main};
            }}
            QLabel#SubtitleLabel, QLabel#StatusLabel, QLabel#MetaLabel, QLabel#MutedLabel {{
                color: {text_muted};
            }}
            QLabel#MetaLabel {{
                font-family: "Cascadia Mono", "Consolas", "Segoe UI Variable", "Segoe UI";
                font-size: 8pt;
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
                font-family: "Cascadia Mono", "Consolas", "Segoe UI Variable", "Segoe UI";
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
                color: {text_main};
                border: 1px solid {card_border};
                border-radius: 8px;
                padding: 4px 26px 4px 9px;
                min-height: 22px;
            }}
            QComboBox:hover {{
                border-color: #14b8a6;
            }}
            QComboBox::drop-down {{
                subcontrol-origin: padding;
                subcontrol-position: center right;
                width: 22px;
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
                font-family: "Cascadia Mono", "Consolas", "Segoe UI Variable", "Segoe UI";
                font-weight: 600;
            }}
            QProgressBar::chunk {{
                background-color: qlineargradient(
                    x1:0, y1:0, x2:1, y2:0,
                    stop:0 #0d9488, stop:1 #14b8a6
                );
                border-radius: 6px;
            }}

            QLabel#MonoCounterLabel {{
                font-family: "Cascadia Mono", "Consolas", "Segoe UI Variable", "Segoe UI";
                font-size: 8pt;
                font-weight: 600;
                color: {text_muted};
            }}
            QLabel#StageBadgeIdle, QLabel#StageBadgeActive, QLabel#StageBadgeOk, QLabel#StageBadgeWarn, QLabel#StageBadgeErr {{
                font-family: "Cascadia Mono", "Consolas", "Segoe UI Variable", "Segoe UI";
                font-size: 7.5pt;
                font-weight: 700;
                border-radius: 6px;
                padding: 1px 7px;
            }}
            QLabel#StageBadgeIdle {{
                background-color: {sec_bg};
                color: {text_muted};
            }}
            QLabel#StageBadgeActive {{
                background-color: {badge_bg};
                color: {badge_fg};
            }}
            QLabel#StageBadgeOk {{
                background-color: #dcfce7;
                color: #166534;
            }}
            QLabel#StageBadgeWarn {{
                background-color: {hint_bg};
                color: {hint_fg};
            }}
            QLabel#StageBadgeErr {{
                background-color: #fee2e2;
                color: #991b1b;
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

    def _settings_store(self) -> QSettings:
        base = os.environ.get("LOCALAPPDATA")
        directory = Path(base) / "SnapScale" if base else Path.home() / ".snapscale"
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return QSettings(str(directory / "settings.ini"), QSettings.Format.IniFormat)

    def _load_settings(self) -> None:
        """Восстанавливает формат, масштаб и режим вывода из прошлого запуска."""
        store = self._settings_store()
        geometry = store.value("window/geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)

        format_key = store.value("convert/format", "")
        if format_key:
            index = self.format_combo.findData(format_key)
            item = self.format_combo.model().item(index) if index >= 0 else None
            if item is not None and item.isEnabled():
                self.format_combo.setCurrentIndex(index)

        scale_value = store.value("convert/scale", 100)
        try:
            self._select_scale(int(scale_value))
        except (TypeError, ValueError):
            pass

        quality_value = store.value("convert/quality", None)
        if quality_value is not None:
            index = self.quality_combo.findData(int(quality_value))
            if index >= 0:
                self.quality_combo.setCurrentIndex(index)

        mode = store.value("output/mode", "source")
        index = self.output_mode_combo.findData(mode)
        if index >= 0:
            self.output_mode_combo.setCurrentIndex(index)

        custom_dir = store.value("output/dir", "")
        if custom_dir:
            self._custom_output_dir = Path(str(custom_dir))
        self._sync_output_dir_controls()

        self.include_subfolders_checkbox.setChecked(store.value("options/subfolders", True, type=bool))
        self.auto_open_folder_checkbox.setChecked(store.value("options/auto_open", False, type=bool))

    def _save_settings(self) -> None:
        store = self._settings_store()
        store.setValue("window/geometry", self.saveGeometry())
        store.setValue("convert/format", str(self.format_combo.currentData() or ""))
        store.setValue("convert/scale", int(self.scale_combo.currentData() or 100))
        store.setValue("convert/quality", self.quality_combo.currentData())
        store.setValue("output/mode", str(self.output_mode_combo.currentData() or "source"))
        store.setValue("output/dir", str(self._custom_output_dir) if self._custom_output_dir else "")
        store.setValue("options/subfolders", self.include_subfolders_checkbox.isChecked())
        store.setValue("options/auto_open", self.auto_open_folder_checkbox.isChecked())
        store.sync()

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
        if row < 0 or row >= len(self.files):
            return
        removed = self.files.pop(row)
        self._file_meta.pop(removed, None)
        with QSignalBlocker(self.file_list):
            taken = self.file_list.takeItem(row)
            del taken
            has_files = bool(self.files)
            self.file_list.setCurrentRow(min(row, len(self.files) - 1) if has_files else -1)
        if hasattr(self, "remove_btn"):
            self.remove_btn.setEnabled(has_files)
        if hasattr(self, "clear_btn"):
            self.clear_btn.setEnabled(has_files)
        self._update_count_badge()
        if hasattr(self, "step_counter_label"):
            self.step_counter_label.setText(f"0 / {len(self.files)}")
        self._set_stage_badge("Готов", "idle")
        self.status_label.setText(
            f"В очереди: {len(self.files)}"
            if has_files
            else "Очередь пуста — добавьте файлы или перетащите их в окно."
        )
        self._refresh_inspector()
        self.file_list.viewport().update()

    def _collect_input_files(self, raw_paths: list[str]) -> list[Path]:
        include_sub = self.include_subfolders_checkbox.isChecked()
        collected: list[Path] = []
        for raw in raw_paths:
            p = Path(raw)
            if not p.exists():
                continue
            if p.is_file():
                if not _is_converted_name(p):
                    collected.append(p)
            elif p.is_dir():
                entries = p.rglob("*") if include_sub else p.iterdir()
                for item in sorted(entries, key=lambda item: str(item).lower()):
                    if item.is_file() and not _is_converted_name(item):
                        collected.append(item)
        return collected

    def add_paths(self, raw_paths: list[str]) -> None:
        existing = {p.resolve() for p in self.files if p.exists()}
        added = 0
        for p in self._collect_input_files(raw_paths):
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
            self.remove_btn.setEnabled(True)
            self.clear_btn.setEnabled(True)
            if self.file_list.currentRow() < 0:
                self.file_list.setCurrentRow(0)
            self._update_count_badge()
            self.last_output_dir = self.files[-1].parent
            self.open_folder_btn.setEnabled(True)
            self.status_label.setText(f"В очереди: {len(self.files)}")
            self._refresh_inspector()
            self.file_list.viewport().update()

    def _on_add_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Выберите папку с изображениями", "")
        if folder:
            self.add_paths([folder])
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


    def _stop_preview_workers(self, wait_ms: int = 1000) -> None:
        workers = list(self.preview_workers)
        self.preview_workers.clear()
        for w in workers:
            try:
                w.preview_ready.disconnect(self._on_preview_ready)
            except (TypeError, RuntimeError):
                pass
            if w.isRunning():
                w.quit()
                w.wait(wait_ms)

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self._stop_preview_workers(wait_ms=1000)
        if self.worker is not None and self.worker.isRunning():
            self.worker.stop()
            self.worker.wait(5000)
        self._save_settings()
        super().closeEvent(event)

    def _on_clear_files(self) -> None:
        self._stop_preview_workers(wait_ms=300)
        self.files.clear()
        self._file_meta.clear()
        with QSignalBlocker(self.file_list):
            self.file_list.clear()
            self.file_list.setCurrentRow(-1)
        if hasattr(self, "remove_btn"):
            self.remove_btn.setEnabled(False)
        if hasattr(self, "clear_btn"):
            self.clear_btn.setEnabled(False)
        self._update_count_badge()
        if hasattr(self, "step_counter_label"):
            self.step_counter_label.setText("0 / 0")
        self._set_stage_badge("Очищено", "idle")
        self.progress_bar.setValue(0)
        self.status_label.setText("Очередь очищена.")
        self._refresh_inspector()
        self.file_list.viewport().update()

    def _on_open_folder(self) -> None:
        target_dir = self.last_output_dir or (self.files[-1].parent if self.files else None)
        if target_dir and target_dir.exists():
            os.startfile(str(target_dir))

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:  # type: ignore[override]
        self.file_list.set_drag_active(False)
        super().dragLeaveEvent(event)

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

        output_dir = self._resolve_output_dir()
        if self.output_mode_combo.currentData() == "custom" and output_dir is None:
            QMessageBox.warning(self, "SnapScale", "Выберите папку назначения или переключите режим на \"Рядом с исходником\".")
            self._set_controls_enabled(True)
            return

        self.worker = ConvertWorker(
            list(self.files),
            format_key,
            scale_percent,
            quality=quality,
            output_dir=output_dir,
        )
        self.worker.progress.connect(self._on_progress)
        self.worker.finished_batch.connect(self._on_finished_batch)
        self.worker.start()

    def _set_stage_badge(self, text_val: str, state: str) -> None:
        if not hasattr(self, "stage_badge"):
            return
        obj_map = {
            "active": "StageBadgeActive",
            "ok": "StageBadgeOk",
            "warn": "StageBadgeWarn",
            "err": "StageBadgeErr",
            "idle": "StageBadgeIdle",
        }
        self.stage_badge.setObjectName(obj_map.get(state, "StageBadgeIdle"))
        self.stage_badge.setText(text_val)
        self.stage_badge.style().unpolish(self.stage_badge)
        self.stage_badge.style().polish(self.stage_badge)

    def _on_progress(self, current: int, total: int, text: str) -> None:
        self.progress_bar.setMaximum(max(1, total))
        self.progress_bar.setValue(current)
        if hasattr(self, "step_counter_label"):
            self.step_counter_label.setText(f"{current} / {total}")
        self._set_stage_badge("В работе", "active")
        self.status_label.setText(text)

    def _on_finished_batch(self, results: list[ConversionResult]) -> None:
        self._set_controls_enabled(True)
        self.progress_bar.setValue(len(results))

        ok_items = [r for r in results if r.success and r.output is not None]
        fail_items = [r for r in results if not r.success]

        if ok_items:
            self.last_output_dir = ok_items[-1].output.parent
            self.open_folder_btn.setEnabled(True)

        if ok_items and self.auto_open_folder_checkbox.isChecked() and self.last_output_dir is not None:
            try:
                os.startfile(str(self.last_output_dir))
            except OSError:
                pass

        fmt_key = str(self.format_combo.currentData() or "")
        scale_val = self.scale_combo.currentData()
        self.summary_label.setText(
            f"Сводка: всего {len(results)}, успешно {len(ok_items)}, ошибок {len(fail_items)} "
            f"(формат: {fmt_key}, масштаб: {scale_val}%)."
        )
        self.summary_label.show()

        if hasattr(self, "step_counter_label"):
            self.step_counter_label.setText(f"{len(results)} / {len(results)}")
        if not fail_items:
            self._set_stage_badge("Успех", "ok")
            self.status_label.setText(f"Готово: {len(ok_items)} из {len(results)} успешно.")
            self.error_log_box.clear()
            self.error_log_box.hide()
            self.copy_log_btn.hide()
        else:
            self._set_stage_badge("Ошибка", "err" if not ok_items else "warn")
            self.status_label.setText(
                f"Готово: {len(ok_items)} из {len(results)}, ошибок: {len(fail_items)}."
            )
            log_lines = [
                f"[{idx}] {r.source.name} ({r.source}) — {r.message}"
                for idx, r in enumerate(fail_items, start=1)
            ]
            self.error_log_box.setPlainText("\n".join(log_lines))
            self.error_log_box.show()
            self.copy_log_btn.show()
            preview = "\n".join(f"{r.source.name}: {r.message}" for r in fail_items[:6])
            extra = f"\n...ещё {len(fail_items) - 6} (полный лог ниже в окне)" if len(fail_items) > 6 else ""
            QMessageBox.warning(
                self,
                "SnapScale — завершено с ошибками",
                f"Успешно: {len(ok_items)} из {len(results)}\n\n{preview}{extra}",
            )

    def _on_copy_error_log(self) -> None:
        text = self.error_log_box.toPlainText().strip()
        if not text:
            return
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)
            self.status_label.setText("Лог ошибок скопирован в буфер обмена.")

    def _resolve_output_dir(self) -> Path | None:
        if self.output_mode_combo.currentData() == "custom":
            return self._custom_output_dir
        return None

    def _sync_output_dir_controls(self) -> None:
        is_custom = self.output_mode_combo.currentData() == "custom"
        self.output_dir_label.setEnabled(is_custom)
        self.browse_output_btn.setEnabled(is_custom)
        if not is_custom:
            self.output_dir_label.setText("Рядом с исходным файлом")
        elif self._custom_output_dir is not None:
            self.output_dir_label.setText(str(self._custom_output_dir))
        else:
            self.output_dir_label.setText("Папка не выбрана")

    def _on_output_mode_changed(self, _index: int) -> None:
        self._sync_output_dir_controls()

    def _on_browse_output_dir(self) -> None:
        start_dir = str(self._custom_output_dir) if self._custom_output_dir else str(Path.home())
        selected = QFileDialog.getExistingDirectory(self, "Выберите папку для сохранения", start_dir)
        if selected:
            self._custom_output_dir = Path(selected)
            self._sync_output_dir_controls()

    def _set_controls_enabled(self, enabled: bool) -> None:
        self.add_btn.setEnabled(enabled)
        self.add_folder_btn.setEnabled(enabled)
        self.include_subfolders_checkbox.setEnabled(enabled)
        has_files = bool(self.files)
        self.clear_btn.setEnabled(enabled and has_files)
        if hasattr(self, "remove_btn"):
            self.remove_btn.setEnabled(enabled and has_files)
        self.format_combo.setEnabled(enabled)
        if hasattr(self, "preset_combo"):
            self.preset_combo.setEnabled(enabled)
        self.scale_combo.setEnabled(enabled)
        self.convert_btn.setEnabled(enabled)
        for btn in self._scale_buttons.values():
            btn.setEnabled(enabled)
        if self.last_output_dir is not None:
            self.open_folder_btn.setEnabled(enabled)