## Declarative Quick Actions popup using the existing modal lifecycle.
## Copyright (C) 2026, Alexander K <https://github.com/drA1ex>
## This file may be distributed under the terms of the GNU GPLv3 license

from functools import lru_cache
from itertools import groupby
import struct
from typing import NamedTuple

from ui import StateKey, ThemeColor, state
from ui.components import Button, ButtonSurface, Fill, Frame, Image, Popup, Stroke, Text
from ui.font_metrics import get_font_metrics
from ui.header import WAKE
from ui.layout import Column, Overlay, PageTree, Rect, Row, Spacer, WrapPanel
from ui.renderer import FeatherRenderer
from ui.layout_helpers import (CONTENT_BOTTOM, DIALOG_BUTTON_GAP, DIALOG_BUTTON_HEIGHT,
                               DIALOG_MIN_HEIGHT, DIALOG_MIN_WIDTH, HEADER_BOTTOM,
                               SCREEN_HEIGHT, SCREEN_WIDTH)

from ff5m_ui.dialogs import dialog_page
from ff5m_ui.keys import AppPage
from .actions import QuickCommand, action
from .config import MAX_LABEL_LENGTH, PICKER_PAGE_SIZE


FONT = "JetBrainsMono Bold 8pt"
BUTTON_TEXT_INSETS = 32  # native Button reserves 16 px on both sides


class NumberState(StateKey):
    DRAFT = state(str, default="")


def _button(spec, cell_width=None):
    command, label, state = spec
    if cell_width is not None:
        caption = label[0] if isinstance(label, tuple) else label
        metrics = get_font_metrics()
        available = cell_width - BUTTON_TEXT_INSETS
        if metrics.text_width(caption, FONT) > available:
            # An explicit row must not reflow. Use the same two-line button
            # used for pending commands; retain the identifying suffix.
            pending = isinstance(label, tuple) and state == "busy"
            text = " ".join(label) if pending else caption
            lines = metrics.wrap_text(text, FONT, available)
            if len(lines) == 1:  # wrapping normalized interior whitespace
                return Button(command, lines[0], state=state, font=FONT)
            if len(lines) > 2:
                # A word boundary can waste most of a line. Each half of a
                # permitted caption (incl. toggle/queue status) fits this row.
                # A 24-character toggle plus ": UNKNOWN" is 33 mono
                # glyphs; two tracks of 16 fit. Keep the whole name AND
                # state; the colon is not needed to separate them.
                if command.key == QuickCommand.TOGGLE and text.endswith(": UNKNOWN"):
                    text = text[:-9] + " UNKNOWN"
                middle = (len(text) + 1) // 2
                lines = (text[:middle].rstrip(), text[middle:].lstrip())
            return Button(command, lines[0], state=state, font=FONT, subtitle=lines[1],
                          subtitle_font=FONT, subtitle_color=ThemeColor.WARNING if pending else ThemeColor.TEXT)
    if isinstance(label, tuple):
        label, subtitle = label
        return Button(command, label, state=state, font=FONT,
                      subtitle=subtitle, subtitle_font=FONT,
                      subtitle_color=ThemeColor.DIM if state == "disabled" else ThemeColor.WARNING)
    return Button(command, label, state=state, font=FONT)


def _item_rows(items, columns, is_label=lambda spec: spec[0] is None):
    rows = []
    for spec in items:
        if (is_label(spec) or not rows or is_label(rows[-1][0])
                or len(rows[-1]) == columns):
            rows.append([])
        rows[-1].append(spec)
    return rows


def _row_height(row, card_height):
    return card_height if any(spec[0] is not None for spec in row) else 24


def _body_height(rows, lines, card_height, gap):
    return (len(lines) * 24 + sum(_row_height(row, card_height) for row in rows)
            + max(0, len(lines) + len(rows) - 1) * gap)


# Use the same compact chrome as dense legacy menus. Rows are counted to
# paginate; WrapPanel, not this paginator, arranges the individual hitboxes.
PANEL_WIDTH = SCREEN_WIDTH - 100
COMPACT_PAD, COMPACT_GAP, COMPACT_HEIGHT = 14, 8, 44
HINT_HEIGHT = 24
ROOT_GRID_WIDTH, NORMAL_PAD = 620, 20
WRAP_MIN_WIDTH = 160
DIVIDER_HEIGHT = 2 * COMPACT_GAP + 1
INNER_WIDTH = PANEL_WIDTH - 2 * COMPACT_PAD
COMPACT_TITLE_HEIGHT, COMPACT_SECTION_GAP, COMPACT_FOOTER_GAP = 26, 12, 10
COMPACT_CHROME = (2 * COMPACT_PAD + COMPACT_TITLE_HEIGHT + 2 * COMPACT_SECTION_GAP
                  + 1 + COMPACT_FOOTER_GAP + COMPACT_HEIGHT)
BODY_LIMIT = CONTENT_BOTTOM - HEADER_BOTTOM - 1 - COMPACT_CHROME


class _Panel(NamedTuple):
    kind: str
    count: int
    rows: int
    divider: bool
    item_width: int
    hint_slots: tuple


@lru_cache(maxsize=256)
def _caption_width(metrics, revision, caption):
    # Same horizontal insets as the ordinary dialog button layout.
    return metrics.text_width(caption, FONT) + BUTTON_TEXT_INSETS


def _wrap_width(members):
    metrics = get_font_metrics()
    width = WRAP_MIN_WIDTH
    for _, entry in members:
        # Keep each control in the same place across telemetry/queued states.
        # A template may return any caption within the public length limit.
        text = "W" * MAX_LABEL_LENGTH if entry.label_template is not None else entry.label
        if entry.kind == "TOGGLE":
            text += ": UNKNOWN"
        elif entry.kind in ("MENU", "PICKER"):
            text += " ›"
        width = max(width, _caption_width(metrics, metrics.revision, text))
        if entry.disabled_hint:
            width = max(width, _caption_width(metrics, metrics.revision, entry.disabled_hint))
    return min(width, INNER_WIDTH)


def needs_wide_grid(entries):
    # The normal root has two equal tracks. Use the existing wider grid only
    # when a declared guard's name or reason could be clipped in those tracks.
    cell = (ROOT_GRID_WIDTH - 2 * NORMAL_PAD - DIALOG_BUTTON_GAP) // 2
    return len(entries) > 1 and any(pair[1].disabled_hint and _wrap_width((pair,)) > cell
                                    for pair in entries)


def _fixed_cell(count):
    return (INNER_WIDTH - (count - 1) * COMPACT_GAP) // count


def _group_rows(entries, *, explicit, submenu):
    """Attach the visual break to the next visible row, never to a control."""
    divide = False
    for group, members in groupby(entries, key=lambda pair: ("SEPARATOR",) if pair[1].kind == "SEPARATOR"
                                  else pair[1].layout):
        if group == ("SEPARATOR",):
            divide = True
            continue
        members = list(members)
        if not explicit:
            rows = _item_rows(members, 1 if submenu else 2, lambda pair: pair[1].kind == "LABEL")
        else:
            if group and group[0] == "WRAP":
                minimum = _wrap_width(members)
                columns = min(len(members), max(1, (INNER_WIDTH + COMPACT_GAP) // (minimum + COMPACT_GAP)))
                # Use the entire group's track width even on a short final page.
                group = (*group, (INNER_WIDTH - (columns - 1) * COMPACT_GAP) // columns)
            else:
                columns = len(members) if group else 1
            rows = (members[i:i+columns] for i in range(0, len(members), columns))
        for row in rows:
            yield group, row, divide
            divide = False


def select_page(entries, page, *, submenu, anchor=None, wide_grid=False):
    """Split only at visual row boundaries. BACK finds the previous child."""
    explicit = any(e.layout for _, e in entries)
    wide_grid = wide_grid and not explicit
    pages = [[]]
    used = 0
    for group, row, divide in _group_rows(entries, explicit=explicit, submenu=submenu):
        gap = (DIVIDER_HEIGHT if divide else COMPACT_GAP) if used else 0
        hint_slots = ()
        if wide_grid or (group and group[0] == "ROW"):
            # Page boundaries are independent of telemetry. Reserve a detail line
            # only if this particular guard could overflow its fixed-width cell.
            cell = _fixed_cell(2 if wide_grid else len(row))
            hint_slots = tuple(i for i, pair in enumerate(row)
                               if pair[1].disabled_hint and _wrap_width([pair]) > cell)
        height = COMPACT_HEIGHT + len(hint_slots) * HINT_HEIGHT
        if used and used + gap + height > BODY_LIMIT:
            pages.append([])
            used = gap = 0
        if anchor is not None and any(i == anchor for i, _ in row):
            page = len(pages) - 1
        pages[-1].append((group, row, divide, hint_slots))
        used += gap + height
    page = min(max(0, page), len(pages) - 1)
    visible = pages[page]
    selected = [pair for _, row, _, _ in visible for pair in row]
    if not explicit and not wide_grid and not any(divide for _, _, divide, _ in visible[1:]):
        return selected, (), page, len(pages)
    layout = []
    previous = None
    for group, row, divide, hint_slots in visible:
        if group and group == previous and not divide:
            panel = layout[-1]
            layout[-1] = panel._replace(count=panel.count + len(row), rows=panel.rows + 1)
        else:
            kind = group[0] if group else "SINGLE" if explicit or submenu else "GRID"
            layout.append(_Panel(kind, len(row), 1, bool(layout) and divide,
                                 group[-1] if kind == "WRAP" else 0, hint_slots))
        previous = group
    return selected, tuple(layout), page, len(pages)

def _item(spec, cell_width=None):
    if spec[0] is not None:
        return _button(spec, cell_width)
    value = spec[1]
    font = "JetBrainsMono 8pt"

    def readout(text):
        return Text(text, color=ThemeColor.TEXT, font=font, horizontal="left", truncate=True).padding(left=12)

    if cell_width is not None and get_font_metrics().text_width(value, font) > cell_width:
        lines = get_font_metrics().wrap_text(value, font, cell_width)
        if len(lines) > 2:
            # A legal readout is at most 24 characters. Two halves fit even if
            # word boundaries would waste enough space to force a third line.
            middle = (len(value) + 1) // 2
            lines = (value[:middle].rstrip(), value[middle:].lstrip())
        if len(lines) > 1:
            return Column(*(readout(line) for line in lines), gap=0)
        value = lines[0]
    return readout(value)


def _panels(items, layout):
    controls = iter(items)
    for i, panel in enumerate(layout):
        if i:
            if panel.divider:
                yield Column(Spacer(), Fill(ThemeColor.BORDER).height(1), Spacer()).height(DIVIDER_HEIGHT)
            else:
                yield Spacer().height(COMPACT_GAP)
        specs = [next(controls) for _ in range(panel.count)]
        fixed_cell = (_fixed_cell(panel.count) if panel.kind == "ROW" else
                      _fixed_cell(2) if panel.kind == "GRID" and panel.hint_slots else None)
        details = []
        for i in panel.hint_slots:
            command, label, state = specs[i]
            metrics = get_font_metrics()
            if (state == "disabled" and isinstance(label, tuple)
                    and any(_caption_width(metrics, metrics.revision, line) > fixed_cell for line in label)):
                details.append(label)
                specs[i] = (command, label[0], state)
            else:
                details.append(None)
        children = [_item(spec, fixed_cell) for spec in specs]
        if panel.kind == "GRID" and panel.count == 1 and specs[0][0] is not None:
            children.append(Spacer())
        height = panel.rows * COMPACT_HEIGHT + (panel.rows - 1) * COMPACT_GAP
        if panel.kind == "WRAP":
            yield WrapPanel(*children, item_width=panel.item_width, item_height=COMPACT_HEIGHT,
                            horizontal_gap=COMPACT_GAP, vertical_gap=COMPACT_GAP).height(height)
        else:
            yield Row(*children, gap=COMPACT_GAP).height(height)
        # A guard changing must not move any other tap target under the user's finger.
        for detail in details:
            if detail is None:
                yield Spacer().height(HINT_HEIGHT)
                continue
            caption, hint = detail
            yield Row(Text(caption, color=ThemeColor.TEXT, font=FONT, truncate=True).width("content"),
                      Text(hint, color=ThemeColor.DIM, font=FONT, horizontal="left", truncate=True),
                      gap=12).padding(left=10, right=10).height(HINT_HEIGHT)


PICKER_ROW_HEIGHT = 66
PICKER_ROW_GAP = 4


@lru_cache(maxsize=64)
def _picker_color_icon(color):
    # The retained native painter accepts theme tokens for primitives; use
    # the same image primitive as provider icons for arbitrary physical RGB.
    side = 40
    pixels = b"\xff" * (side * side // 8)
    return (struct.pack("<4sBBBBHHIIII", b"FXI1", 1, 0, 2, 1, side, side,
                        len(pixels), len(pixels), 0, 0xff000000 | int(color, 16)) + pixels)


def _picker_face(label, state, icon):
    background, border, text_color = FeatherRenderer.BUTTON_COLORS[state]
    title, subtitle = label
    title_node = Text(title, color=text_color, font=FONT, horizontal="left", truncate=True)
    if subtitle:
        detail_color = text_color if state in ("disabled", "busy", "pressed") else ThemeColor.DIM
        text = Column(title_node.height(24),
                      Text(subtitle, color=detail_color, font="JetBrainsMono 8pt",
                           horizontal="left", truncate=True).height(22), gap=0)
        text = text.height(46).align(vertical="center")
    else:
        text = title_node
    # There is no icon slot left behind when the provider has no valid icon.
    if isinstance(icon, str):
        symbol = Overlay(Image(((0, 0, _picker_color_icon(icon)),)),
                         Stroke(ThemeColor.BORDER, line_width=1)).size(40, 40)
    elif isinstance(icon, bytes):
        width, height = struct.unpack_from("<HH", icon, 8)
        symbol = Image(((0, 0, icon),)).size(width, height)
    else:
        symbol = None
    children = (symbol.align(vertical="center"), text) if symbol is not None else (text,)
    return Frame(Row(*children, gap=12).padding(left=12, right=12),
                 border=border, background=background, line_width=2)


def _picker_row(spec):
    command, label, state, icon = spec
    # The entire card is one control, including its optional picture. Use a
    # native pressed face, not a second hitbox or independent image button.
    return ButtonSurface(command, _picker_face(label, state, icon),
                         _picker_face(label, "pressed", icon),
                         enabled=state not in ("busy", "disabled")).height(PICKER_ROW_HEIGHT)


def _picker_page(content):
    color = ThemeColor.WARNING if content["tone"] == "warning" else ThemeColor.PRIMARY
    body = [_picker_row(spec) for spec in content["items"]]
    body.extend(Text(line, color=ThemeColor.DIM, font="JetBrainsMono 8pt",
                     horizontal="left", truncate=True).height(24) for line in content["lines"])
    footer = [_button(content["footer"][0]).width(130), Spacer()]
    if content.get("pages", 1) > 1:
        current, total = content["page"], content["pages"]
        footer.extend((_button((action(QuickCommand.PAGE, current - 1), "PREV",
                                "enabled" if current else "disabled")).width(100),
                       Text("%d/%d" % (current + 1, total), font=FONT,
                            horizontal="center").width(66),
                       _button((action(QuickCommand.PAGE, current + 1), "NEXT",
                                "enabled" if current + 1 < total else "disabled")).width(100)))
    # Fixed geometry across page counts and changing labels/icons. Four 66px
    # rows leave room for the native header, footer and global controls.
    body_height = PICKER_PAGE_SIZE * PICKER_ROW_HEIGHT + (PICKER_PAGE_SIZE - 1) * PICKER_ROW_GAP
    if len(body) < PICKER_PAGE_SIZE:
        body.append(Spacer())
    dialog = Popup(Column(
        Text(content["title"], color=color, font="JetBrainsMono Bold 10pt",
             horizontal="center", truncate=True).height(22),
        Spacer().height(4),
        Column(*body, gap=PICKER_ROW_GAP).height(body_height),
        Spacer().height(4),
        Fill(ThemeColor.BORDER).height(1),
        Spacer().height(6),
        Row(*footer, gap=DIALOG_BUTTON_GAP).height(44),
        gap=0,
    ).padding(10), action=WAKE, border=color, line_width=2)
    height = 20 + 22 + 4 + body_height + 4 + 1 + 6 + 44
    top = (HEADER_BOTTOM + 1 + CONTENT_BOTTOM - height) // 2
    return PageTree(dialog.size(PANEL_WIDTH, height).offset((SCREEN_WIDTH-PANEL_WIDTH)//2, top),
                    Rect(0, 0, SCREEN_WIDTH, SCREEN_HEIGHT), page_id=AppPage.DIALOG)


def create_page(content):
    if content["mode"] == "picker":
        return _picker_page(content)
    if content["mode"] == "confirm":
        return dialog_page(content["title"], content["lines"], content["footer"], tone=content["tone"])

    items = content["items"]
    lines = content["lines"]
    in_list = content["mode"] == "submenu"
    stock = {QuickCommand.LIGHT, QuickCommand.AIR, QuickCommand.POWER, QuickCommand.SET_AIR}
    columns = (1 if in_list or (len(items) < 2 and content.get("pages", 1) == 1) else
               3 if len(items) == 3 and all(spec[0] is not None and spec[0].key in stock for spec in items) else 2)
    width = {1: DIALOG_MIN_WIDTH, 2: ROOT_GRID_WIDTH, 3: 658}[columns]
    layout = content.get("layout", ())
    rows = [] if layout else _item_rows(items, columns)
    if layout:
        width = PANEL_WIDTH
    dense = bool(layout) or len(rows) >= 4
    padding = COMPACT_PAD if dense else NORMAL_PAD
    section_gap = COMPACT_SECTION_GAP if dense else 20
    row_gap = COMPACT_GAP if dense else DIALOG_BUTTON_GAP
    card_height = COMPACT_HEIGHT if dense else DIALOG_BUTTON_HEIGHT
    footer_height = COMPACT_HEIGHT if dense else DIALOG_BUTTON_HEIGHT
    title_height = COMPACT_TITLE_HEIGHT if dense else 30
    footer_gap = COMPACT_FOOTER_GAP if dense else DIALOG_BUTTON_GAP
    color = ThemeColor.WARNING if content["tone"] == "warning" else ThemeColor.PRIMARY

    chrome_height = 2 * padding + title_height + 2 * section_gap + 1 + footer_gap + footer_height
    body_height = _body_height(rows, lines, card_height, row_gap)
    panels = list(_panels(items, layout))
    if layout:
        body_height = sum(node.layout_options.height for node in panels)
    if not layout and chrome_height + body_height > CONTENT_BOTTOM - HEADER_BOTTOM - 1:
        # A long alternating sequence of labels and buttons may need to share
        # rows on Home/Print. Keep its order and ordinary touch target sizes.
        rows = [items[i:i + columns] for i in range(0, len(items), columns)]
        body_height = _body_height(rows, lines, card_height, row_gap)

    body = [Text(line, color=ThemeColor.DIM, font="JetBrainsMono 8pt", horizontal="left",
                 truncate=True).height(24) for line in lines]
    for specs in rows:
        row = [_item(spec) for spec in specs]
        if len(specs) != 1 or specs[0][0] is not None:
            row.extend(Spacer() for _ in range(columns - len(row)))
        body.append(Row(*row, gap=row_gap).height(_row_height(specs, card_height)))
    body.extend(panels)
    body_nodes = [Column(*body, gap=0 if layout else row_gap).height(body_height)] if body else []
    content_height = chrome_height + body_height
    height = max(DIALOG_MIN_HEIGHT, content_height)
    extra = height - content_height

    footer = []
    for spec in content["footer"]:
        if spec[1] != "BACK":
            footer.append(Spacer())
        footer.append(_button(spec).width(144))
    if len(footer) == 1:
        footer.append(Spacer())

    if content.get("pages", 1) > 1:
        current, total = content["page"], content["pages"]
        footer = [_button(content["footer"][0]).width(130), Spacer(),
                  _button((action(QuickCommand.PAGE, current - 1), "PREV",
                           "enabled" if current else "disabled")).width(100),
                  Text("%d/%d" % (current + 1, total), font=FONT, horizontal="center").width(66),
                  _button((action(QuickCommand.PAGE, current + 1), "NEXT",
                           "enabled" if current + 1 < total else "disabled")).width(100)]
    dialog = Popup(Column(
        Text(content["title"], color=color, font="JetBrainsMono Bold 10pt",
             horizontal="center", truncate=True).height(title_height),
        Spacer().height(section_gap + extra // 2),
        *body_nodes,
        Spacer().height(section_gap + extra - extra // 2),
        Fill(ThemeColor.BORDER).height(1),
        Spacer().height(footer_gap),
        Row(*footer, gap=DIALOG_BUTTON_GAP).height(footer_height),
        gap=0,
    ).padding(padding), action=WAKE, border=color, line_width=2)
    top = (HEADER_BOTTOM + 1 + CONTENT_BOTTOM - height) // 2
    return PageTree(dialog.size(width, height).offset((SCREEN_WIDTH - width) // 2, top),
                    Rect(0, 0, SCREEN_WIDTH, SCREEN_HEIGHT), page_id=AppPage.DIALOG)
