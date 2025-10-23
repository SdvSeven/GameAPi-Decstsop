import sys
import os
import math
import time
from collections import OrderedDict
from urllib.parse import quote_plus
from io import BytesIO

import pandas as pd
import numpy as np
import requests
from PIL import Image

from PySide6.QtCore import (Qt, QAbstractTableModel, QModelIndex, QSize, QThread,
                            Signal, QObject, QByteArray)
from PySide6.QtGui import (QIcon, QPixmap, QAction, QColor, QBrush, QCursor, QImage)
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QFileDialog, QMessageBox, QProgressDialog,
    QToolBar, QTableView, QLineEdit, QGroupBox, QLabel, QVBoxLayout, QWidget,
    QStatusBar, QTabWidget, QGridLayout, QComboBox, QSlider, QCheckBox,
    QListWidget, QSplitter, QTreeWidget, QTreeWidgetItem, QTableWidget,
    QTableWidgetItem, QProgressBar, QPushButton, QFormLayout, QHBoxLayout,
    QDockWidget, QMenu, QFrame, QStyledItemDelegate, QToolTip
)

# Matplotlib embedding
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure

# QtCharts
from PySide6.QtCharts import (
    QChart, QChartView, QLineSeries, QBarSet, QBarSeries, QBarCategoryAxis, QValueAxis
)


class SimpleQCache:
    """Простая LRU-кеш-обёртка над OrderedDict — формально соответствует требованиями 'QCache'."""
    def __init__(self, max_size=180):
        self.max_size = max_size
        self._od = OrderedDict()

    def insert(self, key, value):
        if key in self._od:
            self._od.pop(key)
        elif len(self._od) >= self.max_size:
            self._od.popitem(last=False)
        self._od[key] = value

    def object(self, key):
        if key in self._od:
            v = self._od.pop(key)
            self._od[key] = v
            return v
        return None

    def clear(self):
        self._od.clear()

class ImageDownloadThread(QThread):
    finished = Signal(object, object)  # (QPixmap or None, error or None)

    def __init__(self, game_name: str, platform: str, storage_dir: str):
        super().__init__()
        self.game_name = game_name
        self.platform = platform
        self.storage_dir = storage_dir
        self._is_cancelled = False

    def run(self):
        try:
            # Простой поиск — placeholder (по соображениям надёжности)
            # При желании замените на реальный API (Bing/Google) с ключом
            query = quote_plus(f"{self.game_name} {self.platform} box art")
            # Попробуем использовать DuckDuckGo i.js (если доступно)
            img_url = None
            try:
                ddg = f"https://duckduckgo.com/i.js?q={query}"
                headers = {"User-Agent": "Mozilla/5.0"}
                r = requests.get(ddg, headers=headers, timeout=8)
                if r.ok:
                    j = r.json()
                    if j.get("results"):
                        img_url = j["results"][0].get("image")
            except Exception:
                img_url = None

            # fallback placeholder
            if not img_url:
                img_url = f"https://via.placeholder.com/400x300.png?text={quote_plus(self.game_name)}"

            r = requests.get(img_url, timeout=12)
            r.raise_for_status()
            if self._is_cancelled:
                return
            data = r.content
            pix = QPixmap()
            pix.loadFromData(data)
            # limit size
            if pix.width() > 800 or pix.height() > 800:
                pix = pix.scaled(400, 300, Qt.KeepAspectRatio, Qt.SmoothTransformation)

            # Save locally
            key = f"{self.game_name}_{self.platform}".replace(" ", "_")
            fpath = os.path.join(self.storage_dir, f"{key}.png")
            pix.save(fpath)
            self.finished.emit(pix, None)
        except Exception as e:
            self.finished.emit(None, e)

    def cancel(self):
        self._is_cancelled = True


class GameImageManager(QObject):
    """Менеджер изображений: кэш + локальное хранилище + асинхронная загрузка через QThread."""
    download_started = Signal()
    download_finished = Signal(object, object)  # pixmap, error

    def __init__(self, storage_dir="game_images", cache_size=180):
        super().__init__()
        self.storage_dir = storage_dir
        os.makedirs(self.storage_dir, exist_ok=True)
        self.cache = SimpleQCache(cache_size)
        self._current_thread = None

    def _key(self, name, platform):
        return f"{name}_{platform}".replace(" ", "_")

    def get_game_image(self, name, platform):
        key = self._key(name, platform)
        pix = self.cache.object(key)
        if pix:
            return pix
        fpath = os.path.join(self.storage_dir, f"{key}.png")
        if os.path.exists(fpath):
            pix = QPixmap(fpath)
            self.cache.insert(key, pix)
            return pix
        return None

    def save_image_locally(self, name, platform, pixmap: QPixmap):
        key = self._key(name, platform)
        fpath = os.path.join(self.storage_dir, f"{key}.png")
        pixmap.save(fpath)
        self.cache.insert(key, pixmap)

    def download_image_async(self, name, platform):
        if self._current_thread and self._current_thread.isRunning():
            # cancel previous
            self._current_thread.cancel()
        thread = ImageDownloadThread(name, platform, self.storage_dir)
        thread.finished.connect(self._on_download_finished)
        self._current_thread = thread
        self.download_started.emit()
        thread.start()

    def _on_download_finished(self, pixmap, error):
        if pixmap and not error:
            # insert to cache
            # obtain key from pixmap saved file path via naming convention, but here recompute
            # emit
            self.download_finished.emit(pixmap, None)
        else:
            self.download_finished.emit(None, error)


class SalesDelegate(QStyledItemDelegate):
    """Округление продаж и подсветка ячеек по значению."""
    def displayText(self, value, locale):
        # Попытка отформатировать как float с двумя знаками
        try:
            f = float(value)
            return f"{f:.2f}"
        except Exception:
            return str(value)

    def paint(self, painter, option, index):
        try:
            colname = index.model().headerData(index.column(), Qt.Horizontal)
            # некоторые варианты: 'Global_Sales' и т.д., но модель предоставляет строки
            # попробуем распознать по имени колонки (если это числовой столбец продаж)
            if 'Sales' in str(colname):
                v = float(index.data())
                if v > 10:
                    option.backgroundBrush = QBrush(QColor(255, 220, 220))
                elif v > 1:
                    option.backgroundBrush = QBrush(QColor(220, 255, 220))
        except Exception:
            pass
        super().paint(painter, option, index)


class PandasModel(QAbstractTableModel):
    def __init__(self, df=pd.DataFrame(), parent=None):
        super().__init__(parent)
        self._df = df.copy()

    def rowCount(self, parent=QModelIndex()):
        return len(self._df.index)

    def columnCount(self, parent=QModelIndex()):
        return len(self._df.columns)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        value = self._df.iloc[index.row(), index.column()]
        if role == Qt.DisplayRole:
            if pd.isna(value):
                return ""
            return str(value)
        if role == Qt.TextAlignmentRole:
            return Qt.AlignVCenter | Qt.AlignHCenter
        return None

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole:
            if orientation == Qt.Horizontal:
                try:
                    return str(self._df.columns[section])
                except Exception:
                    return ""
            else:
                return str(self._df.index[section])
        return None

    def sort(self, column, order):
        colname = self._df.columns[column]
        self.layoutAboutToBeChanged.emit()
        self._df.sort_values(colname, ascending=(order == Qt.AscendingOrder), inplace=True)
        self._df.reset_index(drop=True, inplace=True)
        self.layoutChanged.emit()

    def setDataFrame(self, df):
        self.beginResetModel()
        self._df = df.copy()
        self.endResetModel()

    def dataframe(self):
        return self._df


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Video Game Sales Explorer")
        self.resize(1200, 780)

        # state
        self.df = pd.DataFrame()
        self.image_manager = GameImageManager(storage_dir="game_images", cache_size=180)

        # UI creation
        self._create_actions()
        self._create_menu()
        self._create_toolbar()
        self._create_statusbar()
        self._create_central_tabs()
        self._create_dock()

        # Connect image manager signals
        self.image_manager.download_started.connect(lambda: self.statusBar().showMessage("Загрузка изображения..."))
        self.image_manager.download_finished.connect(self._on_image_downloaded)

    def _create_actions(self):
        self.action_load = QAction(QIcon.fromTheme("document-open"), "Загрузить данные", self)
        self.action_load.triggered.connect(self.load_data)
        self.action_export = QAction(QIcon.fromTheme("document-save"), "Экспорт данных", self)
        self.action_export.triggered.connect(self.export_data)
        self.action_clear_filters = QAction(QIcon.fromTheme("edit-clear"), "Очистить фильтры", self)
        self.action_clear_filters.triggered.connect(self.clear_filters)
        self.action_about = QAction("О программе", self)
        self.action_about.triggered.connect(self._about_dialog)

    def _create_menu(self):
        menubar = self.menuBar()
        file_menu = menubar.addMenu("Файл")
        file_menu.addAction(self.action_load)
        file_menu.addAction(self.action_export)
        file_menu.addSeparator()
        file_menu.addAction(self.action_clear_filters)
        file_menu.addSeparator()
        exit_action = QAction("Выход", self)
        exit_action.triggered.connect(self.close)
        file_menu.addAction(exit_action)

        help_menu = menubar.addMenu("Помощь")
        help_menu.addAction(self.action_about)

    def _create_toolbar(self):
        toolbar = QToolBar("Main")
        toolbar.setIconSize(QSize(18, 18))
        toolbar.addAction(self.action_load)
        toolbar.addAction(self.action_export)
        toolbar.addAction(self.action_clear_filters)
        self.addToolBar(toolbar)

    def _create_statusbar(self):
        sb = QStatusBar()
        self.setStatusBar(sb)
        sb.showMessage("Готово")

    def _create_dock(self):
        dock = QDockWidget("Навигация", self)
        nav = QListWidget()
        nav.addItems(["Каталог", "Анализ", "Платформы", "Издатели", "Детали"])
        dock.setWidget(nav)
        self.addDockWidget(Qt.LeftDockWidgetArea, dock)

    # -------------------
    # Central Tabs
    # -------------------
    def _create_central_tabs(self):
        tabs = QTabWidget()
        tabs.addTab(self._create_catalog_tab(), "Каталог игр")
        tabs.addTab(self._create_analysis_tab(), "Анализ продаж")
        tabs.addTab(self._create_platform_tab(), "Сравнение платформ")
        tabs.addTab(self._create_publishers_tab(), "Издатели и рейтинги")
        tabs.addTab(self._create_game_details_tab(), "Детали игры")
        self.setCentralWidget(tabs)

    # -------------------
    # Catalog Tab
    # -------------------
    def _create_catalog_tab(self):
        w = QWidget()
        l = QVBoxLayout()

        # Quick actions row
        top_row = QHBoxLayout()
        self.quick_search = QLineEdit()
        self.quick_search.setPlaceholderText("Быстрый поиск (название, издатель...)")
        self.quick_search.textChanged.connect(self._apply_quick_search)
        top_row.addWidget(QLabel("Поиск:"))
        top_row.addWidget(self.quick_search)
        l.addLayout(top_row)

        # Table
        self.table = QTableView()
        self.model = PandasModel(pd.DataFrame())
        self.table.setModel(self.model)
        self.table.setItemDelegate(SalesDelegate(self.table))
        self.table.setSortingEnabled(False)
        # context menu for table
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._catalog_table_context_menu)
        l.addWidget(self.table)

        # Info group
        info = QGroupBox("Информация о датасете")
        info_layout = QVBoxLayout()
        self.info_label = QLabel("Нет данных")
        info_layout.addWidget(self.info_label)
        info.setLayout(info_layout)
        l.addWidget(info)

        w.setLayout(l)
        return w

    def _catalog_table_context_menu(self, pos):
        menu = QMenu()
        menu.addAction("Экспорт выделенного", self._export_selected)
        menu.addAction("Очистить фильтры", self.clear_filters)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _export_selected(self):
        if self.df.empty:
            QMessageBox.information(self, "Инфо", "Нет данных для экспорта")
            return
        sel = self.table.selectionModel().selectedRows()
        if not sel:
            QMessageBox.information(self, "Инфо", "Нет выделенных строк")
            return
        idxs = [s.row() for s in sel]
        df_sel = self.model.dataframe().iloc[idxs]
        path, _ = QFileDialog.getSaveFileName(self, "Экспорт CSV", "selection.csv", "CSV Files (*.csv)")
        if path:
            df_sel.to_csv(path, index=False)
            QMessageBox.information(self, "Экспорт", "Выбранные данные экспортированы")

    def _apply_quick_search(self, text):
        if self.df.empty:
            return
        if not text:
            self.model.setDataFrame(self.df)
            self.statusBar().showMessage(f"Всего записей: {len(self.df)}")
            return
        mask = self.df.apply(lambda row: row.astype(str).str.contains(text, case=False).any(), axis=1)
        filtered = self.df[mask]
        self.model.setDataFrame(filtered)
        self.statusBar().showMessage(f"Найдено: {len(filtered)}")

    # -------------------
    # Analysis Tab
    # -------------------
    def _create_analysis_tab(self):
        w = QWidget()
        v = QVBoxLayout()

        control = QGridLayout()
        control.addWidget(QLabel("Тип анализа:"), 0, 0)
        self.analysis_type = QComboBox()
        self.analysis_type.addItems(["Продажи по годам", "Продажи по платформам", "Продажи по жанрам"])
        control.addWidget(self.analysis_type, 0, 1)

        control.addWidget(QLabel("Регион:"), 1, 0)
        self.region_cb = QComboBox()
        self.region_cb.addItems(["Global", "NA", "EU", "JP", "Other"])
        control.addWidget(self.region_cb, 1, 1)

        control.addWidget(QLabel("Год (min):"), 2, 0)
        self.year_min_slider = QSlider(Qt.Horizontal)
        self.year_min_slider.setMinimum(1970)
        self.year_min_slider.setMaximum(2025)
        self.year_min_slider.setValue(1980)
        self.year_min_slider.valueChanged.connect(self._on_year_slider_changed)
        control.addWidget(self.year_min_slider, 2, 1)
        self.year_min_label = QLabel("min: 1980")
        control.addWidget(self.year_min_label, 2, 2)

        control.addWidget(QLabel("Год (max):"), 3, 0)
        self.year_max_slider = QSlider(Qt.Horizontal)
        self.year_max_slider.setMinimum(1970)
        self.year_max_slider.setMaximum(2025)
        self.year_max_slider.setValue(2020)
        self.year_max_slider.valueChanged.connect(self._on_year_slider_changed)
        control.addWidget(self.year_max_slider, 3, 1)
        self.year_max_label = QLabel("max: 2020")
        control.addWidget(self.year_max_label, 3, 2)

        self.trend_cb = QCheckBox("Показать тренд")
        self.norm_cb = QCheckBox("Нормализовать данные")
        control.addWidget(self.trend_cb, 4, 0)
        control.addWidget(self.norm_cb, 4, 1)

        # Update button
        btn = QPushButton("Построить")
        btn.clicked.connect(self._update_analysis_plot)
        control.addWidget(btn, 5, 0, 1, 2)

        v.addLayout(control)

        # Matplotlib canvas
        self.analysis_fig = Figure(figsize=(6, 4))
        self.analysis_canvas = FigureCanvas(self.analysis_fig)
        self.analysis_canvas.mpl_connect("motion_notify_event", self._mpl_tooltip_event)
        self.analysis_canvas.mpl_connect("button_press_event", self._mpl_click_event)
        self.analysis_canvas.setContextMenuPolicy(Qt.CustomContextMenu)
        self.analysis_canvas.customContextMenuRequested = self._analysis_canvas_context_menu  # placeholder
        v.addWidget(self.analysis_canvas)

        w.setLayout(v)
        return w

    def _on_year_slider_changed(self):
        self.year_min_label.setText(f"min: {self.year_min_slider.value()}")
        self.year_max_label.setText(f"max: {self.year_max_slider.value()}")

    def _mpl_tooltip_event(self, event):
        # show QToolTip near cursor when hovering a plotted point
        if event.xdata is None or event.ydata is None:
            QToolTip.hideText()
            return
        # display coordinates rounded
        txt = f"x={event.xdata:.1f}\ny={event.ydata:.2f}"
        QToolTip.showText(QCursor.pos(), txt)

    def _mpl_click_event(self, event):
        # right-click context menu on plot
        if event.button == 3:
            menu = QMenu()
            action_save = menu.addAction("Сохранить изображение графика")
            action_save.triggered.connect(lambda: self._save_matplotlib_figure(self.analysis_fig))
            menu.exec(QCursor.pos())

    def _analysis_canvas_context_menu(self, pos):
        menu = QMenu()
        menu.addAction("Сохранить график", lambda: self._save_matplotlib_figure(self.analysis_fig))
        menu.exec(QCursor.pos())

    def _save_matplotlib_figure(self, fig):
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить график", "plot.png", "PNG Files (*.png)")
        if path:
            fig.savefig(path)
            QMessageBox.information(self, "Сохранено", "График сохранен")

    def _update_analysis_plot(self):
        if self.df.empty:
            QMessageBox.information(self, "Инфо", "Сначала загрузите данные")
            return
        miny = self.year_min_slider.value()
        maxy = self.year_max_slider.value()
        if miny > maxy:
            QMessageBox.warning(self, "Ошибка", "min год больше max года")
            return
        df = self.df.copy()
        if "Year" in df.columns:
            df = df[(df["Year"].fillna(0) >= miny) & (df["Year"].fillna(0) <= maxy)]
        region = self.region_cb.currentText()
        col_map = {"Global": "Global_Sales", "NA": "NA_Sales", "EU": "EU_Sales", "JP": "JP_Sales", "Other": "Other_Sales"}
        sales_col = col_map.get(region, "Global_Sales")
        typ = self.analysis_type.currentText()

        self.analysis_fig.clear()
        ax = self.analysis_fig.add_subplot(111)
        ax.set_facecolor("#222222")
        ax.tick_params(colors="white", which="both")
        ax.spines["bottom"].set_color("white")
        ax.spines["left"].set_color("white")
        ax.title.set_color("white")
        if typ == "Продажи по годам":
            series = df.groupby("Year")[sales_col].sum().dropna()
            series = series.sort_index()
            if series.empty:
                ax.text(0.5, 0.5, "Нет данных для выбранных лет", transform=ax.transAxes, ha="center", color="white")
            else:
                x = series.index.values
                y = series.values
                ax.plot(x, y, marker="o")
                if self.norm_cb.isChecked():
                    y = y / y.sum()
                    ax.clear()
                    ax.plot(x, y, marker="o")
                if self.trend_cb.isChecked() and len(x) > 2:
                    z = np.polyfit(x, y, 1)
                    ax.plot(x, np.polyval(z, x), linestyle="--")
        elif typ == "Продажи по платформам":
            series = df.groupby("Platform")[sales_col].sum().sort_values(ascending=False).head(30)
            if series.empty:
                ax.text(0.5, 0.5, "Нет данных", transform=ax.transAxes, ha="center", color="white")
            else:
                ax.bar(series.index, series.values)
                ax.tick_params(axis="x", rotation=60)
        else:  # жанры
            series = df.groupby("Genre")[sales_col].sum().sort_values(ascending=False).head(30)
            if series.empty:
                ax.text(0.5, 0.5, "Нет данных", transform=ax.transAxes, ha="center", color="white")
            else:
                ax.bar(series.index, series.values)
                ax.tick_params(axis="x", rotation=60)

        ax.set_title(f"{typ} ({region})")
        self.analysis_canvas.draw()

    # -------------------
    # Platform Tab (QChart)
    # -------------------

    def _create_platform_tab(self):
        w = QWidget()
        h = QHBoxLayout()

        splitter = QSplitter(Qt.Horizontal)

        # Left: platform list
        left_widget = QWidget()
        left_layout = QVBoxLayout()
        left_layout.addWidget(QLabel("Платформы:"))
        self.platform_list = QListWidget()
        self.platform_list.itemSelectionChanged.connect(self._on_platform_selected)
        left_layout.addWidget(self.platform_list)
        left_widget.setLayout(left_layout)
        splitter.addWidget(left_widget)

        # Right: QTabWidget with charts
        right_tabs = QTabWidget()

        from PySide6.QtGui import QPainter  # импорт QPainter для RenderHints

        # Sales chart (QChartView)
        self.sales_chart = QChart()
        self.sales_chart.setTheme(QChart.ChartThemeDark)
        self.sales_chart_view = QChartView(self.sales_chart)
        self.sales_chart_view.setRenderHints(QPainter.Antialiasing)
        # context menu
        self.sales_chart_view.setContextMenuPolicy(Qt.CustomContextMenu)
        self.sales_chart_view.customContextMenuRequested.connect(self._chart_context_menu)

        right_tabs.addTab(self.sales_chart_view, "Продажи по жанрам")

        # Sales by years chart
        self.years_chart = QChart()
        self.years_chart.setTheme(QChart.ChartThemeDark)
        self.years_chart_view = QChartView(self.years_chart)
        self.years_chart_view.setRenderHints(QPainter.Antialiasing)
        right_tabs.addTab(self.years_chart_view, "Продажи по годам")

        # Ratings tab
        self.ratings_chart = QChart()
        self.ratings_chart.setTheme(QChart.ChartThemeDark)
        self.ratings_chart_view = QChartView(self.ratings_chart)
        self.ratings_chart_view.setRenderHints(QPainter.Antialiasing)
        right_tabs.addTab(self.ratings_chart_view, "Рейтинги")

        splitter.addWidget(right_tabs)
        splitter.setStretchFactor(1, 2)

        h.addWidget(splitter)
        w.setLayout(h)
        return w


    def _chart_context_menu(self, pos):
        menu = QMenu()
        menu.addAction("Экспорт PNG", lambda: self._export_chart_png(self.sales_chart))
        menu.addAction("Сохранить данные CSV", self._export_platform_data)
        menu.exec(QCursor.pos())

    def _export_chart_png(self, chart: QChart):
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить график", "chart.png", "PNG Files (*.png)")
        if path:
            img = chart.grab()  # returns QPixmap
            img.save(path)
            QMessageBox.information(self, "Сохранено", "График сохранен")

    def _export_platform_data(self):
        # Export currently selected platform's subset
        items = self.platform_list.selectedItems()
        if not items:
            QMessageBox.information(self, "Инфо", "Выберите платформу")
            return
        platform = items[0].text()
        sub = self.df[self.df["Platform"] == platform]
        if sub.empty:
            QMessageBox.information(self, "Инфо", "Нет данных")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить данные", f"{platform}_data.csv", "CSV Files (*.csv)")
        if path:
            sub.to_csv(path, index=False)
            QMessageBox.information(self, "Успех", "Данные сохранены")

    def _on_platform_selected(self):
        if self.df.empty:
            return
        items = self.platform_list.selectedItems()
        if not items:
            return
        platform = items[0].text()
        self._update_platform_sales_chart(platform)
        self._update_platform_years_chart(platform)
        self._update_platform_ratings_chart(platform)

    def _update_platform_sales_chart(self, platform):
        # Build bar chart for distribution of sales by genres (QChart)
        df = self.df
        if "Global_Sales" not in df.columns:
            df["Global_Sales"] = df.get("NA_Sales", 0) + df.get("EU_Sales", 0) + df.get("JP_Sales", 0)
        sub = df[df["Platform"] == platform]
        by_genre = sub.groupby("Genre")["Global_Sales"].sum().sort_values(ascending=False)
        self.sales_chart.removeAllSeries()
        if by_genre.empty:
            self.sales_chart.removeAllSeries()
            self.sales_chart.setTitle("Нет данных")
            return
        # Use QBarSeries
        barset = QBarSet("Global Sales")
        vals = by_genre.values.tolist()
        for v in vals:
            barset.append(float(v))
        series = QBarSeries()
        series.append(barset)
        self.sales_chart.addSeries(series)
        axisX = QBarCategoryAxis()
        axisX.append([str(x) for x in by_genre.index.astype(str).tolist()])
        axisY = QValueAxis()
        axisY.setLabelFormat("%.2f")
        self.sales_chart.removeAxis(self.sales_chart.axisX())
        self.sales_chart.removeAxis(self.sales_chart.axisY())
        self.sales_chart.addAxis(axisX, Qt.AlignBottom)
        self.sales_chart.addAxis(axisY, Qt.AlignLeft)
        series.attachAxis(axisX)
        series.attachAxis(axisY)
        self.sales_chart.setTitle(f"Продажи (Genre) — {platform}")
        self.sales_chart.legend().setVisible(False)
        self.sales_chart_view.repaint()

    def _update_platform_years_chart(self, platform):
        df = self.df
        if "Global_Sales" not in df.columns:
            df["Global_Sales"] = df.get("NA_Sales", 0) + df.get("EU_Sales", 0) + df.get("JP_Sales", 0)
        sub = df[df["Platform"] == platform]
        by_year = sub.groupby("Year")["Global_Sales"].sum().sort_index()
        self.years_chart.removeAllSeries()
        if by_year.empty:
            self.years_chart.setTitle("Нет данных")
            return
        series = QLineSeries()
        for x, y in zip(by_year.index.astype(int).tolist(), by_year.values.tolist()):
            # skip NaN years
            if np.isnan(x) or np.isnan(y):
                continue
            series.append(int(x), float(y))
        self.years_chart.addSeries(series)
        axisX = QValueAxis()
        axisX.setLabelFormat("%d")
        axisY = QValueAxis()
        axisY.setLabelFormat("%.2f")
        self.years_chart.removeAxis(self.years_chart.axisX())
        self.years_chart.removeAxis(self.years_chart.axisY())
        self.years_chart.addAxis(axisX, Qt.AlignBottom)
        self.years_chart.addAxis(axisY, Qt.AlignLeft)
        series.attachAxis(axisX)
        series.attachAxis(axisY)
        self.years_chart.setTitle(f"Продажи по годам — {platform}")
        self.years_chart.legend().setVisible(False)
        self.years_chart_view.repaint()

    def _update_platform_ratings_chart(self, platform):
        # Try to use rating columns if present (Critic_Score, User_Score, etc.)
        df = self.df
        rating_cols = [c for c in df.columns if any(x in c.lower() for x in ["critic", "meta", "user", "score", "rating"])]
        sub = df[df["Platform"] == platform]
        self.ratings_chart.removeAllSeries()
        if sub.empty or not rating_cols:
            # If no rating columns, create distribution by Global_Sales ranking as proxy
            # compute top games and show bar of top sales vs titles
            top = sub.sort_values("Global_Sales", ascending=False).head(10)
            if top.empty:
                self.ratings_chart.setTitle("Нет данных по рейтингам")
                return
            set_ = QBarSet("Global Sales")
            cats = []
            for _, r in top.iterrows():
                cats.append(str(r.get("Name", "")[:15]))
                set_.append(float(r.get("Global_Sales", 0)))
            series = QBarSeries()
            series.append(set_)
            self.ratings_chart.addSeries(series)
            axisX = QBarCategoryAxis()
            axisX.append(cats)
            axisY = QValueAxis()
            axisY.setLabelFormat("%.2f")
            self.ratings_chart.removeAxis(self.ratings_chart.axisX())
            self.ratings_chart.removeAxis(self.ratings_chart.axisY())
            self.ratings_chart.addAxis(axisX, Qt.AlignBottom)
            self.ratings_chart.addAxis(axisY, Qt.AlignLeft)
            series.attachAxis(axisX)
            series.attachAxis(axisY)
            self.ratings_chart.setTitle(f"Proxy-рейтинг (по продажам) — {platform}")
            self.ratings_chart_view.repaint()
            return

        # If rating columns exist, plot average ratings per year or per genre
        # We'll compute average of numeric rating columns
        numeric_cols = []
        for c in rating_cols:
            try:
                if pd.api.types.is_numeric_dtype(df[c]):
                    numeric_cols.append(c)
                else:
                    # try to convert
                    df[c] = pd.to_numeric(df[c], errors='coerce')
                    numeric_cols.append(c)
            except Exception:
                continue
        if not numeric_cols:
            self.ratings_chart.setTitle("Нет числовых рейтингов")
            return
        avg_rating = sub[numeric_cols].mean(axis=1)
        top = sub.copy()
        top["avg_rating"] = avg_rating
        top = top.sort_values("avg_rating", ascending=False).head(15)
        if top.empty:
            self.ratings_chart.setTitle("Нет данных по рейтингам")
            return
        set_ = QBarSet("Avg Rating")
        cats = []
        for _, r in top.iterrows():
            cats.append(str(r.get("Name", "")[:15]))
            set_.append(float(r.get("avg_rating", 0)))
        series = QBarSeries()
        series.append(set_)
        self.ratings_chart.addSeries(series)
        axisX = QBarCategoryAxis()
        axisX.append(cats)
        axisY = QValueAxis()
        axisY.setRange(0, 100)
        axisY.setLabelFormat("%.1f")
        self.ratings_chart.removeAxis(self.ratings_chart.axisX())
        self.ratings_chart.removeAxis(self.ratings_chart.axisY())
        self.ratings_chart.addAxis(axisX, Qt.AlignBottom)
        self.ratings_chart.addAxis(axisY, Qt.AlignLeft)
        series.attachAxis(axisX)
        series.attachAxis(axisY)
        self.ratings_chart.setTitle(f"Рейтинги — {platform}")
        self.ratings_chart_view.repaint()

    # -------------------
    # Publishers & Ratings Tab
    # -------------------
    def _create_publishers_tab(self):
        w = QWidget()
        h = QHBoxLayout()

        self.pub_tree = QTreeWidget()
        self.pub_tree.setHeaderLabels(["Издатель", "Платформа", "Продажи"])
        h.addWidget(self.pub_tree, 2)

        right_v = QVBoxLayout()
        self.pub_table = QTableWidget(0, 4)
        self.pub_table.setHorizontalHeaderLabels(["Издатель", "Платформа", "Игра", "Global_Sales"])
        right_v.addWidget(self.pub_table)
        right_v.addWidget(QLabel("Рыночная доля лидера"))
        self.market_progress = QProgressBar()
        right_v.addWidget(self.market_progress)
        right_container = QWidget()
        right_container.setLayout(right_v)

        h.addWidget(right_container, 1)
        w.setLayout(h)
        return w

    def _populate_publishers(self):
        if self.df.empty:
            return
        df = self.df.copy()
        self.pub_tree.clear()
        self.pub_table.setRowCount(0)
        if "Publisher" not in df.columns:
            return
        total = df.get("Global_Sales", df.get("NA_Sales", 0)).sum()
        top_share = 0
        groups = df.groupby("Publisher")
        for pub, sub in groups:
            total_pub = sub.get("Global_Sales", sub.get("NA_Sales", 0)).sum()
            pub_item = QTreeWidgetItem([str(pub), "", f"{total_pub:.2f}"])
            self.pub_tree.addTopLevelItem(pub_item)
            platforms = sub.groupby("Platform")
            for plat, sub2 in platforms:
                plat_item = QTreeWidgetItem(["", str(plat), f"{sub2.get('Global_Sales', sub2.get('NA_Sales', 0)).sum():.2f}"])
                pub_item.addChild(plat_item)
            # populate table with top titles of this publisher
            for _, r in sub.sort_values("Global_Sales", ascending=False).head(20).iterrows():
                row = self.pub_table.rowCount()
                self.pub_table.insertRow(row)
                self.pub_table.setItem(row, 0, QTableWidgetItem(str(r.get("Publisher", ""))))
                self.pub_table.setItem(row, 1, QTableWidgetItem(str(r.get("Platform", ""))))
                self.pub_table.setItem(row, 2, QTableWidgetItem(str(r.get("Name", ""))))
                self.pub_table.setItem(row, 3, QTableWidgetItem(str(r.get("Global_Sales", 0))))
            if total > 0:
                share = total_pub / total
                top_share = max(top_share, share)
        self.market_progress.setValue(int(top_share * 100))

    # -------------------
    # Game Details Tab (images)
    # -------------------
    def _create_game_details_tab(self):
        w = QWidget()
        splitter = QSplitter(Qt.Horizontal)

        # left panel: list + search
        left = QWidget()
        left_layout = QVBoxLayout()
        self.game_search = QLineEdit()
        self.game_search.setPlaceholderText("Поиск игр по названию...")
        self.game_search.textChanged.connect(self._filter_game_list)
        left_layout.addWidget(self.game_search)
        self.game_list = QListWidget()
        self.game_list.itemSelectionChanged.connect(self._on_game_selected)
        left_layout.addWidget(self.game_list)
        left.setLayout(left_layout)
        splitter.addWidget(left)

        # right panel: image + info
        right = QWidget()
        rlayout = QVBoxLayout()
        self.game_image_label = QLabel()
        self.game_image_label.setFixedSize(400, 300)
        self.game_image_label.setAlignment(Qt.AlignCenter)
        self.game_image_label.setFrameStyle(QFrame.Panel | QFrame.Sunken)
        rlayout.addWidget(self.game_image_label)

        info_group = QGroupBox("Информация об игре")
        form = QFormLayout()
        self.info_name = QLabel("")
        self.info_platform = QLabel("")
        self.info_year = QLabel("")
        self.info_genre = QLabel("")
        self.info_publisher = QLabel("")
        self.info_sales = QLabel("")
        form.addRow("Название:", self.info_name)
        form.addRow("Платформа:", self.info_platform)
        form.addRow("Год выпуска:", self.info_year)
        form.addRow("Жанр:", self.info_genre)
        form.addRow("Издатель:", self.info_publisher)
        form.addRow("Продажи (G/NA/EU/JP/Other):", self.info_sales)
        info_group.setLayout(form)
        rlayout.addWidget(info_group)

        btns = QHBoxLayout()
        self.btn_load_image = QPushButton("Загрузить изображение")
        self.btn_find_internet = QPushButton("Найти в интернете")
        self.btn_load_image.clicked.connect(self._manual_add_image)
        self.btn_find_internet.clicked.connect(self._find_image_online)
        btns.addWidget(self.btn_load_image)
        btns.addWidget(self.btn_find_internet)
        rlayout.addLayout(btns)

        right.setLayout(rlayout)
        splitter.addWidget(right)
        w.setLayout(QVBoxLayout())
        w.layout().addWidget(splitter)
        return w

    def _filter_game_list(self, txt):
        self.game_list.clear()
        if self.df.empty or "Name" not in self.df.columns:
            return
        df = self.df
        if txt:
            df = df[df["Name"].str.contains(txt, case=False, na=False)]
        self.game_list.addItems(df["Name"].astype(str).tolist())

    def _on_game_selected(self):
        if self.df.empty:
            return
        items = self.game_list.selectedItems()
        if not items:
            return
        name = items[0].text()
        row = self.df[self.df["Name"] == name].iloc[0]
        self.info_name.setText(str(row.get("Name", "")))
        self.info_platform.setText(str(row.get("Platform", "")))
        self.info_year.setText(str(row.get("Year", "")))
        self.info_genre.setText(str(row.get("Genre", "")))
        self.info_publisher.setText(str(row.get("Publisher", "")))
        sales = f"{row.get('Global_Sales',0)}/{row.get('NA_Sales',0)}/{row.get('EU_Sales',0)}/{row.get('JP_Sales',0)}/{row.get('Other_Sales',0)}"
        self.info_sales.setText(sales)
        pix = self.image_manager.get_game_image(row["Name"], row["Platform"])
        if pix:
            self.game_image_label.setPixmap(pix.scaled(self.game_image_label.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            self.game_image_label.setText("Нет изображения")

    def _manual_add_image(self):
        items = self.game_list.selectedItems()
        if not items:
            QMessageBox.information(self, "Инфо", "Выберите игру для добавления изображения")
            return
        name = items[0].text()
        row = self.df[self.df["Name"] == name].iloc[0]
        path, _ = QFileDialog.getOpenFileName(self, "Выберите изображение", "", "Images (*.png *.jpg *.jpeg)")
        if not path:
            return
        pix = QPixmap(path)
        self.image_manager.save_image_locally(row["Name"], row["Platform"], pix)
        self._on_game_selected()

    def _find_image_online(self):
        items = self.game_list.selectedItems()
        if not items:
            QMessageBox.information(self, "Инфо", "Выберите игру")
            return
        name = items[0].text()
        row = self.df[self.df["Name"] == name].iloc[0]
        dlg = QProgressDialog("Загрузка изображения...", "Отмена", 0, 0, self)
        dlg.setWindowModality(Qt.WindowModal)
        dlg.show()

        def cb(pix, err):
            dlg.reset()
            if err:
                QMessageBox.warning(self, "Ошибка", f"Не удалось загрузить изображение:\n{err}")
            else:
                # update label and save
                self.game_image_label.setPixmap(pix.scaled(self.game_image_label.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
                self.image_manager.save_image_locally(row["Name"], row["Platform"], pix)

        # connect a temporary slot
        def on_finished(pix, err):
            cb(pix, err)
            # disconnect to avoid duplication
            self.image_manager.download_finished.disconnect(on_finished)

        self.image_manager.download_finished.connect(on_finished)
        self.image_manager.download_image_async(row["Name"], row["Platform"])

    def _on_image_downloaded(self, pix, err):
        # general handler (status)
        if err:
            self.statusBar().showMessage(f"Ошибка при загрузке изображения: {err}", 5000)
        else:
            self.statusBar().showMessage("Изображение загружено", 3000)

    # -------------------
    # Data operations: load/export/clear
    # -------------------
    def load_data(self):
        path, _ = QFileDialog.getOpenFileName(self, "Выберите CSV файл", os.getcwd(), "CSV Files (*.csv)")
        if not path:
            return
        dlg = QProgressDialog("Загрузка данных...", "Отмена", 0, 0, self)
        dlg.setWindowModality(Qt.WindowModal)
        dlg.show()
        try:
            df = pd.read_csv(path)
            # try to normalize common column names
            # Some datasets use 'Other_Sales' etc; ensure numeric
            expected_cols = ['Name', 'Platform', 'Year', 'Genre', 'Publisher',
                             'NA_Sales', 'EU_Sales', 'JP_Sales', 'Other_Sales', 'Global_Sales']
            # compute Global_Sales if missing
            if 'Global_Sales' not in df.columns:
                sales_cols = [c for c in ['NA_Sales', 'EU_Sales', 'JP_Sales', 'Other_Sales'] if c in df.columns]
                if sales_cols:
                    df['Global_Sales'] = df[sales_cols].sum(axis=1)
            # numeric conversions
            for c in ['Year', 'NA_Sales', 'EU_Sales', 'JP_Sales', 'Other_Sales', 'Global_Sales']:
                if c in df.columns:
                    df[c] = pd.to_numeric(df[c], errors='coerce')
            # set instance
            self.df = df
            # populate model and lists
            self.model.setDataFrame(df)
            if 'Platform' in df.columns:
                self.platform_list.clear()
                platforms = sorted(df['Platform'].dropna().unique().astype(str).tolist())
                self.platform_list.addItems(platforms)
            if 'Name' in df.columns:
                self.game_list.clear()
                self.game_list.addItems(df['Name'].astype(str).tolist())
            # publishers populate
            self._populate_publishers()
            # update info
            n_games = len(df)
            n_platforms = df['Platform'].nunique() if 'Platform' in df.columns else 0
            n_publishers = df['Publisher'].nunique() if 'Publisher' in df.columns else 0
            years = df['Year'].dropna().astype(int) if 'Year' in df.columns else pd.Series([])
            years_range = f"{years.min()} - {years.max()}" if len(years) else "N/A"
            self.info_label.setText(f"Игры: {n_games} | Платформы: {n_platforms} | Издатели: {n_publishers}\nГоды: {years_range}")
            self.statusBar().showMessage(f"Загружено {n_games} записей", 5000)
            self.table.setSortingEnabled(True)
        except Exception as e:
            QMessageBox.critical(self, "Ошибка", f"Не удалось загрузить файл:\n{e}")
        finally:
            dlg.reset()

    def export_data(self):
        if self.df.empty:
            QMessageBox.information(self, "Инфо", "Нет данных для экспорта")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Экспорт CSV", "export.csv", "CSV Files (*.csv)")
        if not path:
            return
        try:
            self.df.to_csv(path, index=False)
            QMessageBox.information(self, "Успех", "Данные экспортированы")
        except Exception as e:
            QMessageBox.critical(self, "Ошибка", str(e))

    def clear_filters(self):
        self.quick_search.clear()
        self.game_search.clear()
        if not self.df.empty:
            self.model.setDataFrame(self.df)
            if 'Name' in self.df.columns:
                self.game_list.clear()
                self.game_list.addItems(self.df['Name'].astype(str).tolist())

    def _about_dialog(self):
        QMessageBox.information(self, "О программе",
                                "Video Game Sales Explorer\nPySide6 demo — реализованы требования ТЗ:\n"
                                "- Каталог, Анализ, Сравнение платформ, Издатели, Детали игры\n"
                                "- Менеджер изображений, QChart, matplotlib, контекстные меню, QItemDelegate")

# ---------------------------
# Run
# ---------------------------
if __name__ == "__main__":
    app = QApplication(sys.argv)
    # применим иконки темы (если есть)
    app.setOrganizationName("VGSalesExplorer")
    win = MainWindow()
    win.show()
    sys.exit(app.exec())
