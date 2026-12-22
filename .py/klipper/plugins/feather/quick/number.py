## Numeric Quick actions use Feather's standard keypad and bounds policy.
## This file may be distributed under the terms of the GNU GPLv3 license

from typing import NamedTuple

from ui.numeric_input import NumericInputSpec


class NumberField(NamedTuple):
    spec: NumericInputSpec
    initial: str
    template: object

    @classmethod
    def from_config(cls, fields, templates):
        kind = fields.get("type", "int").lower()
        if kind not in ("int", "float"):
            raise ValueError("number type must be int or float")
        digits = fields.get("decimals")
        if digits is not None and (kind != "float" or not digits.isascii()
                                   or len(digits) != 1 or not digits.isdigit() or int(digits) > 8):
            raise ValueError("decimals must be 0–8 and requires type: float")
        mode = "integer" if kind == "int" else "decimal"
        spec = NumericInputSpec(mode, fields.get("min"), fields.get("max"), max_length=14, fraction_digits=digits)
        # Bounds as well as an explicit literal initial must be reachable on this keypad.
        for key in ("min", "max"):
            if key in fields:
                literal = fields[key]
                # The decimal key writes 0. or -0., even if the config omitted zero.
                spec.parse(("0" + literal if literal.startswith(".") else
                            "-0" + literal[1:] if literal.startswith("-.") else literal))
        default = (fields["min"] if spec.minimum is not None and spec.minimum > 0 else
                   fields["max"] if spec.maximum is not None and spec.maximum < 0 else "0")
        initial = fields.get("initial", default)
        if len(initial) > 256:
            raise ValueError("number initial may contain up to 256 characters")
        template = templates.command(initial, numeric=True)
        if template is None:
            spec.parse(initial)
        return cls(spec, initial, template)

    def start(self, status):
        text = self.template.render(printer=status).strip() if self.template is not None else self.initial
        # parse accepts a locale comma; the keypad edits only a decimal point.
        text = text.replace(",", ".")
        self.spec.parse(text)
        return text


def edit_number(host, title, field, initial, path, finish):
    from ui import PAGE_CHROME_CONTRACT, Rect, SCREEN_WIDTH, SCREEN_HEIGHT, bind
    from ui.header import WireAction
    from ff5m_ui.numeric_keypad import create_keypad_popup
    from ff5m_ui.screen import ScreenDialog
    from .page import NumberState
    actions = {token: WireAction("quick.key." + token) for token in
               (*"0123456789", "decimal", "sign", "backspace", "cancel", "confirm")}
    bounds = Rect(*PAGE_CHROME_CONTRACT.content_bounds(getattr(host.renderer, "screen_width", SCREEN_WIDTH),
                                                       getattr(host.renderer, "screen_height", SCREEN_HEIGHT)))
    spec = field.spec
    subtitle = "WHOLE NUMBER" if spec.mode == "integer" else "DECIMAL"
    if spec.minimum is not None or spec.maximum is not None:
        subtitle += "   " + ("MIN %s" % spec.minimum if spec.minimum is not None else "") + (
            "   MAX %s" % spec.maximum if spec.maximum is not None else "")
    page = create_keypad_popup(title, bind(NumberState.DRAFT), actions, bounds, subtitle=subtitle,
                               spec=spec, confirm_label="OK")
    draft = initial
    page.state.update({NumberState.DRAFT: draft})

    def handle(wire):
        nonlocal draft
        token = wire.rsplit(".", 1)[-1]
        if token in ("back", "cancel", "confirm"):
            if token == "confirm" and not spec.is_valid(draft):
                return
            finish(spec.parse(draft) if token == "confirm" else None)
        else:
            changed = spec.apply(draft, token)
            if changed != draft:
                draft = changed
                host._ensure_screen_root().write_layer(host._current_dialog_instance(), {NumberState.DRAFT: draft})
    host._show_dialog(ScreenDialog.NUMERIC_INPUT, content={"page": page, "handle": handle, "quick_path": path})
