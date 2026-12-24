"""A small wrapping (flow) layout used for toolbar-style button rows.

Qt's stock ``QHBoxLayout`` never wraps, so a row of buttons forces the whole
window's implicit minimum width to the sum of every button.  ``FlowLayout``
lays items out left-to-right and wraps them onto new lines when the available
width shrinks, which keeps windows freely resizable while preserving a
comfortable one-line layout at default sizes.
"""

from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtWidgets import QLayout, QLayoutItem, QSizePolicy, QWidget


class FlowLayout(QLayout):
    """Left-to-right layout that wraps items onto additional rows."""

    def __init__(
        self,
        parent: QWidget | None = None,
        h_spacing: int = 6,
        v_spacing: int = 6,
    ) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._h_spacing = int(h_spacing)
        self._v_spacing = int(v_spacing)
        self.setContentsMargins(0, 0, 0, 0)

    # -- QLayoutItem accounting -------------------------------------------------
    def addItem(self, item: QLayoutItem) -> None:  # noqa: N802 - Qt API name
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:  # noqa: N802
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int) -> QLayoutItem | None:  # noqa: N802
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self) -> Qt.Orientation:  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._do_layout(QRect(0, 0, max(0, width), 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:  # noqa: N802
        """Preferred single-line size (used by parent layouts for hints only)."""
        width = 0
        height = 0
        visible = 0
        for item in self._items:
            widget = item.widget()
            if widget is not None and widget.isHidden():
                continue
            hint = item.sizeHint()
            if visible:
                width += self._h_spacing
            width += hint.width()
            height = max(height, hint.height())
            visible += 1
        margins = self.contentsMargins()
        return QSize(
            width + margins.left() + margins.right(),
            height + margins.top() + margins.bottom(),
        )

    def minimumSize(self) -> QSize:  # noqa: N802
        """Smallest size that still keeps every item readable (never the row sum)."""
        size = QSize()
        for item in self._items:
            widget = item.widget()
            if widget is not None and widget.isHidden():
                continue
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        return size + QSize(margins.left() + margins.right(), margins.top() + margins.bottom())

    # -- geometry ---------------------------------------------------------------
    def _do_layout(self, rect: QRect, *, test_only: bool) -> int:
        margins = self.contentsMargins()
        effective = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        available = max(1, effective.width())
        x = effective.x()
        y = effective.y()
        line_height = 0
        laid_out = 0
        row_items: list[tuple[QLayoutItem, int, int, int]] = []

        def _flush_row(row_y: int, row_h: int) -> None:
            if not test_only:
                for row_item, item_x, item_w, item_h in row_items:
                    # Vertically center shorter widgets (e.g. QLabel next to QPushButton/QComboBox).
                    offset_y = max(0, (row_h - item_h) // 2)
                    row_item.setGeometry(QRect(item_x, row_y + offset_y, item_w, item_h))
            row_items.clear()

        for item in self._items:
            widget = item.widget()
            if widget is not None and widget.isHidden():
                continue
            hint = item.sizeHint()
            item_width = min(max(1, hint.width()), available)
            item_height = hint.height()
            if item_width != hint.width():
                hfw = item.heightForWidth(item_width)
                if hfw > 0:
                    item_height = hfw
            next_x = x + item_width
            if next_x > effective.right() + 1 and line_height > 0:
                _flush_row(y, line_height)
                x = effective.x()
                y += line_height + self._v_spacing
                line_height = 0
                next_x = x + item_width
            row_items.append((item, x, item_width, item_height))
            x = next_x + self._h_spacing
            line_height = max(line_height, item_height)
            laid_out += 1
        if laid_out == 0:
            return margins.top() + margins.bottom()
        _flush_row(y, line_height)
        return y + line_height - rect.y() + margins.bottom()


def make_flow_row(
    widgets: list[QWidget] | None = None,
    *,
    h_spacing: int = 6,
    v_spacing: int = 6,
) -> QWidget:
    """Create a container widget hosting a wrapping ``FlowLayout``."""
    holder = QWidget()
    policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
    policy.setHeightForWidth(True)
    holder.setSizePolicy(policy)
    flow = FlowLayout(holder, h_spacing=h_spacing, v_spacing=v_spacing)
    for widget in widgets or []:
        flow.addWidget(widget)
    return holder
